# U5 lane a: module high availability (handoff)

Branch `claude/ubi-u5-a-module-ha`, cut `80885914c1bf5ffd876694b0dc70fb57743a67e4`, with `origin/product/base` merged at
`d94c71d7` (round 1) and again at `6dd3a81b` (round 2, `2a79fc5`; no conflict, the cut an ancestor). The brief is
`docs/handoff/u5-brief-a.md` under `docs/handoff/u5-brief-common.md`. Round 2 (the integration review's findings,
their fixes and proofs, and the final regression) is §10; round 3 (six small follow-ups, no merge) is §11; round 4 is §12; round 5 is §13; round 6 is §14; round 7 (a record fix) is §15; round 8 (MH-1..MH-4) is §16.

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
| 1. Guard standby mode (round 2: a lock file it cannot open or write is 71 `MODULE_STORE_LOCK_FILE_UNWRITABLE`) | `docker/module_single_writer.py` | `HELIX_SINGLE_WRITER_MODE=standby` (absent / empty / `single` = F5 byte for byte): waits on the lock with no deadline; a lock error that is not contention is still 71 at once; state file `STANDBY <pid>` / `ACTIVE <pid> <epoch>` (written before the first attempt, refused 78 inside the store or naming another live process); a fsynced `helix.single-writer-history/1` line per acquisition (epoch, acquiredAt, host, pid, waitedSeconds, takeover, previousPid, settleSeconds, tornPrevious); the settle `HELIX_SINGLE_WRITER_SETTLE_SECONDS` (default 5, 0–120, takeover only); `--probe` health wrapper (a live standby is healthy without running the check); a history that cannot be read or written is 71 `MODULE_STORE_HISTORY_UNWRITABLE` |
| 2. Health-gated front (round 2: the two-serving refusal latched; a body read one receive at a time under a total drain deadline and a minimum relay rate, 408 `MODULE_FRONT_BODY_TOO_SLOW`; only relayed requests count against `--max-connections`) | `docker/module_front.py`, `docker/Dockerfile.module-front` | Standard library only. Rise / fall hysteresis, sticky selection, two-serving judged on each backend's LATEST probe; never round-robin, never a retry; refusals 503 `MODULE_UNAVAILABLE` / `MODULE_TWO_INSTANCES_SERVING` / `MODULE_FRONT_BUSY`, 502 `MODULE_CONNECTION_LOST`, 504 `MODULE_TIMEOUT`, 501 `MODULE_FRONT_UPGRADE_NOT_SUPPORTED`, 400 `MODULE_FRONT_BAD_REQUEST` (strict framing); headers verbatim except hop-by-hop and forwarding (also underscore spellings), none added; streamed bodies; status file `helix.module-front-status/1` and `--probe-status` (stale = unhealthy); a round deadline and a stale-round refusal; SIGTERM handler; image pinned by digest, user 65534 |
| 3. Auto-scoring drill | `scripts/e2e_module_failover.py` §3 | The image's own CMD as two copies on one store, behind the front: twenty acknowledged writes, A's whole process group killed mid-write, B takes over at the same front address (history epoch 2, the settle honoured, no write acknowledged before it), every acknowledged id listed, rows added within [acknowledged, acknowledged + in doubt], no re-seed, at most one POSIX write lock at every 50 ms sample, `PRAGMA integrity_check` ok, the single rule still holds during HA (a single copy exits 75), a hung (SIGSTOP) active never taken over, a graceful SIGTERM handover |
| 4. Java client section | same, §4 | A private config-service + risk-service (`_ai_safety_harness.Stack`, wrapped, not edited) with `AUTOSCORING_SERVICE_URL` at the front: `GET /api/risk/autoscoring/status` reads AUTOSCORING before, BUILT_IN_FALLBACK (200, "Auto-scoring is not reachable.") while the active hangs (asserted; the SIGSTOP holds the gap open) and in the kill's gap when a read lands in it (recorded), AUTOSCORING after the takeover, with no restart and no configuration change |
| 5. Registration, docs | `scripts/run_regression.py` (one entry after `e2e_module_single_writer`), `docs/MODULE-HA.md` | The operator guide: pieces, refusals, callers, topology per runtime, what is and is not proven, runbooks |
| 6. FinExtract drill (tier 2) | `scripts/e2e_module_failover.py` §6 | The same takeover on FinExtract's CMD, with the bind rewritten to 127.0.0.1 and checked in `/proc/net/tcp`; writes are document uploads of the demo statement |
| 7. Compose override (tier 2; round 2: FinExtract's front `--fall 5`, the header corrected) | `docker-compose.module-ha.yml`, static check §7 | Opt-in with an explicit `-f`, never auto-loaded. `<m>` becomes the front (no store, no environment, no port, `restart: unless-stopped`, `init: true`); `<m>-a` / `<m>-b` run the module's own Dockerfile on the SAME volume in standby, `no-new-privileges`, health check wrapped in `--probe`; three control plants (front given the store, copy given a port, front without its restart policy) |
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
| `cc94112` | handoff draft (the round-1 regression ran at this commit) |
| `33defdc` | the handoff with the round-1 regression report |
| `f0f48e2` | round 2: bound a request body by time, not per receive (u5a-guard-front-1) |
| `dbf1554` | round 2: latch the two-serving refusal; prove fall, stickiness and no round-robin (u5a-guard-front-5, u5a-tests-4) |
| `7045010` | round 2: FinExtract's front tolerates a health stall of an upload's length (u5a-guard-front-3) |
| `6395997` | round 2: count as in doubt only what may have been applied (u5a-tests-3) |
| `e80c0f6` | round 2: a lock file the standby cannot open or write exits 71 in one line (u5a-deploy-docs-6) |
| `4c6aade` | round 2: operator guide and override corrections (u5a-guard-front-2, -deploy-docs-2/3/4/7/9, -tests-6) |
| `2a79fc5` | merge product/base at `6dd3a81b` |
| `ec7ba03` | round 2 handoff text in §1, §2, §5, §6, §7 and §9 |
| `398f319` | round 2 handoff §10 (the final regression ran at this commit) |
| `d06b764` | the round-2 regression report and its counts |
| `5a556b6` | round 3: reset a slow body's upstream request; the 408 says whether anything was sent (N1, N6) |
| `9d12a18` | round 3: HA off is all modules or none; the slow-sender slot residual (N2, N3) |
| `e7fd34f` | round 3: handoff §11, decision 15, the §2 rows and anchors (N3, N4, N5) |
| `179181d` | round 3 addendum: every early end of a relayed body resets the instance's request (N1) |
| `9c64bb6` | round 3 addendum: handoff §11 |
| `9cfe9e5` | round 4: the relay's `finally` resets every body not sent to its end (N7) |
| `76e7ec4` | round 4: handoff §12, §9's reset rule, §11's m33 row, and the Auto-scoring short-body patch for its owner |
| `fb97981` | round 5: a failed connect reaches the relay's `finally` with its flags set (N9); the reset case is not vacuous; the docstring states the invariant |
| `37e6037` | round 5: handoff §13 |
| `e7701db` | round 6: a caller that resets before the connect prints nothing on the front's stderr |
| `3840bf3` | round 6: handoff §14 and the §13 m38-row correction |
| (this) | round 7: handoff §15, the section runner named |

## 3. Migrations

None, on either line. Block 580–589 is unused (lost). `@Order(56)` is unused. No seeder, master, Java, frontend or migration file was touched.

## 4. Verification

*Round 1's runs, at `cc94112f6607` over the `d94c71d7` merge. The final regression and lane checks (round 2, over
the `6dd3a81b` merge) are in §10.*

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
| Unbounded drain of a refused body (slowloris on the BUSY path) | security, medium | CONFIRMED in part | round 1 bounded each receive only (the integration review's u5a-guard-front-1); round 2 bounds the drain in TOTAL (1 MiB, 2 s from its start), counts only relayed requests against `--max-connections`, and gives a relayed body a minimum rate (§10); m16, m22–m24. An idle keep-alive connection still holds a thread (not a slot) up to the read timeout (§7) |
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

### The Java clients (brief item 4)

Each caller's behaviour on a front 503 against a refused connection, read at the final tip. Only risk's status row
is exercised by the drill (§4 of the drill); the other four are read from the code.

| Caller | Front 503 (the module answered) | Refused connection | Anchors |
|---|---|---|---|
| risk, Auto-scoring status | `up=false`: `BUILT_IN_FALLBACK`, "Auto-scoring is not reachable." (200) | the same (every exception is `up=false`) | `risk-service/.../client/AutoscoringClient.java:91-107`, `service/AutoscoringAnswerService.java:416-420` |
| risk, Auto-scoring answers | `ModuleRefused` → answers status `REFUSED`, every question BUILT_IN, the fallback hint named | `ModuleUnreachable` → `UNREACHABLE`, the same built-in answers, the hint named | `risk-service/.../client/AutoscoringClient.java:160-176`, `service/AutoscoringAnswerService.java:224-228` |
| config, PD calibration import | 502 "Auto-scoring failed to … (503)." naming the hand-authored RATING_PD_MAP path | 502 "… is not reachable" naming the same path | `config-service/.../client/AutoscoringClient.java:133-141`, `:174-176`, `:182` |
| origination, FinExtract adoption | 502 "FinExtract refused to … " quoting the front's refusal; the Doc Intelligence hint is NOT appended | 502 "FinExtract is not reachable (could not …)." with the Doc Intelligence hint | `origination-service/.../client/FinExtractClient.java:146-153`, `:166-169` |
| decision, AI CAM | 502 "AI CAM refused to …" quoting the front's message; nothing drafted | 502 "AI CAM is not reachable (could not …)." naming the built-in path; nothing drafted | `decision-service/.../client/AiCamClient.java:395-409`, `:420-423` |

**Finding (not fixed: Java is outside this lane).** `FinExtractClient` names the Doc Intelligence fallback only when
FinExtract cannot be reached; on a front 503 (a pair with no healthy copy) the analyst sees the refusal without the
fallback. The owner question is §8 Q2.

**Co-edited hunk.** `scripts/run_regression.py`: one entry inserted directly after the line beginning `    ("e2e_module_single_writer", "Theme S F5, one writer per module store (stack-free, …`. The timeout expression and its comment block are untouched. After the round-2 merge `--list` shows 263 suites (the base's 262 plus this one), `e2e_module_failover` directly after
`e2e_module_single_writer`, `e2e_lifecycle_rekyc` still last.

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
11. `MODULE_FRONT_BUSY` counts in-flight RELAYED requests (`--max-connections` 64), not connections; a refusal
    (BUSY itself, 501, 503, a failed connect's 502 / 504) is answered outside the count (round 2).
12. `--probe-status` also rejects a status file older than max(10 s, 5 × interval).
13. The front image runs as 65534; the copies keep their images' user (unchanged).
14. Strict request framing (400) and folded headers refused: a request a lenient parser would accept may now be refused. No caller in this repository sends one (the Java `RestClient`s and the gateway send plain Content-Length or chunked).
15. A refused request's body is drained at most 1 MiB and 2 s IN TOTAL from the start of the drain, then the
    connection closes (round 2; round 1 bounded each receive only). A relayed body must keep up `--body-min-rate`
    (1024 bytes a second) after `--body-grace` (30 s), else 408 `MODULE_FRONT_BODY_TOO_SLOW` with the instance's
    connection reset before the body ended (round 3; round 2 closed it, which handed the instance a short body): a
    rate, not a whole-body deadline, so a legitimate slow upload through the gateway is never cut. The residual
    (round 3): a sender at or just above the minimum rate holds a slot up to the gateway's 300 s module-route
    timeout, so 64 such senders hold every slot and every other caller gets 503 `MODULE_FRONT_BUSY`.
16. The AI CAM drill cut first (brief: tier 3 is the first cut).
17. The two-serving refusal is latched until all but one backend have failed `fall` probes in a row (round 2).
18. FinExtract's front runs `--fall 5` in the override; the front's default `--fall` stays 2 and no probe-timeout flag
    was added (it would move the round deadline, the stale-round bound and `--probe-status`'s freshness check).
19. A standby whose lock file cannot be opened or written prints `MODULE_STORE_LOCK_FILE_UNWRITABLE` (a new stable
    code, beside `MODULE_STORE_HISTORY_UNWRITABLE`) and exits 71; the single mode keeps the F5 behaviour.

## 7. What was cut, and what must follow

- **Item 8, the AI CAM drill (tier 3).** Scope: AI CAM's image CMD as two copies (its supervisor and ten internal services, ports 8101-8110 inside the container, so a host drill needs 22 OS-assigned ports, a rewrite of each service's port and the venv at `modules/ai-cam/.venv`), the takeover through the front with a memo write as the acknowledged write, and the mutation "killing only A's leader with `os.kill` leaves orphans" (the no-orphan check over A's whole process group). Anchor: after `finextract_drill()` in `main()` of `scripts/e2e_module_failover.py`. The compose override already carries AI CAM's front and copies (its takeover stated as not proven there and in `docs/MODULE-HA.md` §3).
  Acceptance assertions (brief `u5-brief-a.md:150-155`), none of which ran:
  - A's whole group is killed, and B takes over at epoch 2;
  - B never prints "generated a signing secret", and the secret file's sha256 is unchanged;
  - no process of A's group is alive before B's `acquiredAt`;
  - a write through the front, the cheapest one `e2e_aicam_memo` makes, is present after the takeover;
  - `PRAGMA integrity_check` is `ok` on every SQLite file under the store.

  The section must be re-run after U4 lane f merges (`u5-brief-a.md:148`: `modules/ai-cam/**` is that lane's this
  week). The AI CAM anchors it will read: `modules/ai-cam/scripts/run_stack.py`'s spawn of the ten services (their ports from
  the `CAM_*_PORT` variables) and `docker/Dockerfile.aicam:72`, which generates `$CAM_DATA_DIR/.jwt-secret` on the
  store once, after the guard holds the lock.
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
  backend whose health passes (rise / fall), sticky; 503 `MODULE_UNAVAILABLE` when none is healthy; judges
  two-serving on each backend's latest probe and refuses it 503 `MODULE_TWO_INSTANCES_SERVING`, latched until all but
  one have failed `fall` probes; never retries or round-robins; relays headers verbatim but strips hop-by-hop and
  forwarding headers and adds none; refuses an ambiguous framing 400 and a relayed body below its minimum rate 408;
  counts only relayed requests against its cap. Once the instance has a request's headers, a body not sent to its
  end is reset (SO_LINGER 0) in the relay's `finally`, never closed with a FIN: a NEW early-end path needs no
  per-path call. Its read timeout is never below the longest caller's (300 s, the
  gateway's module routes). The images, `deploy/aws` and `deploy/k8s` stay single; standby is switched on only in the
  opt-in `docker-compose.module-ha.yml` (an explicit `-f`, never an auto-loaded override). A NEW module joins it with
  its own front, two copies on its one volume and its health path, and the drill gets a section. Proven on one host,
  a local file system and process death for Auto-scoring and FinExtract only (`e2e_module_failover`) — not across
  hosts, not a power loss, not a supervisor-only kill, not AI CAM.
```

**docs/DEPLOYMENT-HA-DR.md §8**, the module-stores row (the one beginning `| the built-in modules' SQLite stores | FinExtract, AI CAM, Auto-scoring |`), replace its last cell with (the legend's existing verdict, qualified; no new verdict):

```
SINGLE-INSTANCE-GUARDED (one writer; a standby copy waits on the lock): one task (`deploy/aws` D5) and `docker/module_single_writer.py` refuses a second writer on the store in the single mode (exit 75 `MODULE_STORE_HELD`; a lock error that is not contention exits 71 `MODULE_STORE_LOCK_UNSUPPORTED`, F5). Hot standby on one host: the guard's standby mode behind `docker/module_front.py` (`docker-compose.module-ha.yml`, `docs/MODULE-HA.md`), still one writer under one lock |
```

In the module table below it, the Instances cells become `1 writer (+1 standby with docker-compose.module-ha.yml)` for
FinExtract and Auto-scoring, and `1 container (+1 standby container with docker-compose.module-ha.yml; its takeover not
proven by a drill)` for AI CAM. In the paragraph after it, "a second instance on the same store waits 180 s" becomes
"in the single mode, a second instance on the same store waits 180 s" (in the standby mode a second copy waits with no
deadline and is never refused).

and after the paragraph that ends `Whether EFS honours that lock across hosts is not proven here (owner question).`, add:

```
  A standby copy (`HELIX_SINGLE_WRITER_MODE=standby`) waits on the same lock with no deadline and starts the module
  only once it holds it; the health-gated front (`docker/module_front.py`) keeps the callers' address and forwards to
  the one healthy copy, refusing when none or two answer. This is proven for Auto-scoring and FinExtract on one host
  and a local file system, against process death (`e2e_module_failover`); AI CAM's takeover is not proven (its drill
  was cut). The images, `deploy/aws` and `deploy/k8s` stay single.
```

**docs/DEPLOYMENT-HA-DR.md §6**, a runbook paragraph after the paragraph that begins `**Replica lag**`:

```
**Module failover** (a module copy lost; `docs/MODULE-HA.md` §4) — proved on one host [e2e_module_failover]: the
active copy's process group dies; the standby, waiting on the store's lock, acquires it, appends history epoch N+1,
settles 5 s and starts the module; the front selects it after `rise` passing probes. The callers keep their address and
see 502 / 503 meanwhile (each owning service's fallback applies). A hung active (its health failing, its lock held) is
NOT taken over: the front answers 503 until it is replaced. Name the active copy from the front's status file
(`/tmp/module-front.status`, field `selected`: its host is the copy's service name), then `docker compose -f
docker-compose.yml -f docker-compose.module-ha.yml restart <active>` (or `kill <active>` then `start <active>`): the
standby takes over and the restarted copy returns as the new standby. A copy stopped by `docker kill` or `docker stop`
alone stays stopped (`restart: unless-stopped` restarts only a process that dies inside its container).
```

**docs/DEPLOYMENT-AIR-GAPPED.md**, the posture table: a note under the three module rows (no new check):

```
The module HA front (`docker/module_front.py`, `docker-compose.module-ha.yml`) connects only to its two configured copies on the module's own network: an internal relay, not an egress path; nothing to allow-list.
```

**The compose override for sign-off:** `docker-compose.module-ha.yml` (new, opt-in, used only with `docker compose -f docker-compose.yml -f docker-compose.module-ha.yml`). It needs Compose 2.24.4 or later (`!override` / `!reset`).

**ISO rows (for lane b's later merge):** module availability can name `docker/module_front.py` with the standby mode as the control and `e2e_module_failover` as the evidence, scoped to one host.

**The 1800 s timeout set:** not needed. `e2e_module_failover` measured 86.8 s in the round-1 regression and about two
and a half minutes in round 2's own runs (the new front cases), well under the 900 s default.

## 10. Round 2 — integration review

The integrator's review of `33defdce` (each area an independent review, then an adversarial verifier). Every
CONFIRMED / PLAUSIBLE finding is fixed as the integrator chose, one commit per finding or tight group (§2). The single
mode is still the F5 guard byte for byte (`e2e_module_single_writer` 44 / 0, unchanged), the guard's CMD contract is
unchanged (`--store`, `--wait-seconds`, `--`, exit 75 / 71), and no migration was needed.

| Finding | Change | Proof |
|---|---|---|
| u5a-guard-front-1 (medium; folds in u5a-tests-2, u5a-deploy-docs-8): the drain's bound was per receive; a refusal counted against the cap while it drained; a relayed body had only the 300 s idle read | a body is read one receive at a time (`BodyInput`: one peek, at most ONE receive, the socket's timeout the time the bound leaves; only buffered bytes consumed). The drain has a total deadline (1 MiB, 2 s from its start). Only relayed requests count against `--max-connections` (BUSY, 501, 503 and a failed connect's 502 / 504 answer outside it). A relayed body must keep `--body-min-rate` (1024 B/s) after `--body-grace` (30 s), else 408 `MODULE_FRONT_BODY_TOO_SLOW`, the upstream request closed unfinished and never re-sent; both flags 78 when not positive. Docstring, guide §1, §5 row, decisions 11 and 15 corrected | §1i3: a refused body trickling a byte every 0.5 s answered 501 within the drain's 2 s total (2.0 s); a request refused BUSY while its body trickles holds no slot (a third request sent as /busy completes is 200); a relayed body at 5 B/s against 100 B/s is cut 408 within the bound, the stub never gets the whole body, the next request 200. §1a: the two new 78s. Mutations m16, m22, m23, m24 |
| u5a-guard-front-2 + u5a-deploy-docs-4 (+ u5a-deploy-docs-1): the runbook `kill`ed the active and relied on `restart: unless-stopped`, which never restarts a killed container; `-a` hard-coded; `--probe-status` named as the way to find the active | the guide and the proposed HA-DR §6 text `restart` the active, named from the front's status file (`selected`); the override's header says what unless-stopped restarts and what stays stopped | docs only (no daemon here); Docker's documented rule |
| u5a-guard-front-5 + u5a-tests-4: one failed probe lifted TWO_SERVING; only `rise` had a case that could fail | TWO_SERVING latched until all but one backend have failed `fall` probes in a row, then the one left selected (if healthy) | §1j1 (one failed probe of A: every snapshot TWO_SERVING, every request 503, neither stub records one), §1j2 (A fails for good, its port still answering: the first state after is SERVING on B; A records nothing from the TWO_SERVING entry on), §1j3 (rise 1 / fall 4; A selected until -fall, B at -fall; every request while A selected reached A, after the switch B). Mutations m25–m29 (and m08 is now also caught by §1j3) |
| u5a-guard-front-3 (plausible): an upload's analysis can stall FinExtract's health for longer than 2 probes | `--fall 5` on FinExtract's front in the override; the guide describes the behaviour | §1o, at the override's own --interval / --rise / --fall / --connect-timeout (the front's defaults where absent): a 6.5 s stall (two probes in a row time out whatever the phase) leaves the front SERVING and a request is answered; the same stall at the defaults reads NONE (the control). Mutation m30. The stall is 6.5 s rather than 5 s: at 5 s the control read NONE only in some phases |
| u5a-tests-3: refused connects counted as in doubt | `write()` returns the refusal's message; in doubt = a 502 / 504 that says "may or may not have been applied", or a client connection lost after it was made; the extras (rows added − acknowledged) printed and bounded `0 <= extras <= in doubt` | the plant m31 (a copy of the drill re-sends each refused-connect write after the takeover): on the same run the old rule PASSED (`50 <= 79 <= 79`) and the tightened check FAILED (29 extras, 0 in doubt) |
| u5a-deploy-docs-9: turning HA off undocumented; the front shares the module's image tag | a "Turn HA off" runbook (down / `rm -sf`, never `-v`, then `up -d --build`); the override's header notes the shared tag. No `image:` line (`check_pinned_supply_chain.py` would refuse it without a digest) | docs only |
| u5a-deploy-docs-6: a read-only store gave a traceback, not 71 | `standby()` catches the lock file's open and its truncate / write: one line `MODULE_STORE_LOCK_FILE_UNWRITABLE` naming the lock file and the error, exit 71, the module not started. The guide names the line each case prints | §2g4 (a directory at the lock file's path: EISDIR even as root): exit 71, one line, no traceback, not run. Mutation m32 |
| u5a-deploy-docs-2 + -3: no operator text said the AI CAM drill was cut; §7 lacked item 8's assertions; the CLAUDE.md bullet short | guide §3 "Not proven" 4 (AI CAM), the signing-secret sentence ("by construction; not proven by a drill"), the override's header; §7 lists item 8's assertions, the re-run after U4 lane f and the anchors; §9's bullet completed | docs only |
| u5a-tests-6 (+ u5a-deploy-docs-10): the per-client record was not in the handoff; the pointers led nowhere; the gap's 502s misdescribed | §5 "The Java clients" with each client's `file:line`; the guide's pointers fixed (four rows read from code, only risk's status the drill's); both kinds of 502 described | docs only |
| u5a-deploy-docs-5: SINGLE-WRITER-GUARDED undefined; the Instances cells and the exit-75 sentence unqualified | §9: SINGLE-INSTANCE-GUARDED, qualified; the Instances cells and "in the single mode" proposed | docs only |
| u5a-deploy-docs-7: the front's exit codes and the guard's argument refusals missing | the guide lists 78 `MODULE_FRONT_CONFIG_INVALID` with every condition (the new flags included), 71 when it cannot listen, 0 on SIGTERM, and the guard's two 78s | docs only |
| u5a-tests-5 (refuted, reword optional) | §1 item 4 reworded: asserted while the active hangs, recorded in the kill's gap | — |

The refuted findings (u5a-guard-front-4, -6, u5a-tests-1, -2, -5, u5a-deploy-docs-1, -8, -10, -11, -12) need no
change; their duplicates are folded into the rows above.

**Mutation table, re-run on the FINAL code** (each on a copy, the named section run alone; the scratch runner as in
§4). Controls green: front 84 / 0, guard 40 / 0, compose 7 / 0, FinExtract 42 / 0, Auto-scoring 45 / 0. All 32
mutations caught:

| # | Mutation | Caught by |
|---|---|---|
| m01–m15, m17–m21 | round 1's (§4) | each caught again by the check §4 names (m07 now 11 fails, m08 also by §1j3); anchors updated for m07 and m17 |
| m16 | the drain's deadline per receive again (`DrainDeadline.left` = 2 s each time; the read1 loop kept) | §1i3 "answered 501 … within the drain's 2 s total" |
| m22 | a buffered `rfile.read(n)` in the body generator, its timeout set before it (the deadline kept) | §1i3, the same (2 fail) |
| m23 | a refusal counted against `--max-connections` while it drains | §1i3 "a third request … is answered 200" |
| m24 | the body-rate check removed | §1i3 "a relayed body below --body-min-rate … is cut 408" |
| m25 | the latch removed | §1j1 "every status snapshot stayed TWO_SERVING" (4 fail) |
| m26 | the latch's exit selects the first backend in list order whatever its state | §1j2 "the first state after TWO_SERVING is SERVING with B selected" |
| m27 | `fall` forced to 1 | §1j3 "every snapshot in which A has failed fewer than fall = 4 probes still has A selected" (3 fail) |
| m28 | `target()` alternates between the healthy backends | §1j3 "every request sent while A was selected reached A" |
| m29 | the sticky branch removed | §1j3, the first and second checks (2 fail) |
| m30 | `--fall 5` removed from the override | §1o "a 6.5 s health stall leaves the front SERVING" |
| m31 | the drill re-sends each refused-connect write after the takeover (plant) | §3e "0 <= extras <= in doubt" (old rule passed on the same run) |
| m32 | the lock file's open left uncaught | §2g4 "exit 71 with one line … never a traceback" |

**Lane checks on the final code** (after the `6dd3a81b` merge and a clean build,
`mvn -DskipTests -Dmaven.compiler.release=21 clean package` exit 0, JDK 21):

| Run | Result |
|---|---|
| `e2e_module_failover` alone | **227 passed, 0 failed** (kill to first acknowledged write: Auto-scoring 3.5 s, FinExtract 4.9 s, observations; extras 0 and 0) |
| `e2e_module_single_writer` | 44 / 0, unchanged |
| `e2e_deploy_templates` | 191 / 0 |
| `e2e_gateway_module_trust` | 47 / 0 |
| `check_deploy_templates.py --selftest` and the default run | exit 0 |
| `check_pinned_supply_chain.py`, `check_client_content.py` | exit 0 |
| `py_compile` of the guard, the front and the drill | ok |
| `git merge-tree` with each U5 lane's current tip (b `36545ab9`, c `adac24ae`, d `e0b97242`, e `95c5bc64`, f `3ed914a1`) and U4 lane f (`929b0da5`) | clean (exit 0) for each. Lanes b and f had moved past the tips the review named (`462bad3b`, `fe8d8746`); their current tips were checked |

**Final regression** (round 2; a fresh `HELIX_DATA_DIR`, `run-all.sh`, the base posture first:
`e2e_base_posture --live` **31 / 0**; then `run_regression.py` alone on the stack, started 2026-12-25T20:57:38Z,
source `398f31920436`): **263 suites, 21,664 passed, 0 failed, 5,833 s (97 min), Overall PASS**. The reference is
`20261225T150144` at `089c258d`: 262 suites, 21,436 passed, 0 failed. The difference is exactly this lane's suite
(`e2e_module_failover`, 227 / 0, 111.6 s) and the one check `fd312574` added to `e2e_projection_validation` (55
against the report's 54); every other suite's count is identical. No suite was re-run. `e2e_postgres_profile` 142 / 0.
`e2e_lifecycle_rekyc` ran last. Report: `regression-reports/20261225T205738.md` and `.json`. The stack was stopped
afterwards.

**Nothing is left for the owner's approval** in round 2: no step needed one.

## 11. Round 3 — integration review

Round 2 was verified READY_WITH_FOLLOWUPS at `d06b764e`. Round 3 pushes six small items as new commits; product/base
was NOT merged into the branch and the full regression was not re-run (the integrator runs it at merge).

| Item | Change | Proof |
|---|---|---|
| N1 (low): a body cut for falling below `--body-min-rate` closed the instance's connection with a FIN, so an instance reading Content-Length bytes (Auto-scoring's `raw_body`) got a short read and could keep a truncated document; the round-2 case accepted that (`len < 10000`) | before the close the front sets `SO_LINGER` 0 (`struct` imported): the instance's read fails with a reset and it applies nothing. "reset" in the docstring, the comment at the close and the guide's 408 row; decision 15 updated | §1i3: the stub records no request for `/api/trickle` (on either copy), and the 408 says the front reset its request. Mutation m33 (the `SO_LINGER` line dropped): caught, the stub recorded the 5 bytes it got (`[5]`) |
| N1 addendum (same defect, two more paths): once `endheaders` ran, a caller gone mid-body (ClientGone, also a caller the gateway's 300 s module route cut) and a malformed LATER chunk (ValueError, answered 400 "it was not forwarded", false by then) ended the instance's request with the `finally` FIN | one helper `abort_upstream(up)` (`SO_LINGER` 0 when `up.sock` is set, then close) on all three paths (too slow, gone, later chunk); the `finally` close stays for the paths that completed. The later-chunk 400 says the instance received an incomplete request, which the front reset, and it is not re-sent; before the connect it still says "not forwarded". Docstring, the chunk comment, the guide's 400 row and relay paragraph updated | §1i3, on the slow-body front: a caller that closes after 5 of 10000 Content-Length bytes leaves the stub no completed request; a malformed second chunk size is 400 with the started-request wording (never "not forwarded") and the stub records no completed request. Mutation m35 (the helper's `SO_LINGER` line dropped): caught, exactly those three cases failed (trickle, gone, badchunk: each stub recorded 5 bytes). m33 is now the too-slow path's `abort_upstream(up)` replaced by `up.close()` (no longer "the SO_LINGER line dropped") |
| N6 (nit): the 408 always said the instance "received an incomplete request", also when the slow part was a chunked body's first size line, read before the front connects | `too_slow(f, sent)`: before the connect "nothing was sent to the instance"; after it "the front reset its request to the instance before the body ended". The guide's caller paragraph adds the 504 `MODULE_TIMEOUT` of a connect to the selected copy that times out in the gap ("nothing was sent to it") | §1i3, on the slow-body front: a chunked POST whose size line trickles is 408 with the not-sent wording and no "reset"; neither stub records `/api/chunk-trickle`. Mutation m34 (`sent=True` before the connect): caught |
| N2 (low): the one-module `rm -sf <m>-a <m>-b` then `up -d --build` turned HA off for all three modules, leaving the other pairs as orphans holding their locks (their single copies exit 75 after 180 s and stay down) | the one-module variant is dropped from the guide's "Turn HA off" and the override's header: HA off is all modules or none with this layout | docs only |
| N3 (low): "never cut while a trickle cannot hold the slots" overstated the rate's effect | the guide (relay paragraph) and decision 15 state the residual: a sender at or just above the minimum rate holds a slot up to the gateway's 300 s module-route timeout, so 64 such senders hold every slot and every other caller gets 503 `MODULE_FRONT_BUSY` | docs only |
| N4 (nit): the header and §2 named merge `b35f464` (no such commit) | `2a79fc5`; §2 adds the `ec7ba03` row, names `d06b764` in the former "(this)" row and the round-3 commits | docs only |
| N5 (nit): the AI CAM anchor in §7 | `modules/ai-cam/scripts/run_stack.py` | docs only |

The round-2 rows of §10 (u5a-guard-front-1's "closed unfinished", u5a-deploy-docs-9's `rm -sf`) are kept as the record
of round 2; this section supersedes them.

**Mutations** (each on a copy, the front section run against it, as in §4):

| Mutation | Change | Result |
|---|---|---|
| control | none | front section 90 / 0 |
| m22 | a buffered read under a deadline instead of one receive | caught (4 failed: the 501 drain took 8.0 s) |
| m23 | a refusal counted against `--max-connections` | caught (the third request was 503) |
| m24 | the body-rate check removed | caught (3 failed: no 408, cut only at 30 s) |
| m33 | the too-slow path closes instead of `abort_upstream` | caught (the stub recorded a 5-byte body) |
| m34 | `sent=True` before the connect | caught (the 408 said "reset") |
| m35 | the helper's `SO_LINGER` line dropped | caught (3 failed: trickle, gone and badchunk each recorded 5 bytes) |

**Checks** (round 3 with its addendum, on this session's own processes, final code `179181d`): `e2e_module_failover`
whole **233 / 0** (227 + the six new checks; Auto-scoring 0 extras with 0 in doubt, FinExtract 0 extras with 1 in
doubt); `e2e_module_single_writer`
**44 / 0** (unchanged); `py_compile` of the front and the drill ok; `check_client_content.py` exit 0 before every
push.

§8 Q1–Q3 (cross-host lock, the FinExtractClient hint, non-root images) stay with the owner; no behaviour they touch
was changed. **Nothing is left for the owner's approval** in round 3.

## 12. Round 4

Round 3 and its addendum were verified READY_WITH_FOLLOWUPS at `9c64bb65`. No merge of product/base; no full
regression (the integrator runs it at merge).

| Item | Change | Proof |
|---|---|---|
| N7 (low): two early ends after `up.endheaders()` still reached the `finally`'s plain close (a FIN): (a) a caller that RESETS mid-body (`rfile.peek`'s ConnectionResetError landed in `except ConnectionError`, 502); (b) an instance that stops reading (the send timed out, 504). Any other caller OSError or unlisted exception did the same | `started = done = False` before the send; `started` after `endheaders()`, `done` after the body block (the chunked terminator included; no body is done at once); the `finally` calls `abort_upstream(up)` when started and not done, else `up.close()`. The per-path calls stay, so m33 stands. The guide's relay paragraph states the invariant (a FIN only after a complete body); §9's CLAUDE.md text adds the reset rule (a NEW early-end path needs no per-path call) | §1i3: a caller closing with SO_LINGER(1,0) after 5 of 10000 Content-Length bytes leaves the stub no completed request. §1 (relay front, `--read-timeout 1.5`): the stub's `/stall-read` sleeps 2.5 s before reading a 50 MB body; the caller gets 504 `MODULE_TIMEOUT` and the stub, resuming, records no completed request. m36 |
| Item 2, defence in depth in Auto-scoring (`raw_body` / `json_body` keep a read shorter than its Content-Length) | **NOT committed: lane a edits nothing under `modules/`** (common brief, line 243 and finding 12; `modules/autoscoring/**` is U5 lane c's). The fix and its test are handed over as `docs/handoff/u5-lane-a-autoscoring-short-body.patch` (it applies with `git apply --check` at this commit): `_require_whole(data, length)` after each `rfile.read(length)`, 400 `short_body` naming both lengths, before anything is parsed or stored; a test in `tests/test_intake.py` `OverHttp` (raw socket, analyst session, Content-Length 10000, `hello` as `note.txt`, `SHUT_WR`): 400 `short_body`, the case's documents unchanged | proven on a scratch copy of the module: the new test passes; the module's whole suite on the copy is 1,584 tests, 18 failures and 82 errors, exactly the set the UNMODIFIED module gives (1,583 tests, run both on a copy and in place: they need the vendored module's own git history and frontend, absent here). m37 (the `raw_body` check removed, on a copy): the test fails, `HTTP/1.1 200 OK` (the 5 bytes were stored) |
| Item 3: §11's N1 row named m33 as "the SO_LINGER line dropped" | m33 is the too-slow path's `abort_upstream(up)` replaced by `up.close()` | docs only |

**For the owner (or lane c), the exact command** to take item 2 into the module, on lane c's branch or after it
merges: `git apply docs/handoff/u5-lane-a-autoscoring-short-body.patch`, then from `modules/autoscoring`
`python3 -m unittest tests.test_intake.OverHttp.test_a_body_shorter_than_its_length_is_refused_and_nothing_stored`.
With the front's N7 fix in place, no relayed request reaches the module short; the patch covers a direct caller.

**Mutations** (each on a copy; the source tree untouched: `git diff --quiet -- docker scripts modules` exit 0 after
all of them):

| Mutation | Line changed | Failing checks | Counts |
|---|---|---|---|
| control | none | none | front section 93 / 0 |
| m33 | too-slow path: `abort_upstream(up)` → `up.close()` | the stub recorded `/api/trickle` (5 bytes) | 92 / 1 |
| m34 | `too_slow(f, sent=False)` → `sent=True` before the connect | the chunked first-size-line 408 said "reset" | 92 / 1 |
| m35 | `abort_upstream`'s SO_LINGER line → `pass` | trickle, gone, badchunk, caller reset, stall-read (each stub kept bytes) | 88 / 5 |
| m36 | the `finally` back to a plain `up.close()` | caller reset (`[5]`), stall-read (`[2883584]`: 2.9 MB of 50 MB) | 91 / 2 |
| m37 | Auto-scoring `raw_body`: `_require_whole` removed (module copy) | the new short-body test (`200 OK`) | 1 failed of 1 |

**Checks** (round 4, on this session's own processes, at `9cfe9e5`): `e2e_module_failover` whole **236 / 0**
(233 + the three new checks; Auto-scoring and FinExtract each 0 extras with 0 in doubt); `e2e_module_single_writer`
**44 / 0** (unchanged); `py_compile` of the front and the drill ok; `check_client_content.py` exit 0 before every
push.

§8 Q1–Q3 stay with the owner; no behaviour they touch was changed. Item 2 waits for its owner (above).

**Item 2, applied by the integrator in batch 4, with both tests:** the patch as handed over, plus a second test of the same shape for `json_body` (`test_a_json_body_shorter_than_its_length_is_refused_and_nothing_stored`: a whole, valid two-page annual-report JSON sent to `POST /api/cases/{id}/documents` under a Content-Length 500 bytes larger, then `SHUT_WR`; 400 `short_body`, the case's documents unchanged). `OverHttp` 11 / 0 on an OS-assigned port; m37 (`raw_body`'s `_require_whole` removed) fails the raw test and m37b (`json_body`'s removed) fails the JSON test (`HTTP/1.1 200 OK`, the document stored), each reverted with `git diff --quiet` 0.

## 13. Round 5

Round 4 was verified READY_WITH_FOLLOWUPS at `76e7ec4e`. No merge of product/base; no full regression (the
integrator runs it at merge).

| Item | Change | Proof |
|---|---|---|
| N9 (low, introduced in round 4): `started = done = False` was first set after the connect, so a refused (502) or timed-out (504) connect reached the `finally`'s test unbound: the caller had its answer, then socketserver's `handle_error` printed the caller's address and a traceback (every request while the dead copy was still selected during `--fall`) | the flags are set right after `http.client.HTTPConnection(...)`, before the outer `try`; the later assignment is dropped. Nothing reads them in between, so every other path is unchanged | 1k: no "Traceback" and no "Exception occurred during processing" in `fr.stderr()`, with a 502 `MODULE_CONNECTION_LOST` in `statuses` as the witness that a refused connect happened; the same stderr check beside each module drill's `MODULE_FRONT_TWO_SERVING` checks (d) and (i), for Auto-scoring and FinExtract. m38 |
| Nit: §1i3's caller-reset case passed vacuously if `frs` stopped forwarding | the stub records each user request's path once its headers are in, before the body is read (`heads`); the case checks `/api/reset` is in `heads` and in no completed request | m39 |
| Nit: the front's docstring listed the early-end paths | it states the invariant the `finally` enforces (once the instance has the headers, a body not sent to its end is reset, whatever ended it; a FIN only after a complete body; a new early-end path needs no abort of its own) | docs only |
| The Auto-scoring short-body patch | no action: the integrator applies `docs/handoff/u5-lane-a-autoscoring-short-body.patch` as its own commit at the next merge, with a `json_body` test of its own; nothing under `modules/` was touched (applied by the integrator in batch 4; see the paragraph before §13) | — |

**Mutations** (each on a copy; `git diff --quiet -- docker scripts modules` exit 0 after all of them):

| Mutation | Line changed | Failing checks | Counts |
|---|---|---|---|
| control | none | none | front section 95 / 0 |
| m38 | `started = done = False` moved back after `up.sock.settimeout(...)` | 1k "the front's stderr holds no traceback and no request report"; in the module drills (d) "the front's stderr holds no traceback and no request report" for Auto-scoring and for FinExtract. The (i) handover check cannot fail under m38, by construction: (h) restarts the front as `<name>-bc` with a fresh log, its calls while NONE are 503 before any connect, its other calls go to B once it serves again, and (i) calls the front only once it serves C, so no connect in either can fail; (d) is the module drills' witness (corrected in round 6) | front 94 / 1; Auto-scoring 46 / 1; FinExtract 43 / 1 |
| m39 | the drill's `/api/reset` request carries a second `Content-Length: 9999` (refused 400 by the front, nothing forwarded) | the reset case: `heads` `[]` and no completed request `[]` (the round-4 check, no completed request, would have passed) | front 94 / 1 |

**Checks** (round 5, on this session's own processes, at `fb97981`): `e2e_module_failover` whole **242 / 0** (236
+ the six new checks); `e2e_module_single_writer` **44 / 0** (unchanged); `py_compile` of the front and the drill
ok; `check_client_content.py` exit 0 before every push.

§8 Q1–Q3 stay with the owner; no behaviour they touch was changed. Nothing waits for the owner's approval.

## 14. Round 6

Round 5 was verified READY_WITH_FOLLOWUPS at `37e60375`. No merge of product/base; no full regression (the
integrator runs it at merge).

| Item | Change | Proof |
|---|---|---|
| Low, pre-existing: a caller that RESETS while the front reads its request line or headers (an idle keep-alive connection after a 200, a TCP health check closing with RST) or before a chunked body's first size line made socketserver print the caller's address and a ConnectionResetError traceback | `Handler.handle()` calls `super().handle()` and on `ConnectionError` sets `close_connection`; the pre-connect body read catches `(ClientGone, OSError)` (before the connect only the caller's socket is read). Nothing is answered to a caller that is gone, nothing relayed; upstream errors are still caught in `_relay_counted` and `_send_response`, so no answered path changes | §1i3 on `frs`: (a) a raw keep-alive GET, its 200 read to its Content-Length, then an RST close; (b) a chunked POST's headers only, 0.4 s, then an RST, its path in no stub's `heads`. Each: `no_traceback()` on what `frs.stderr()` gained in that case only, and the next request is 200. m40 |
| Nit: §13's m38 row said (i) did not fail "in these runs" | (i) cannot fail under m38 by construction ((h) restarts the front with a fresh log; its NONE calls are 503 before any connect; its other calls and (i)'s go to a serving copy), and (d) is the module drills' witness | docs only |

**Mutations** (on a copy; `git diff --quiet -- docker scripts modules` exit 0 after it):

| Mutation | Line changed | Failing checks | Counts |
|---|---|---|---|
| control | none | none | front section `RESULT: 97 passed, 0 failed` |
| m40 | `Handler.handle` renamed away (so the base class's runs) and `except (ClientGone, OSError):` back to `except ClientGone:` | (a) "a keep-alive connection reset after its 200 prints nothing on the front's stderr …"; (b) "a chunked POST reset while the front reads its first size line prints nothing …" | front section `RESULT: 95 passed, 2 failed` |

**Checks** (round 6, on this session's own processes, at `e7701db`): `e2e_module_failover` whole
`RESULT: 244 passed, 0 failed` (242 + the two new checks); `e2e_module_single_writer` `RESULT: 44 passed, 0 failed`
(unchanged); `py_compile` of the front and the drill ok; `check_client_content.py` exit 0 before every push.

§8 Q1–Q3 stay with the owner; the Auto-scoring patch is the integrator's; nothing under `modules/` was touched.
Nothing waits for the owner's approval.

## 15. Round 7

Round 6 was verified READY_WITH_FOLLOWUPS at `3840bf35`. A record fix only: no product code, no drill change, no
run. The drill has no switch that runs one section: `main()` runs every section and prints only the whole drill's
`RESULT:` line, after its clean-up check. The front-section counts of §4, §10–§14 (the "scratch runner") came from
this session's scratch helper `run_mut.py`, which is not committed. This section names it exactly, so the rows can be
re-run. No `--section` option was added to the drill: the drill stays byte for byte as it is.

**What the runner does, for one row** (its `child(name)`), from the repository root:

```python
import os, sys, types, shutil
SUITE = "scripts/e2e_module_failover.py"
mutated_front = None          # control: None; m38 / m40: the path of a mutated copy of docker/module_front.py
drill_source = SUITE          # control, m38, m40: the drill itself; m39: a mutated copy of the drill
mod = types.ModuleType("drill"); mod.__file__ = os.path.abspath(SUITE)   # so ROOT resolves to this repository
exec(compile(open(drill_source).read(), mod.__file__, "exec"), mod.__dict__)   # defines; main() is not called
if mutated_front:
    mod.FRONT = mutated_front  # the drill reads its module-level FRONT (line 69) when it starts each front
try:
    mod.section_front()
except Exception as e:
    mod.check(False, "section raised", repr(e))
finally:
    for g in mod.GROUPS:
        mod.kill_group(g)
    shutil.rmtree(mod.TMP, ignore_errors=True)
print(f"MUTRESULT <name>: {mod.passed} passed, {mod.failed} failed")
```

Each mutated copy is the source with ONE exact substitution (each `old` must occur once), written to a scratch file:

| Row | Copy of | `old` → `new` |
|---|---|---|
| control | none | none |
| m38 | `docker/module_front.py` | delete the line `        started = done = False      # set before the try: a failed connect reaches the finally too`; and `            up.sock.settimeout(f.a.read_timeout)` + newline + `            try:` → the same with `            started = done = False` between them |
| m39 | `scripts/e2e_module_failover.py` | `POST /api/reset HTTP/1.1\r\nHost: x\r\nContent-Length: 10000\r\n\r\nxxxxx` → `POST /api/reset HTTP/1.1\r\nHost: x\r\nContent-Length: 10000\r\nContent-Length: 9999\r\n\r\nxxxxx` (the `/api/reset` request, the only line holding it; each `\r` and `\n` is the source's literal two-character escape, a backslash and a letter, not a CR or LF byte) |
| m40 | `docker/module_front.py` | `    def handle(self):` → `    def handle_unused(self):`; and `        except (ClientGone, OSError):     # before the connect only the caller's socket is read: the caller is gone` → `        except ClientGone:` |

The module-drill rows of m38 (§13: Auto-scoring 46 / 1, FinExtract 43 / 1) ran the same way, with
`mod.autoscoring_drill(lambda ph, fr: None)` or `mod.finextract_drill()` in place of `mod.section_front()`.

**How its counts differ from the drill's own line.** The runner prints `MUTRESULT <name>: N passed, M failed`, never
`RESULT:`. The `RESULT:` lines §14 quotes for the front section (control `97 passed, 0 failed`, m40
`95 passed, 2 failed`) are that runner's `MUTRESULT` line with its label rendered as `RESULT:`; the counts are the
runner's. They count `section_front`'s checks only: no other section, and not the clean-up check that `main()` adds
before its own `RESULT:` line (the runner kills the groups without checking). §13's control 95 / 0, m38 94 / 1 and
m39 94 / 1 are the same runner's front-section counts at `fb97981`; §14's at `e7701db`. The whole-drill lines (242 /
0 at `fb97981`, 244 / 0 at `e7701db`) come from `python3 scripts/e2e_module_failover.py` with no argument.
None of the recorded counts is changed here.

## 16. Round 8

Rounds 1-7 are merged into product/base. `origin/product/base` merged at `d9b35f06` (no conflict). The spec is
`docs/KNOWN-DEFECTS.md` MH-1..MH-4, now closed there with what fixed each. No full regression: nothing outside the
module front and its drills changed (the CLAUDE.md front bullet records the new rules).

| Item | Change | Proof |
|---|---|---|
| MH-1 (low): a chunk-size line cut by the end of the caller's stream (`5`, no CRLF) was read as a size, so for the first size line the front opened the instance's request for a caller already gone | `BodyInput.readline` raises `ClientGone` when the stream ends before a line end (never a short line). The pre-connect catch is unchanged (`except (ClientGone, OSError)`) and ends the request with nothing relayed | §1i3 on `frs`: a chunked POST of `5`, then `SHUT_WR`: `/api/chunk-cut` in no stub's `heads`, nothing answered, nothing on the front's stderr, the next request 200. m41 |
| MH-2 (low): after a refused (502) or timed-out (504) connect, `drain()` opened a fresh `body_reader` although the relay's reader had already consumed the first chunk-size line | `body_reader` keeps its `BodyInput` on the handler; `drain(body)` takes the relay's own iterator and re-bounds that reader to `DrainDeadline(DRAIN_SECONDS)`; both failed-connect paths call `self.drain(body)`. The bound (1 MiB, 2 s) is unchanged; every other refusal still drains a fresh reader (it has read nothing) | new §1p (front `drainrelay`, `--fall 1000`, `--connect-timeout 0.5`): `5`, 0.3 s, `abcde` (hex, so a mis-framed drain reads a 0xabcde-byte chunk), 0.3 s, `5 world 0`. Refused (the copy stopped): 502 `MODULE_CONNECTION_LOST`; timed out (the copy's port held by a listener with a full accept queue): 504 `MODULE_TIMEOUT`; each answered < 0.8 s after the last send, no reset; no traceback; nothing at the other copy. m42 |
| MH-3 (test only): each module drill's writer stamped an answer after `write()` returned, so A's last answer could be taken as the first acknowledged write | each answer carries its SEND time (stamped before `write()`); `first_ok` is the first 2xx whose request was sent after `t_kill`. The writer's tuple gains the send time as its sixth field; the in-doubt / not-sent counts read `*_` | plant `PLANT_HOLD_ANSWER_ACROSS_KILL` (module attribute, False in every drill run): the writer holds one 2xx A gave before the kill and stamps it after. p43 (plant, drill as it is) green; m43 (plant, `first_ok` back on the answer stamp) red with the 0.0 s signature |
| MH-4 (a): the drill deleted its temporary directory on a failure | `main()` keeps `TMP` when any check failed and prints `KEPT: … <path>` (fronts' stderr, copies' logs and state files, the stores and their history). The helper keeps it only with `--keep` | read |
| MH-4 (b): what kept the dead copy's connection open | **not reproduced in 45 runs** of the FinExtract drill at this round's start (before the keepalive): 30 plain, 15 under 8 CPU hogs and two loopback UDP floods. Every run 44 / 0; kill to first acknowledged write 5.2–6.7 s; 20 of the 45 had a write in flight at the kill, each answered 502 0.0 s after it. `/proc/net/softnet_stat` showed no drop at any time. Ruled out: the guard execs in place in both modes (no helper process); FinExtract is one uvicorn process (`subprocess.run` closes descriptors); a self-connect to the dead port answers BadStatusLine at once for a 30 KB body (and would not be applied, while the batch 5 record has extras 1 = in doubt 1, i.e. the hung write was applied, which fits the write in flight at the kill). What remains: every prompt end of a dead copy's connection rests on one FIN or one unretransmitted reset (the reset a socket holding unread bytes sends at exit, or the listener's reset of its queued connections); if it never arrives the front waits in `getresponse()` until `--read-timeout`. Which one was lost in batch 5 is not known. **Defence in the front:** TCP keepalive on the connection to the instance (`keepalive()`, `--upstream-keepalive` 5 s idle, a probe a second, three; must be positive, 78 otherwise). A probe to a host without the connection is reset, so the caller is answered 502 `MODULE_CONNECTION_LOST` ("may or may not have been applied") within seconds; a live or SIGSTOPped copy's host answers the probes, so no call is cut | new §1q: a stub path `/vanish` takes the request, then drops its connection in TCP repair mode (no FIN, no reset): on a front at the default 300 s read timeout the caller gets 502 at 5.0 s; the request reached the selected copy once; the next request 200; no traceback. 1a: `--upstream-keepalive 0` exits 78. m44. On a host that refuses `TCP_REPAIR` (no CAP_NET_ADMIN) 1q prints `NOT RUN` and counts nothing |
| MH-4 (c): the bound equalled the client timeout | `TAKEOVER_BOUND = 120.0` and `WRITE_TIMEOUT = TAKEOVER_BOUND + 60.0` at the drill's top; both module writes use `WRITE_TIMEOUT` (Auto-scoring's was 60 s, below the bound); the bound check names both; `first_ok` waits `WRITE_TIMEOUT + 30`. Each drill prints the write in flight at the kill, its answer and when | read in every run's log |
| §15's recipe | committed as `scripts/_module_failover_mutrun.py <row> [--section front\|autoscoring\|finextract] [--keep] [--list]` with rows control, m38–m44, p43; each row's substitutions must each occur exactly once (else exit 2 naming it); prints `MUTRESULT <row> <section>: N passed, M failed` (the section's checks only, as §15 states). m38's second substitution now anchors on the `keepalive(...)` line, which sits between `settimeout` and `try:` | the table below |

**Mutations** (`python3 scripts/_module_failover_mutrun.py <row>` at `fdf2d193`, m38 re-run at the tip after its anchor moved; `git diff --quiet -- docker scripts modules` exit 0 after all of them):

| Row | Line changed | Failing checks | Counts |
|---|---|---|---|
| control | none | none | front `108 passed, 0 failed` |
| m38 | `started = done = False` moved back after the connect | 1k stderr; 1p stderr | front 106 / 2 |
| m39 | `/api/reset` given a second Content-Length | the reset case | front 107 / 1 |
| m40 | `handle()` renamed away, the pre-connect catch back to `ClientGone` | 1i3 (a), (b) | front 106 / 2 |
| m41 (MH-1) | `readline` back to `return out` at the end of the stream | the cut-size-line case (`heads` `['/api/chunk-cut']`) | front 107 / 1 |
| m42 (MH-2) | both failed-connect drains back to `self.drain()` | 1p refused (502 at 1.40 s after the last send) and timed out (504 at 1.90 s) | front 106 / 2 |
| m44 (MH-4) | the `keepalive(...)` line deleted | 1q (the caller's 40 s timeout, `conn:TimeoutError`) | front 107 / 1 |
| p43 (MH-3) | the plant on, the drill as it is | none (kill to first acknowledged write 3.1 s) | Auto-scoring 47 / 0 |
| m43 (MH-3) | the plant on, `first_ok` on the answer stamp | B's state ACTIVE, first 2xx from B, the settle, the ids listed, B's no `--seed` (logged "0.0 s") | Auto-scoring 42 / 5 |

**Checks** (this session's own processes, OS-assigned ports only; JDK 25 fetched into the scratchpad for the private
config + risk jars): `e2e_module_failover` whole, three runs at `cb0e7c7a` + the CLAUDE.md / KNOWN-DEFECTS commit
(drill and front as at the tip but for the helper's m38 anchor): `RESULT: 255 passed, 0 failed` ×3 (244 + 11: MH-1
1, 1p 5, 1q 4, 1a 1; Auto-scoring 3.1 / 3.4 s, FinExtract 5.4 s each); `e2e_module_single_writer`
`RESULT: 44 passed, 0 failed`; `e2e_gateway_module_trust` 47 / 0; `e2e_airgap_check` 111 / 0;
`check_client_content.py` exit 0 before every push.

**Left open.** (1) MH-4's cause is not known: the keepalive bounds the symptom (a lost end of connection) to seconds,
and a failed drill now keeps what is needed to read the next occurrence. (2) 1q needs CAP_NET_ADMIN for TCP repair; a
host without it prints NOT RUN, so a regression host without it does not prove the keepalive. (3) `docs/MODULE-HA.md`
(outside this round's files) does not yet name `--upstream-keepalive`; the CLAUDE.md front bullet does. (4) §8 Q1–Q3
stay with the owner. Nothing under `modules/` was touched.

Tip of the round's work: `55be6a9c` (this line's own commit records it and changes nothing else).
