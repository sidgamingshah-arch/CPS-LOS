# ADR-0046 — One table of limits, refused where written and at startup, and clamped and recorded where used

**Status:** accepted · **Date:** 2026-11-07
**Extends:** ADR-0014 (the dev-mode switch still separates a demonstration from a deployment,
but a value outside its limit stops a service at startup in dev mode too: a range is not
demonstration scaffolding)
**Builds on:** D-7 in `.rearchitecture/DECISIONS.md` (refuse on write, clamp only where used,
and record the clamp), ADR-0043 (the call deadline and its rules), ADR-0044 (the lease and
the heartbeat)

## Context

Every number an operator or a business admin can set had its range, if it had one, in the
place that read it: a `Field` on one route, a check in one worker, nothing at all for many
environment variables. A value outside its range could crash a service, be cut silently,
or be used as it was. A value stored before a bound existed could be out of range with
nothing to say so. And a deployment's data directory, which the platform's own data depends
on, was set in its env file and then ignored by the supervisor (VE3-M1, below).

## Decision

### 1 — One table, `common/limits.py`

- **`SETTINGS`**: every int and float field of `Settings`, by name (40 rows); the variable is
  `CAM_` and the name in capitals.
- **`ENV_ONLY`**: seven numbers read straight from the environment, with the default each
  reads while unset: the gateway's two rate limits, `CAM_JOB_LEASE_SECONDS` (60 to 7200,
  600), `CAM_JOB_HEARTBEAT_SECONDS` (1 to 1200), `CAM_MAX_SECTION_ATTEMPTS` (1 to 10, 3),
  `CAM_BLOCKED_RUN_GRACE_SECONDS` (0 to 3600, 120) and `CAM_TAGGING_CACHE_TTL_SECONDS`
  (0 to 3600, 60).
- **`MASTER`**: the five admin settings (`tagging_confidence_threshold` 0 to 1,
  `agent_revision_limit` 0 to 3, `worker_concurrency` and `max_concurrent_runs` 1 to 64,
  `rag_top_k` 1 to 50). **`LLM`**: the LLM form's four (temperature 0 to 2, max_tokens 64 to
  8192, `genai_timeout_seconds` 1 to 160, `embed_dim` 16 to 8192). **`OVERRIDES`**: a
  prompt's own temperature (0 to 1) and max_tokens. **`RUN_SETTINGS`**: the defaults a run
  snapshot falls back to (`agent_revision_limit` 1, `rag_top_k` 6).
- A row's `new` flag marks the 31 bounds this table introduced. Every other bound was
  enforced somewhere before it and carries over unchanged (assumption A-3). Where a bound is
  new, every shipped default satisfies it.
- The numbers inside master payloads are bounded by their own schemas in
  `master_config/schemas.py`, which every write path runs; they are not repeated here.

### 2 — Refused where written

- The settings PUT, the LLM config PUT and a prompt's overrides refuse a value outside its
  row with `422 validation_error`, "<field> must be within [lo, hi]". Nothing is clamped
  where it is written.
- The LLM form's timeout cannot exceed the deployment's call deadline: "the timeout cannot
  exceed the call deadline of N s". Its ceiling falls from 600 to 160.
- **A bundle import checks each settings key as the PUT does**: it coerces as the PUT
  coerces, refuses a null, restores the keys that pass, and reports the rest
  (`settings_restored`, `settings_refused` with a code and the allowed range, and
  `settings_not_restored` for LLM and unknown keys).

### 3 — Refused at startup

- Each service runs `refuse_out_of_range_configuration` (`common/app_factory.py`) after the
  security check, in dev mode too, and stops with `ConfigurationOutOfRange` naming every
  offender: a number outside its row, a chunk overlap at or above the chunk size, a call
  deadline whose 15 s of slack passes the gateway's 180 s cut-off, an attempt timeout above
  the deadline, an env-only number that is not a number or is outside its row, and a
  heartbeat above a third of the lease when the operator set the heartbeat.

### 4 — Clamped where used, and recorded

- **A run's snapshot.** `create_run` holds each stored run setting to its row
  (`limits.clamp_run_settings`). A clamped run carries `resolution.settings_clamped`
  (`[{key, stored, applied, reason}]`) and writes one `run.limit_clamped`; R9 of ADR-0045
  expects exactly that.
- **Live levers.** `worker_concurrency` (held to its row, then to the worker pool),
  `max_concurrent_runs` (capped at 64) and tagging's confidence threshold are clamped where
  they are read. Each distinct record
  writes one `settings.limit_clamped` per process.
- **A legacy run.** A run created before snapshots were clamped has its revision limit
  clamped where the worker reads it, recorded as `run.limit_clamped` with `legacy: true`.
- **A prompt's own `max_items`** is capped by `CAM_CONNECTOR_MAX_ITEMS`.

### 5 — The env files say the same

- `.env.example` and `deploy/systemd/cam-platform.env.example` give each variable with a row
  its range, and `tests/test_env_ranges.py` holds them to the table.
- **Every comment sits on a line of its own.** systemd's `EnvironmentFile=` keeps any text
  after a value as part of the value, and docker compose reads a comment after an empty value
  as the value itself. So neither template puts anything after a value.

### 6 — Where a deployment keeps its data

- `scripts/run_stack.py` takes the data directory from `--data-dir`, else `CAM_DATA_DIR`, else
  `ROOT/.data-dev`, makes a relative path absolute against `ROOT`, and hands that one
  directory to every service and to its logs. `scripts/launch.py` passes `--data-dir`.
- **An install's data stays where it is until it is moved.** When the directory came from
  `CAM_DATA_DIR`, holds no data, and `ROOT/.data-dev` does, the stack refuses to start, with
  one line on stderr naming both directories and exit status 78 (`EX_CONFIG`). The line says
  what to do for an install made before this release (move the data, as DEPLOYMENT.md's
  upgrade note shows) and for a new one (remove the trial data the copy brought). A folder
  the service cannot read counts as data in `.data-dev`, and not in the chosen directory.
- **The systemd unit** has `StateDirectory=cam` (systemd creates `/var/lib/cam`, owned by the
  service user, before the start), `StateDirectoryMode=0750`,
  `Environment=PYTHONUNBUFFERED=1` and `RestartPreventExitStatus=78`, so a refusal is not
  restarted every five seconds. A data directory the stack cannot make gets one line saying
  which `StateDirectory=` value it needs, or that it must be created first.

### Corrected after review

- **FX-W3-1: a non-finite number is a 422, never a 500.** NaN, Infinity and 1e400 answer
  422 with the range message. Whole-number and LLM config fields keep pydantic's "Input should
  be a finite number" (accepted deviation, fix gate point 10). This refines R-W3L-3; the
  ruling wins.
- **FX-W3-2: the snapshot reads a stored value the way the PUT would.** A numeric string is
  its number, and a whole-number field takes a float only when it is integral; "2" runs as 2
  with nothing recorded, and "2.5" falls back to the default, recorded as
  `not_a_whole_number`. A stored 0 for `rag_top_k` still means 6. This changes R-W3L-6's
  snapshot clamp; the ruling wins.
- **FX-W3-3: a live lever's fallback is recorded like any clamp**, with the stored type when
  the value is not a number. 7.9 for a whole-number lever falls back and is recorded; it is
  never cut to 7. This widens R-W3L-6's live levers; the ruling wins.
- **FX-W3-4: a lease alone never refuses on a heartbeat nobody set.** The heartbeat's default
  is a third of the lease, at most 60 s and at least 1 s (`limits.heartbeat_default`), and the
  rule applies only to a heartbeat the operator set. This changes R-W3L-1's relation rule
  and R-W3L-2's startup check; the ruling wins.
- **FX-W3-5: the env files give the range they promise**, held by a test. With FX3-1, FX3-8
  and FX4-9 it extends R-W3L-9.
- **FX-E2E-3: the Audit screen shows what a bundle import restored and refused**, and a
  `run.limit_clamped` shows one line per clamped setting.
- **FX-E2E-9: the timeout field says one thing.** `GET /api/masters/llm-config` returns
  `call_deadline_seconds`, read-only; the form's maximum, its check and its hint use
  `min(160, call_deadline_seconds)`, or 150 when the key is absent.
- **FX3-1: the systemd template never puts text after a value** (section 5).
- **FX3-3: a live clamp reads like a run's clamp** on the Audit screen.
- **FX3-5 and FX4-3: the legacy clamp note reads plainly and agrees with its count**:
  "recorded when the worker read it, because this run was created before runs checked their
  settings at the start", with "read them" for more than one setting.
- **FX3-8: no comment follows an empty value in `.env.example`.** Nine variables, among them
  `CAM_ENCRYPTION_KEY` and `CAM_GENAI_EMBED_BASE_URL`, had reached every container as comment
  text since before this round.
- **FX4-2 and FX5-5: a live clamp records why.** `below_min` or `above_max` for a value
  outside its row, `above_pool` for one the worker pool lowered; every new record carries a
  reason. Records written before this release have none, and the SPA compares values for
  them. This changes R-W3L-6's record, `{key, stored, applied}`, which gains `reason`; the
  ruling wins.
- **FX4-6: only a recorded value is struck through**; the "not recorded" note never is.
- **FX4-8: no model name in a line this round moved.** The note above
  `CAM_GENAI_EMBED_MODEL=` names no model.
- **FX4-9: the env checks catch what systemd and compose would misread**: a comment after an
  empty value, and text after a true/false value, in both templates.
- **The data directory and the install (FX4-1, FX5-1 to FX5-4, FX6-1 to FX6-5, FX7-1 to
  FX7-7, FX8-1 to FX8-5).** Section 6, and DEPLOYMENT.md's section 2 and upgrade note:
  - FX4-1: the stack uses `CAM_DATA_DIR`; the unit gains `StateDirectory=cam` and
    `PYTHONUNBUFFERED=1`.
  - FX5-1: an install made before this release keeps its data; the refusal and exit 78.
  - FX5-2: the documented install completes (`install -d` for `/opt/cam`, and the tree owned
    by `cam`).
  - FX5-3: the data-directory prose is complete and true; FX5-4: the launcher passes
    `--data-dir`.
  - FX6-1: an unreadable folder is data only in `.data-dev`. FX6-2: a new install is never
    given another folder's data (the copy leaves `.data*`, `.venv` and `node_modules`
    behind), and the refusal covers both kinds of install. FX6-3: the cannot-be-made line
    names the directory's own `StateDirectory=`. FX6-4: the upgrade note sets the data
    directory once and checks it is empty. FX6-5: the offline kit's clone step runs.
  - FX7-1: the check sees through a linked data directory (`find -H`) and the move never
    overwrites (`mv -n`). FX7-2: the note's directory is absolute. FX7-3: a linked
    `.data-dev` is removed as a link. FX7-4: `cp -r` only for a tree where nothing was built.
    FX7-5: the cannot-be-made line says to set `StateDirectory=` to the name it gives. FX7-6
    and FX7-7: the guard's reading is pinned, and one unreadable entry hides no other.
  - FX8-1: the chown acts on each link inside the data directory as a link
    (`sudo chown -R cam:cam "${DATA:?}"/`). FX8-2: the closing steps show what was left.
    FX8-3: the `cp -r` condition names the folders. FX8-4: the DATA comment names the env
    file. FX8-5: a check that prints says how to start the service again.
- **Accepted deviations (fix gate point 10).** `READ_BY_CODE` has 11 codes; true, false and
  2.0 read as the save reads them; an out-of-range live record keeps W3's shape; compose
  passes the heartbeat blank, so an unset heartbeat follows the lease.
- **Kept as they are (fix gate point 12).** The model defaults already in `.env.example` (lines
  52 and 85) and `docker-compose.yml` (line 34) are the product's own configuration, older
  than this work. Nothing in this round added one.

## Consequences

- A value outside its range is either refused before it is stored or started on, or clamped
  where it is used with a record saying so. No value is cut silently.
- An upgrade can refuse to start where it started before: DEPLOYMENT.md's "Upgrading to this
  release" lists each change.
- The table is the one place a new bound goes; the env templates and the Settings screen are
  tested against it.

## Residuals

- `worker.py` still reads a legacy run's `rag_top_k` as `int(x or 6)`, so a legacy run's
  stored top-k is not held to its row there.
- Install and upgrade follow-ups recorded in HANDOFF.md §12: the install's trust model
  (MEDIUM), hard links, the note's remaining edges, the Upgrade bullet's "pull" for a copied
  install, a copy run again never removing files a release dropped, the copy carrying a
  developer's `.env`, and the old unit repeating the cannot-be-made line every 5 s.
