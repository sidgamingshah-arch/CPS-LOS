# Built-in modules: active / passive on one store

Week U5 lane a. The three built-in Python modules (FinExtract :8091, AI CAM :8092 with its ten internal services,
Auto-scoring :8093) keep their state in SQLite files under one store directory each. Two processes writing one SQLite
file corrupt it, so a module has one writer at a time (F5, `docs/DEPLOYMENT-HA-DR.md` §8). This page describes how a
module runs as **two copies on that ONE store, one active and one passive**, how the passive one takes over, and what
is and is not proven.

It is not two writers. At every moment one process writes the store; "More than one instance of a module needs its own
store moved to a shared database first; that is not built" (HA-DR §8) stays true.

## 1. The pieces

| Piece | Where | What it does |
|---|---|---|
| The single-writer guard, standby mode | `docker/module_single_writer.py` | Chosen by `HELIX_SINGLE_WRITER_MODE=standby` (absent or `single` = F5, byte for byte). Waits for the store's lock with no deadline, does not run the module (so it does not listen), and runs it only once it holds the lock |
| The takeover record | `<store>/.helix-single-writer.history` | One JSON line per acquisition by a standby copy (`helix.single-writer-history/1`): `epoch`, `acquiredAt`, `host`, `pid`, `waitedSeconds`, `takeover`, `previousPid`, `settleSeconds`, and `tornPrevious` after a torn last line. A host name and a pid only: no personal data |
| The local state | `HELIX_SINGLE_WRITER_STATE` (default `/tmp/helix-single-writer.state`, never inside the store) | `STANDBY <pid>` from the start, `ACTIVE <pid> <epoch>` just before the module runs |
| The probe | `module_single_writer.py --probe [--state <file>] -- <health command>` | A live standby is healthy (exit 0); an active copy answers with the health command's exit code; anything else is 1. Never opens the store |
| The health-gated front | `docker/module_front.py`, image `docker/Dockerfile.module-front` | Holds the callers' unchanged address and forwards every request to the ONE copy whose health passes |
| The compose override | `docker-compose.module-ha.yml` (opt-in, never auto-loaded) | Two copies per module on the one volume, the front on the module's own service name |
| The drill | `scripts/e2e_module_failover.py` | Proves the takeover on Auto-scoring and FinExtract, the front's rules, the guard's standby mode, the Java client's view and the override |

### The guard's standby mode

- `HELIX_SINGLE_WRITER_MODE`: `single` (absent or empty: the F5 behaviour, same waits, messages, exit codes and
  lock-file content, no history and no state file) or `standby`. Anything else exits **78** `MODULE_GUARD_CONFIG_INVALID`
  and the module never runs. The image's CMD is unchanged: the mode is environment, never command line, so the S7 / D5
  lint and the F5 golden see the same command.
- A standby waits while the lock is held (EACCES / EAGAIN) with no deadline; `--wait-seconds` is not applied. It says
  once "standing by on <store>; the module starts when this copy holds the store". A lock error that is not contention
  (ENOLCK, EINVAL, EOPNOTSUPP, EIO) is still **71** `MODULE_STORE_LOCK_UNSUPPORTED` at once. SIGTERM / SIGINT while
  standing by ends the guard; the module never ran.
- A store the guard cannot write is **71** in one line, the module not started, never a traceback:
  - the lock file cannot be opened or written (a read-only store: EROFS on its open; a full disk: ENOSPC on its write;
    anything at its path that is not a file) prints `MODULE_STORE_LOCK_FILE_UNWRITABLE: the lock file <store>/
    .helix-single-writer.lock could not be opened or written: <error> (errno <n>); the module was not started`;
  - the history cannot be read or written prints `MODULE_STORE_HISTORY_UNWRITABLE: the history <store>/
    .helix-single-writer.history could not be read or written: <error> (errno <n>); the module was not started`, and
    the lock is released.

  On a read-only store the lock file's open fails first, so that case prints the first line. A last history line with
  no newline is flagged `tornPrevious`; its epoch still counts when it parses, so an epoch is never handed out twice.
- The guard's arguments: `--probe` with `--store`, and `--state` without `--probe`, are refused **78**
  `MODULE_GUARD_CONFIG_INVALID`.
- Once it holds the lock it appends the history line (`O_APPEND`, then `fsync` of the file and of the store
  directory), waits `HELIX_SINGLE_WRITER_SETTLE_SECONDS` (default **5**, 0 to 120, else 78) when it took over a lock
  that was held, writes `ACTIVE`, and execs the module exactly as the single mode does (same pid, the lock inherited).
  The settle covers the window between the old holder's last descriptor closing and the rest of its process tree
  being gone; it is not a substitute for a runtime that kills the whole tree.
- The state file is refused (78) inside the store, and when it already names a LIVE process other than this guard
  ("another copy writes this state file"): two copies on one host must each have their own. A dead pid, or the guard's
  own (a container restarted with pid 1 again), is overwritten. `STANDBY` is written before the first lock attempt, so
  a restarted container never shows the previous run's `ACTIVE`.

### The front

```
python module_front.py --listen 0.0.0.0:8093 --module autoscoring \
    --backend http://autoscoring-a:8093 --backend http://autoscoring-b:8093 \
    --health-path /api/health --health-host autoscoring --health-json status=ok --status-file /tmp/module-front.status
```

- **Health.** A probe per backend every `--interval` (2 s), its own `--connect-timeout` (2 s). A backend becomes healthy
  after `--rise` (2) consecutive passing answers (2xx, and each `--health-json` key) and unhealthy after `--fall` (2)
  failures. The probe sends `--health-host` as its Host (default `localhost`, never the listen address). A deployment
  passes the callers' own name (`autoscoring`), never a copy's (`autoscoring-a`): Auto-scoring answers only the Host
  names on its allowed list and refuses any other 421.
- **Selection.** Sticky: the selected backend is kept while it is healthy; when it is not, the first backend in list
  order that is healthy and passed its latest probe (else the first healthy one). Every request goes to the selected
  backend only, never round-robin, never retried (not even a GET).
- **Fail closed on two.** When two backends both passed their LATEST probe, nothing is forwarded. The test reads the
  latest probe, never the rise / fall state, so a legitimate takeover (the dead active still "healthy" until `fall`
  while the new one has already risen) is never mistaken for it. With the guard this never happens: a standby does not
  listen. It happens when the copies were given different stores, or when a file system does not honour the lock.
  The refusal is **latched**: once two have answered it holds until all but one have failed `--fall` probes in a row,
  and then the one left is selected. One failed probe (a pause, a busy host) never lifts it, so writes are never split
  between two stores for one interval.
- **Refusals** (`{"code", "message"}`, one sentence each):

  | Status | Code | When |
  |---|---|---|
  | 503 (+ `Retry-After: 5`) | `MODULE_UNAVAILABLE` | no healthy instance, or no health round completed for max(10 s, 5 × `--interval`) |
  | 503 | `MODULE_TWO_INSTANCES_SERVING` | two instances answer at once |
  | 503 | `MODULE_FRONT_BUSY` | `--max-connections` (64) relayed requests already in flight; refusals never count |
  | 502 | `MODULE_CONNECTION_LOST` | the instance refused, reset or closed before its answer's headers; never retried |
  | 504 | `MODULE_TIMEOUT` | no answer's headers within `--read-timeout` (300 s, the gateway's module routes) |
  | 501 | `MODULE_FRONT_UPGRADE_NOT_SUPPORTED` | a request asking for a protocol upgrade |
  | 400 | `MODULE_FRONT_BAD_REQUEST` | an ambiguous framing: two Content-Length headers, one that is not plain digits, a Transfer-Encoding other than exactly `chunked`, a chunk size that is not plain hex, a folded header value. Before the instance is contacted the request was not forwarded; a malformed LATER chunk comes after its headers and earlier chunks were sent, so the instance received an incomplete request, which the front resets, never re-sent |
  | 408 | `MODULE_FRONT_BODY_TOO_SLOW` | a relayed request body fell below `--body-min-rate` (1024 bytes a second) after `--body-grace` (30 s). When the first chunk size of a chunked body is the slow part, nothing was sent to the instance; otherwise the front resets the instance's connection before the body ended (a reset, not a close: the instance's read fails instead of returning a short body, so it applies nothing), never re-sent |

  After the answer's headers were relayed, a broken stream closes the client's connection; the status cannot change.
  The first chunk size of a chunked request is read before the instance is contacted; a later malformed chunk resets
  the upstream request (the front re-chunks, so the instance never sees a second request). The invariant:
  once the instance has the request's headers, a body not sent to its end is RESET when the relay ends, whatever
  ended it (the caller gone or resetting mid-body, including a caller the gateway's 300 s module route cut; a body
  too slow; a malformed later chunk; the instance not reading until `--read-timeout`; any other error); the
  connection is closed with a FIN only after a complete body. An instance reading Content-Length bytes gets a failed
  read, never a short body it could keep. The front protects only relayed requests, so a module reading Content-Length bytes refuses
  a short read itself: Auto-scoring's `raw_body` / `json_body` answer 400 `short_body` and store nothing (the
  handed-over patch, applied by the integrator in batch 4, with both tests). Auto-scoring also reads a request body
  before it takes its one write lock (batch 4), so a caller that stalls or trickles a body, through the front or
  directly, never holds the module's other writes behind it (`tests/test_intake.py` `OverHttp`, on
  `POST /api/cases/{id}/documents` and `/financials`). A refused request is answered outside the `--max-connections` count, after its body is drained to at
  most 1 MiB and 2 s IN TOTAL from the start of the drain, then the connection closes. A relayed body must keep up
  `--body-min-rate` after `--body-grace`: by any moment, grace + bytes received / rate seconds may have passed, never
  more. The residual: a sender at or just above the minimum rate is never cut, so it holds its slot up to the
  gateway's 300 s module-route timeout; 64 such senders hold every slot and every other caller gets 503
  `MODULE_FRONT_BUSY` meanwhile. A body is read one receive at a time with each receive's timeout set to what its bound leaves (a timeout set
  before a buffered `read(n)` or `readline()` would bound one receive, not the call). Once the body is in, the
  client's idle timeout (`--read-timeout`) applies again. Each
  health round has one deadline (`--connect-timeout` + max(`--interval`, 1 s) + 2 s): a probe still running past it
  counts as failed. SIGTERM stops the front at once.
- **Relay.** Request and response headers verbatim (Host, `X-Actor`, `X-CPS-Roles`, `Authorization` included) except
  the hop-by-hop set and the names `Connection` lists. `Forwarded`, `X-Forwarded-*` and `X-Real-IP` (also spelled with underscores) are stripped and
  none is added: AI CAM decides trust by the peer address, and the front must not become a way to claim another one.
  Bodies stream both ways (Content-Length and chunked); a 3xx is relayed, never followed; client keep-alive is kept, so
  a Java client's pooled connection to the front survives a failover.
- **No surface of its own.** Every path is the module's. No request is logged (an `X-Actor` value is a person's
  identifier). The state goes to `--status-file` (`helix.module-front-status/1`: module, state `SERVING` / `NONE` /
  `TWO_SERVING`, since, selected, each backend's url / healthy / latest probe / consecutive / last change) and one
  stderr line per change (`MODULE_FRONT_SELECTED <backend>`, `MODULE_FRONT_NONE`, `MODULE_FRONT_TWO_SERVING`).
  `--probe-status <file>` exits 0 only while the state is `SERVING` and the file is fresh; it names no copy (the
  status file's `selected` does).
- **Exit codes.** **78** `MODULE_FRONT_CONFIG_INVALID` (one line, nothing listens): `--listen`, `--module` or
  `--health-path` missing; a `--listen` that is not host:port, a `--health-path` not starting with `/`, a
  `--health-host` that is not a host name; fewer than two `--backend`; a backend that is not plain `http://host:port`
  (no path, query, fragment or user information) or is named twice; a `--health-json` that is not key=value; an
  `--interval`, `--connect-timeout`, `--read-timeout`, `--body-min-rate` or `--body-grace` that is not positive;
  `--rise`, `--fall` or `--max-connections` below 1. **71** when it cannot listen on `--listen`. **0** on SIGTERM.
- **Egress.** The front connects only to its configured backends, on the module's own network: an internal relay,
  not an egress path. It needs no air-gap allow-list entry.

### What a caller sees

The callers keep their address and change nothing. During the gap between the active's death and the standby's first
answer the front answers 502 or 503 `MODULE_UNAVAILABLE`, which every caller already treats as an absent module. A
502 is one of two things: a request the dead copy may or may not have applied (it was sent; the message says so), or
a connection the dead copy refused while it was still selected during `--fall`, which was never sent ("the request
was not sent"). A connect to the selected copy that times out in the gap is 504 `MODULE_TIMEOUT` ("nothing was sent
to it").

When the health answer is slower than `--connect-timeout` for `--fall` probes in a row, the front deselects the only
copy although it is serving, and callers see 503 `MODULE_UNAVAILABLE` until `--rise` probes pass again. FinExtract's
front runs `--fall 5`, because an upload's analysis holds FinExtract's event loop (its health cannot answer meanwhile);
a dead copy still fails its probe at once (refused, or its name no longer resolves), so this delays its deselection
only by a few probes, which overlap the standby's settle and boot.

| Caller | Client | A front 503 | A refused connection |
|---|---|---|---|
| risk, Auto-scoring status | `AutoscoringClient.health` | `up=false`: status `BUILT_IN_FALLBACK`, "Auto-scoring is not reachable." (200) | the same |
| risk, Auto-scoring answers | `AutoscoringClient.answers` | `ModuleRefused`: answers status `REFUSED`, every question the built-in heuristic labelled BUILT_IN | `ModuleUnreachable`: status `UNREACHABLE`, the same built-in answers |
| config, PD calibration import | `AutoscoringClient` (config) | 502 "Auto-scoring failed to … (503)", naming the hand-authored RATING_PD_MAP path | 502 "… is not reachable", naming the same path |
| origination, FinExtract adoption | `FinExtractClient` | 502 quoting the front's refusal; the Doc Intelligence hint is NOT appended | 502 "FinExtract is not reachable", naming the Doc Intelligence fallback |
| decision, AI CAM | `AiCamClient` | 502 "AI CAM refused to …" quoting the front's message; nothing is drafted in its place | 502 naming AI CAM as unreachable; nothing drafted |

Every caller fails soft or refuses with a 502; none writes a figure. The wording differs between the two failure
shapes, and origination's 503 path omits the fallback hint (a finding, recorded in the handoff
`docs/handoff/u5-lane-a.md` §5 "The Java clients", with the owner question §8 Q2; not changed here: Java is outside
this lane).

Only the first row is the drill's: it reads risk's status before, during and after a takeover with no restart and no
configuration change. The other four rows, the Auto-scoring answers row included, are read from the clients' code
(the same handoff subsection, with each client's `file:line`).

## 2. Topology per runtime

**Compose (hot standby, opt-in).**

```
docker compose -f docker-compose.yml -f docker-compose.module-ha.yml up --build
```

Per module the override runs `<m>-a` and `<m>-b` (the module's own Dockerfile and CMD, the base service's environment
unchanged plus `HELIX_SINGLE_WRITER_MODE: standby` and a 5 s settle, the SAME `<m>-data:/data` volume, the module's own
network only, no published port, `no-new-privileges`, `restart: unless-stopped`, the image's HEALTHCHECK wrapped in
`--probe`), and turns the base service `<m>` itself into the front (`!override` / `!reset`: its build, command and
network replaced, its environment and volumes emptied, `restart: unless-stopped` and `init: true` added), so the
callers' name and port hold. It needs Docker Compose
2.24.4 or later. `docker-compose.yml` is unchanged; the file is never named `docker-compose.override.yml` (which
Compose would load on its own). AI CAM's front is on aicam-net's pinned subnet, so `CAM_CPS_TRUSTED_CLIENTS` is
unchanged; both AI CAM copies read the one signing secret on the store by construction (the secret file is on the
store, `docker/Dockerfile.aicam:72`), not proven by a drill (§3). Compose does not restart an unhealthy container: a
hung active is a runbook step (below). The front shares the module's default image tag (`<project>-<m>`), so
`--build` is required whenever HA is switched on or off (§4).

**Kubernetes (lane b's chart; a mapping, nothing built here).** The chart runs every module at ONE replica with
`Recreate`. Active / passive there would map as: the Service is the front (it routes only to ready pods); readiness is
the module's own health, which a standby fails because it does not listen; liveness is `--probe`, which a standby
passes; every probe sends an allowed Host; two replicas need a ReadWriteMany volume that serves POSIX locks across
nodes. Not built, not proven.

**AWS ECS (cold standby, unchanged).** One task per module (`deploy/aws` D5): the scheduler replaces a dead task, and
the new task's guard waits up to 180 s for a crashed task's lock lease. A hot standby on ECS is a follow-up: ECS has
no separate readiness (a standby task would be replaced or sent traffic), Service Connect's health gating is unproven
here, the reference allows exactly one load balancer, and EFS's cross-host lock is unproven.

## 3. What is proven, and what is not

Proven by `e2e_module_failover`, on one host and a local file system: the whole process group of the active killed
(SIGKILL) mid-write; the standby takes the lock only after the old group is gone, records epoch 2, honours the settle,
and serves through the SAME front address; every acknowledged write is present; Auto-scoring is not re-seeded; at most
one POSIX write lock on the lock file at every 50 ms sample; `PRAGMA integrity_check` is `ok`; a hung active
(SIGSTOP) is deselected and NOT taken over (it still holds the lock); a graceful SIGTERM hands over. The time from the
kill to the first acknowledged write is printed as an observation; the RTO stays **Not stated** until measured in a
deployment.

Proven for Auto-scoring and FinExtract only. Not proven:
1. The lock across hosts, on EFS or any network file system (open question).
2. A host or power loss: Auto-scoring runs SQLite with `synchronous = NORMAL`, so a committed transaction survives a
   process death, not necessarily a power loss.
3. A runtime that kills only AI CAM's supervisor: the lock is held by the supervisor, and its ten children would keep
   writing. Supported only where the runtime kills the whole process tree (a container, a pod).
4. AI CAM's takeover. Its drill (tier 3) was cut, so the reuse of the signing secret, the survival of a memo write and
   the integrity of its stores after a takeover are not proven. The override ships the AI CAM pair; treat it as
   unproven until that drill runs.

## 4. Runbooks

**Run the drill.** `python3 scripts/e2e_module_failover.py` (Linux; FinExtract's `.venv` from
`modules/finextract/cps-run.sh start`). It binds only OS-assigned ports and never touches the shared modules.

**A hung active** (the front answers 503 `MODULE_UNAVAILABLE`, the copy is up but its health fails). The standby
cannot take over: the hung process still holds the lock. On compose:
1. Name the active copy from the front's status file, never by assuming `-a` (after one takeover it is `-b`):
   `docker compose -f docker-compose.yml -f docker-compose.module-ha.yml exec <m> cat /tmp/module-front.status`; the
   host in `selected` is the copy's service name. (The store history's last line names it only by its container's
   host name, under Compose the container id, and its pid.)
2. Restart it: `docker compose -f docker-compose.yml -f docker-compose.module-ha.yml restart <active>` (SIGTERM, then
   SIGKILL after the stop timeout, then a fresh start). The standby takes over; the restarted copy comes back as the
   new standby once the other holds the lock. `kill <active>` followed by `start <active>` does the same.

Never `kill` or `stop` alone: Docker treats both as a manual stop, so `restart: unless-stopped` does NOT bring the copy
back, and the pair runs with no standby. `unless-stopped` brings back only a copy whose process dies inside the
container (a crash, an OOM kill).

**`MODULE_TWO_INSTANCES_SERVING`.** Two copies answer at once: they are not sharing one store under one lock. Stop
one copy at once, then check that both mount the same volume at `/data` and that the file system serves POSIX locks.
Check the store with `PRAGMA integrity_check` before starting the second copy again.

**Which copy is active.** `.helix-single-writer.history` on the store (the last line's `pid` and `host`), the copies'
state files, or the front's status file (`selected`).

**Turn HA off.** All three modules or none: with this layout there is no one-module variant (an `up` of the base
file turns HA off for every module, and any pair left running holds its store's lock). Stop and remove every pair
first, then start the base file:
1. `docker compose -f docker-compose.yml -f docker-compose.module-ha.yml down` (every service). Never `-v`: the
   stores are the named volumes.
2. `docker compose up -d --build`.

Without step 1, `<m>-a` / `<m>-b` keep running as orphans (Compose only warns), one of them holding the store's lock:
the single copy waits 180 s, exits 75 `MODULE_STORE_HELD` and, with no restart policy, stays down. Without `--build`,
`<m>` reuses the `<project>-<m>` tag, which holds the front image, and exits 78 for want of `--listen`. Both fail
closed and lose nothing; `--build` is equally required when turning HA on.

**Restore.** Unchanged: the volume's backup (HA-DR §8). Stop both copies first; restore; start one copy, then the
other.
