# Deployment guide (Linux & Windows)

One codebase, several targets. Pick the row that matches your host; every option
runs the same eleven services (gateway + 10) on **:8080** (which also serves the
built web UI, so the whole app is one origin).

| Target | OS | Best for | Section |
|---|---|---|---|
| One-click dev launcher | Windows / Linux / macOS | demo, evaluation, a single analyst | [1](#1-one-click-dev-launcher) |
| systemd service | Linux | a single always-on Linux host | [2](#2-linux-production-systemd) |
| Scheduled-task service | Windows | a single always-on Windows host/VM | [3](#3-windows-production-service) |
| Containers (Postgres) | Linux / Windows (Docker) | the standard production topology | [4](#4-containers-docker--postgresql) |
| Cloud / bank | Linux (managed) | Azure / behind the bank APIM | [5](#5-cloud--bank-target) |

**Prerequisites (native options):** Python **3.10+** (required) and Node.js **18+**
(only to build the web UI; the API runs without it). Containers need only Docker.

---

## 1. One-click dev launcher

Zero external dependencies (SQLite, local blob dirs, mock LLM). First run creates
the venv, builds the UI, seeds demo data, starts everything, and opens the browser;
later runs start in seconds (marker files skip setup).

**Windows** — double-click **`start-windows.bat`** (or run it in a terminal).

**Linux / macOS**
```bash
./start-linux.sh
```

Both call the same cross-platform `scripts/launch.py`, which starts the stack in
**developer mode**, loads the bank's format and leaves one showcase transaction
with its CAM already drafted. Sign in at **http://localhost:8080** as `analyst1` /
`Demo#2026` (or `admin1` / `Demo#2026`) and open the drafted CAM the launcher
prints. Press Ctrl-C (or close the window) to stop.

Those accounts exist **only** in developer mode — see
[§ Going to production](#going-to-production) for what a deployment does instead.

---

## 2. Linux production (systemd)

A single always-on host, one supervisor process managing the eleven services, with
restart-on-failure. (For more than one host, use [containers](#4-containers-docker--postgresql).)

```bash
# one-time host setup
sudo useradd --system --home /opt/cam --shell /usr/sbin/nologin cam
sudo install -d -o cam -g cam -m 0755 /opt/cam
# copy the tree without any trial data (.data*), and without its .venv and
# node_modules, which the steps below make again. rsync may need installing;
# where it cannot be (an air-gapped host), cp -r is only for a tree that holds
# none of .data*, .venv and frontend/node_modules, such as a fresh clone:
# make install, ./start-linux.sh, make stack, make frontend, npm ci and
# npm install each leave one of them
sudo rsync -a --exclude='/.data*' --exclude='/.venv' --exclude='node_modules' cam-platform/ /opt/cam/cam-platform/
sudo chown -R cam:cam /opt/cam/cam-platform
sudo -u cam python3 -m venv /opt/cam/cam-platform/.venv
sudo -u cam /opt/cam/cam-platform/.venv/bin/pip install -e /opt/cam/cam-platform
# build the web UI so the gateway can serve it (needs Node)
sudo -u cam bash -c 'cd /opt/cam/cam-platform/frontend && npm ci && npm run build'

# config (holds secrets)
sudo mkdir -p /etc/cam
sudo cp /opt/cam/cam-platform/deploy/systemd/cam-platform.env.example /etc/cam/cam-platform.env
sudo chmod 600 /etc/cam/cam-platform.env
sudo "$EDITOR" /etc/cam/cam-platform.env      # set CAM_JWT_SECRET, CAM_DB_URL, provider keys …

# install + start
sudo cp /opt/cam/cam-platform/deploy/systemd/cam-platform.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cam-platform
sudo systemctl status cam-platform
# journalctl -u cam-platform -f shows the supervisor; each service's log is in
# the data directory's logs/ (/var/lib/cam/logs with the template's CAM_DATA_DIR)
```

The unit binds services to `127.0.0.1`; put **nginx/Apache** in front for TLS and
to expose :8080 publicly. `systemctl stop` sends SIGTERM to the supervisor, which
tears down the child services cleanly (`run_stack.py` handles it).

**Where the data lives.** The service keeps its databases (with SQLite), uploads, extracts,
the industry library and its logs in the directory the env file's `CAM_DATA_DIR` names:
`/var/lib/cam` in the template. The unit's `StateDirectory=cam` makes systemd create
`/var/lib/cam`, owned by `cam` with mode 0750 (`StateDirectoryMode=0750`), before the
service starts, so nothing has to be made by hand. The two lines name the same directory
and are changed together. `StateDirectory=` takes a name under `/var/lib`: for another
folder there, set it to that name and `CAM_DATA_DIR` to the folder's path. For a folder
elsewhere, create it first, owned by `cam` with mode 0750
(`sudo install -d -o cam -g cam -m 0750 DIR`), set `CAM_DATA_DIR` to it, and take the two
`StateDirectory` lines out of the unit. A relative `CAM_DATA_DIR` is taken against
`/opt/cam/cam-platform`. When the directory the stack chose holds no data while
`/opt/cam/cam-platform/.data-dev` does, the stack refuses to start, with one line naming
both directories and exit status 78, which the unit does not restart
(`RestartPreventExitStatus=78`); the Upgrade bullet below says what to do.

**Comments in the env file go on lines of their own.** systemd's `EnvironmentFile=` keeps
any text after a value as part of the value: `CAM_X=10   # a note` sets `CAM_X` to
`10   # a note`. So the template keeps every comment on a line of its own, above the
variable it is about, and an edit of `/etc/cam/cam-platform.env` should do the same.
(`.env.example` follows the same rule for docker compose, which reads a comment after an
empty value as the value itself.)

---

## 3. Windows production (service)

For an always-on Windows host/VM, register CAM Studio to start at boot using a
built-in **Scheduled Task** (no third-party tools):

```powershell
# elevated PowerShell, from the repo root — venv + frontend\dist must already exist
.\deploy\windows\install-service.ps1
Start-ScheduledTask -TaskName CAMStudio        # browse http://localhost:8080
# remove later:  .\deploy\windows\uninstall-service.ps1
```

Because the task runs as `SYSTEM`, production config must be set as **machine-level**
environment variables (a SYSTEM task ignores user env), e.g.:
```powershell
setx CAM_JWT_SECRET "a-long-random-secret" /M
setx CAM_DB_URL "postgresql+psycopg://cam:cam@localhost:5432/cam" /M
setx CAM_LLM_PROVIDER "anthropic" /M ; setx ANTHROPIC_API_KEY "..." /M
```
For a true SCM-managed Windows Service, wrap `scripts\run_stack.py` with
[NSSM](https://nssm.cc/) (one-liner in `install-service.ps1`'s header).

---

## 4. Containers (Docker + PostgreSQL)

The standard production topology — PostgreSQL system-of-record + one container per
service (same image, per-container `SERVICE_MODULE`), gateway on :8080. Runs the
same on Linux and on Windows with Docker Desktop.

```bash
docker compose up --build          # then, once, seed masters:
python scripts/seed_cbuae_format.py   # or drive the APIs / import a masters bundle
```

Scale generation horizontally by scaling the orchestration container — queue claims
stay disjoint under `SELECT … FOR UPDATE SKIP LOCKED`. Configure via the same
`CAM_*` variables (see `.env.example` and `docker-compose.yml`).

---

## 5. Cloud / bank target

Selected entirely by environment variables — no code change:

- **Model**: `CAM_LLM_PROVIDER` = `anthropic` | `openai` (any OpenAI-compatible
  endpoint) | `azure` (Azure OpenAI, incl. reasoning). Keys referenced by env-var
  name only, never stored.
- **Retrieval**: `CAM_RETRIEVAL_BACKEND` = `local` | `azure_search` (Azure AI Search).
- **Storage**: `CAM_BLOB_BACKEND` = `local` | `azure` (Azure Blob).
- **Identity**: enterprise **SSO is built in** — set `CAM_AUTH_OIDC_ENABLED=true`
  with the bank IdP's `CAM_OIDC_ISSUER` / `CAM_OIDC_CLIENT_ID` / secret and a
  group→role map (`CAM_OIDC_ROLE_MAP`); set `CAM_AUTH_PASSWORD_ENABLED=false` to
  make SSO the only sign-in. No code change — the auth-adapter runs OIDC
  authorization-code + PKCE and mints the same internal token as password login.
- **Prompt store**: setting `CAM_OPIK_URL` (self-hosted, prefer a private
  in-network endpoint) and/or an API key makes Opik the system-of-record for
  section prompts; until then the normal database is used. Install the extra:
  `pip install -e .[opik]`. Prefer **self-hosted Opik** in-bank — Comet cloud would
  send prompt text off-network (see the security checklist below).
- **Edge**: services behind the real APIM; the built-in gateway policies mirror it.

See `docs/architecture.md` (§14) and `docs/LIVE_RUN.md` for provider and long-document specifics.

---

## Security checklist (bank deployment)

Work through this before go-live. The platform already implements the mechanisms;
this is the operator's side of the shared responsibility.

**Developer mode — check this first**
- [ ] **`CAM_DEV_MODE` is false or absent.** It is what allows the built-in signing
      key and seeds seven walkthrough accounts on a published password, one of them
      an `it_admin`. With it off, every service — the gateway included — refuses to
      start until `CAM_JWT_SECRET` is set, no accounts are seeded, the sign-in page
      offers no account list, and an account still carrying the published password
      is refused at login until an administrator resets it.
- [ ] **Do not start the platform with `scripts/run_stack.py --dev`.** The
      `--dev` flag is what turns the switch on; the shipped systemd unit and Windows
      task run the script without it.
- [ ] Provision the first user: SSO (below), or one `it_admin` from
      `CAM_BOOTSTRAP_USERNAME` + `CAM_BOOTSTRAP_PASSWORD`, then remove both.
- [ ] **`CAM_RETRIEVAL_DEMO_CLEAR_ALL` is unset or false.** Unset, it follows
      `CAM_DEV_MODE`, which is how the local stack treats every country as cleared
      for public-document retrieval. With dev mode off, no country fetches until a
      business admin records its legal sign-off; an explicit `true` here clears all
      fifty without one, and the retrieval service logs a warning at startup if so.

**Ingress & identity**
- [ ] Expose **only the gateway** (:8080) via the bank's reverse proxy / APIM with
      **TLS**; keep services `8101–8110` on loopback (the systemd unit binds them to
      `127.0.0.1`). The gateway is the sole authenticated entry point.
- [ ] Turn on **enterprise SSO**: `CAM_AUTH_OIDC_ENABLED=true` pointed at the
      bank IdP (OIDC), configure `CAM_OIDC_ROLE_MAP`, and set
      `CAM_AUTH_PASSWORD_ENABLED=false` so password sign-in is closed entirely. The client secret is referenced by env-var name only (NFR-06).
- [ ] Set a strong **`CAM_JWT_SECRET`** (≥32 random bytes) from vault; rotate it;
      keep the JWT TTL short (`CAM_JWT_TTL_MINUTES`).

**Secrets (NFR-06)**
- [ ] All secrets come from env/vault. API keys and the SMTP/Opik passwords are
      referenced **by env-var name** and read at call time — never stored on
      Settings, returned in responses, or logged. Verify `/api/masters/opik/status`
      and `/api/masters/llm-config` return only *whether* a key is set.
- [ ] `chmod 600` the env file (`/etc/cam/cam-platform.env`); it holds secrets.
- [ ] No secrets in the repo, the wheelhouse, images, or logs. **Log redaction**
      is on by default (`CAM_LOG_REDACTION_ENABLED=true`) and scrubs
      tokens/PII from every log line — keep it on outside deep debugging.

**Least privilege & isolation**
- [ ] Run as a non-root service account (`cam`); the systemd unit sets
      `NoNewPrivileges`, `ProtectSystem=full`, `ProtectHome`, `PrivateTmp`.
- [ ] Scope the PostgreSQL account to its own database; encrypt DB + blob at rest
      per bank standard; enforce TLS to the database.
- [ ] For defence in depth over the encrypted volume, turn on **app-layer
      encryption at rest** (`CAM_ENCRYPTION_AT_REST_ENABLED=true` with a
      vault-provided `CAM_ENCRYPTION_KEY`): the document service then encrypts
      binaries + text extracts before they reach disk/blob, so plaintext never
      lands in storage. Rotate by prepending a new comma-separated key.
- [ ] Set a **data-retention** policy: `CAM_RETENTION_ENABLED=true` +
      `CAM_RETENTION_DAYS=<per policy>` makes the document, orchestration and
      output services purge case-scoped data past the window (the audit trail is
      kept). Run first with `CAM_RETENTION_DRY_RUN=true` and review the reported
      counts in the logs / audit trail, then set it `false` to enable deletion.

**Network egress (default-deny, allow only what's configured)**
- [ ] **Model plane** — genai → the approved LLM endpoint only (prefer in-bank /
      Azure). The gateway already blocks end-user tokens from `/api/genai` (NFR-10).
- [ ] **Retrieval** — embeddings / Azure AI Search endpoints, if the embedding ranking of
      long documents is on (ADR-0049).
- [ ] **Prompt store (Opik)** — prefer **self-hosted, in-network** Opik over TLS.
      Opik engages only when `CAM_OPIK_URL` (the path) is set; a stray `OPIK_API_KEY`
      alone will **not** route prompts off-network. Opik holds section-prompt
      *content*, so it is inside the trust boundary: access-control and audit it like
      any config store. The master-config DB keeps a tamper-evident snapshot + audit
      as the fallback. (Comet **cloud** — no URL + explicit `CAM_OPIK_ENABLED=true` —
      sends prompt text off-network; avoid unless explicitly approved.)
- [ ] **Connectors** — third-party news/search send the borrower name + industry
      off-network; keep **off** unless the vendor and egress are vetted. They are
      called out-of-gateway with only their own key (never the internal token).
- [ ] **Public-document retrieval** — the `retrieval` service ONLY, and no other:
      `api.gleif.org`, `serpapi.com`, `www.sec.gov` + `data.sec.gov`,
      `api.company-information.service.gov.uk` + `document-api.company-information.service.gov.uk`
      (+ the storage host its document content redirects to), `api.edinet-fsa.go.jp`,
      `opendart.fss.or.kr`; and, for the company-site route and industry reports,
      general outbound HTTP(S) through the bank's egress proxy, because companies'
      and publishers' own sites are arbitrary hosts (an industry search can return
      any publisher, ADR-0040). **Keep private and internal ranges closed to it** at the
      network: that egress policy is the real control. The fetcher refuses internal
      URLs, IP literals and non-default ports, and on the real network it resolves
      each name just before sending and refuses one that resolves to a non-public
      address. That narrows DNS rebinding and does not close it, because the
      connection resolves the name again. Nothing in `docker-compose.yml` or
      `deploy/` supplies the policy; the deployment must. Like the connectors, a
      market lookup tells SerpApi which entity the bank is looking at. Whatever is
      left closed becomes an analyst fallback that names why (ADR-0039). Have the proxy refuse
      a closed host at CONNECT: that reads as a network failure. A proxy that instead
      answers with its own 403 page cannot be told apart from the site's own block, so
      the entity stops as `barrier_blocked` and the site lands in the review queue.
      The barrier is then remembered: no later lookup contacts that site until a
      reviewer decides its item. Sent to a feed, GLEIF or SerpApi, such a 403 sets a
      day's cool-down on that host, and no route lifts it early (ADR-0039).
- [ ] **Email** — SMTP relay over STARTTLS/SSL.

**Content safety**
- [ ] Point the **VAF AV scan** at the bank's ICAP AV gateway (`CAM_AV_ICAP_ENABLED`,
      `CAM_AV_ICAP_HOST` …; fail-closed by default). The built-in EICAR check always
      runs. Quarantined content is never stored or used.
- [ ] Prompt-injection defence (documents/their chosen passages/connector items wrapped
      as inert data) is on by default; keep the global standing rules published.

**Supply chain**
- [ ] Install from the pinned [`requirements.lock.txt`](../deploy/requirements.lock.txt)
      / offline wheelhouse with `--no-index`; nothing is fetched at run time.
      Optionally enforce `--require-hashes` (see OFFLINE_INSTALL.md).

**Audit & monitoring**
- [ ] Ship gateway access logs + the hash-chained audit trail to the bank SIEM;
      the `X-Correlation-ID` spans upload → generation → edit → export. Periodically
      call the audit `verify-chain` endpoint.

## Configuration & operations

- **Two config layers:** environment (`CAM_*`, secrets, deployment shape) and
  runtime **master settings** (operating levers — concurrency, connectors, email, and
  whether documents are fetched from the internet at all — editable in the admin UI, no
  restart). Full list of the environment: `.env.example`; the master settings are in
  [contracts.md §2](contracts.md).
- **Ports:** gateway `8080` (the only one to expose); services `8101–8110` stay on
  loopback behind the gateway.
- **Web UI:** the gateway serves `frontend/dist` when present. Build with
  `npm run build` (or `make frontend`); override the location with `CAM_FRONTEND_DIST`.
- **Health:** `GET /healthz` on any service (`:8080/healthz` for the gateway).
- **Upgrade:** pull, `pip install -e .`, rebuild the UI, restart the unit/task/containers.
  **An upgrade to this release stops public-document retrieval until a business admin
  switches it back on** (ADR-0042): the new setting *Documents from the internet* ships
  off, and a deployment that has never stored it reads it as off. From the first restart
  every lookup is refused with `409 internet_documents_off` and the case cards say so;
  the industry library keeps every report but files, opens, approves and rejects none;
  nothing is deleted, and case copies already filed are untouched. To carry on as before,
  sign in as a business admin and tick *Masters → Settings → Documents from the internet →
  Fetch and store documents from the internet*, then *Save settings*; the change is on
  the *Configuration changes* page as `settings.internet_documents_changed`, and reaches
  the retrieval service within about ten seconds.

  **A systemd install made before this release** kept its data in
  `/opt/cam/cam-platform/.data-dev`, whatever its env file said. This release keeps it in
  the `CAM_DATA_DIR` the env file sets (`/var/lib/cam` in the template), and refuses to
  start until the data is moved there. In place of the restart, after the pull, the
  `pip install` and the UI build, run these one at a time:

  ```bash
  DATA=/var/lib/cam   # the CAM_DATA_DIR your env file sets, as an absolute path, which the refusal names (a relative one is under /opt/cam/cam-platform)
  sudo systemctl stop cam-platform
  sudo cp /opt/cam/cam-platform/deploy/systemd/cam-platform.service /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo install -d -o cam -g cam -m 0750 "$DATA"
  sudo find -H "$DATA" -mindepth 1 -maxdepth 1 -not -name lost+found   # must print nothing
  sudo find /opt/cam/cam-platform/.data-dev/ -mindepth 1 -maxdepth 1 -exec mv -n -t "$DATA" {} +
  sudo chown -R cam:cam "${DATA:?}"/
  sudo systemctl start cam-platform
  ```

  The first `find` must print nothing: the data directory holds nothing yet, apart from
  the `lost+found` of a volume mounted there, unless the service has started on it, and
  the move would then mix the older data with what the service has written since. If it
  prints anything, stop there and move nothing: `sudo systemctl start cam-platform` then
  starts the service again on the data directory as it is, and `.data-dev` keeps the older
  data. The second `find` moves every entry in `.data-dev`, hidden files included; the
  slash after `.data-dev` makes it follow a link, should `.data-dev` be one, just as `-H`
  makes the first `find` follow a data directory that is a link, and the slash after
  `"${DATA:?}"` does the same for the `chown`. The `chown` gives them all to `cam`. With
  `-R` alone it changes a link inside the data directory, never what it points to, and
  `${DATA:?}` stops the line if `DATA` is unset or empty. `mv -n` never overwrites
  anything: an entry of the same name, a file or a folder, is left in `.data-dev`, should
  the check be skipped or such an entry be there somehow. If so, the `rmdir` at the end
  fails, and `sudo ls -A` on that folder shows what was left. Then sign in and check that
  the cases and their documents are there, and only then remove the empty folder:
  `sudo rmdir /opt/cam/cam-platform/.data-dev`. If `.data-dev` is a link, first remove the
  folder it points to, `sudo rmdir "$(readlink -f /opt/cam/cam-platform/.data-dev)"`,
  which fails if anything is left in it, and only then remove the link,
  `sudo rm /opt/cam/cam-platform/.data-dev`.
  With PostgreSQL the move is still needed: the databases are in PostgreSQL, but uploaded
  documents and their text (unless Azure Blob Storage holds them), the industry library
  and the repository drop directory are in the data directory whatever the database.
- **Verify a host:** `make test` (10451 backend tests: 10449 pass and 2 skip, in about 15
  minutes) and `python scripts/e2e_demo.py`
  (full acceptance walkthrough) both run against SQLite + mock LLM with no external deps.

## Upgrading to this release

What this release (ADR-0043 to ADR-0047) changes for a deployment that upgrades to it. The
data move for a systemd install, and the internet-documents switch, are in the Upgrade
bullet above.

**A service may now refuse to start** (ADR-0046). Each service checks its configuration
against `common/limits.py` straight after the insecure-configuration check, in dev mode too,
and stops with one error listing every offender as `CAM_X=value (allowed lo to hi)`. Fix the
value it names, then start again. It refuses:
- a number outside its range, including the 31 ranges new in this release (each listed in
  `.env.example`);
- `CAM_RAG_CHUNK_OVERLAP` at or above `CAM_RAG_CHUNK_SIZE`;
- `CAM_GENAI_DEADLINE_SECONDS` outside 10 to 160, or whose 15 s of slack would pass the
  gateway's 180 s cut-off;
- `CAM_GENAI_TIMEOUT_SECONDS` above the deadline: with the default 150 s deadline, a timeout of
  151 to 160 is refused;
- an environment-only number (`CAM_JOB_LEASE_SECONDS`, `CAM_JOB_HEARTBEAT_SECONDS`,
  `CAM_MAX_SECTION_ATTEMPTS`, `CAM_BLOCKED_RUN_GRACE_SECONDS`,
  `CAM_TAGGING_CACHE_TTL_SECONDS` and the gateway's two rate limits) that is not a number or is
  outside its range;
- `CAM_JOB_HEARTBEAT_SECONDS` above a third of `CAM_JOB_LEASE_SECONDS`, only when the heartbeat
  is set; left unset it is a third of the lease, at most 60 s and at least 1 s;
- `CAM_RETRIEVAL_TERMS_MODEL_FLOOR` outside 0.5 to 1, and `CAM_RETRIEVAL_EDINET_SCAN_DAYS`
  outside 1 to 550.

On its first start on PostgreSQL the audit service widens `audit_events.entity_id` to 128
characters. It waits at most 10 s for the table's lock; if a long reader holds it, the service
stops with a line naming the table and the step to take: let the reader finish, then start
again.

**New settings, all optional:** `CAM_GENAI_DEADLINE_SECONDS` (150), the whole time one model
call may take with every retry; `CAM_GENAI_MAX_ATTEMPTS` (4; 1 switches retries off); and
`CAM_JOB_HEARTBEAT_SECONDS` (unset: a third of the lease, at most 60 s).

**Model calls** (ADR-0043):
- a call is retried on 408, 429, 500, 502, 503, 504, 529, a timeout or a connection error, up
  to 4 attempts inside one deadline, so a provider's bad minute can cost up to four times the
  calls it hits;
- a failed call's text is codes only, for example "model endpoint returned 529
  (overloaded_error) after 4 attempts": the provider's own words no longer reach the run page,
  the job row, the audit export or a log line;
- an Anthropic answer that cannot be read is a 502 after one attempt;
- a model name the endpoint reports is kept only when it is a plain identifier; otherwise the
  name that was asked for is shown;
- an embedding's batches share one deadline, so a large document's embedding stops when the
  deadline is spent, and nothing is sent once a caller's deadline has passed.

**Sections and runs** (ADR-0044, ADR-0045):
- a running section renews its lease, so a long section is no longer claimed twice; a job
  whose worker has gone is re-queued once its heartbeat is older than the lease;
- retrying a failed section clears its trace and tokens; the failed attempt's calls stay in its
  `run.section_failed` event (`token_usage`);
- the run read carries `jobs`, every job of the run;
- new runs record audit contract 2, and the run page checks their audit record; a run created
  before this release shows its check as not assessable;
- new run events and detail keys are listed in `contracts.md` §8, and the Audit screen's list
  of actions gains them, `run.limit_clamped` and `settings.limit_clamped` among them.

**Stored values and admin screens** (ADR-0046, ADR-0047):
- a run's settings are held to their ranges when it is created, and the worker holds a run
  created before this release to its revision limit, caps `max_concurrent_runs` at 64, and
  records each clamp; a stored string such as "2" is read as the settings save reads it;
- a prompt's own `max_items` is capped by `CAM_CONNECTOR_MAX_ITEMS`;
- the LLM form's timeout can be at most 160 s, where it was 600, and never above the call
  deadline (a 422 says so); `GET /api/masters/llm-config` returns `call_deadline_seconds`;
- a tagging threshold outside 0 to 1 gets the standard 422 message, and a non-finite one the
  old range message;
- a bundle import checks each settings key as the settings save does, refuses a null, and
  reports what it refused (`settings_refused`) and what it never restores
  (`settings_not_restored`);
- a retirement is refused while a version scheduled to come into force still needs the item,
  when it is proposed and when it is approved, so a retirement proposed before the upgrade can
  be refused at approval; the approve and retire dialogs show what the change affects.

**Env files and compose:**
- `.env.example` and `deploy/systemd/cam-platform.env.example` give each variable's range, and
  every comment sits on a line of its own. Before this release nine variables of
  `.env.example`, among them `CAM_ENCRYPTION_KEY`, `CAM_GENAI_EMBED_BASE_URL` and
  `AZURE_OPENAI_API_KEY`, reached every container as comment text when left empty: a compose
  deployment built from the old file should check what those variables hold;
- `docker-compose.yml` passes `CAM_BOOTSTRAP_USERNAME` and `CAM_BOOTSTRAP_PASSWORD` to the auth
  service, and the call deadline, the attempts, the lease and the heartbeat to the services
  that read them; `CAM_RAG_TOP_K`, which no run read, is gone (the RAG top-k is the
  `rag_top_k` setting), and `CAM_DEMO_PASSWORD` is now `CAM_DEV_PASSWORD`, the name read.

**The install** (ADR-0046):
- the stack keeps its data in `CAM_DATA_DIR`, where before it kept it in
  `/opt/cam/cam-platform/.data-dev` whatever the env file said; the new unit adds
  `StateDirectory=cam`, `StateDirectoryMode=0750`, `Environment=PYTHONUNBUFFERED=1` and
  `RestartPreventExitStatus=78`, and the Upgrade bullet's commands copy it and move the data;
- section 2's steps now make `/opt/cam`, copy the tree with rsync leaving `.data*`, `.venv` and
  `node_modules` behind, and give the tree to `cam`;
- `scripts/launch.py` passes `--data-dir`, so the launcher's data stays in `.data-dev`; a
  developer who exports `CAM_DATA_DIR` and runs `make stack` gets that directory, and the
  refusal while it is empty and `.data-dev` holds data.

## Upgrading to long documents (ADR-0049)

What long documents change for a deployment that upgrades to them.

- **New settings, all optional.** Under Masters > Settings > Long documents: *Document text
  per model call* (200,000 characters, 20,000 to 2,000,000), *Facts per model call* (120, 20 to
  1,000), *Facts per section from each part* (12, 5 to 80) and *Reuse a reading from an earlier
  run* (on). In the environment: `CAM_GROUNDING_BUDGET_CHARS` (200000, only the chat's fallback),
  `CAM_READING_MAX_OUTPUT_TOKENS` (8192, 64 to 8192) and `CAM_XLSX_MAX_ROWS_PER_SHEET` (50000,
  1000 to 1000000). `CAM_MAX_EXTRACT_CHARS` now defaults to 5000000, where it was 2000000. A
  service refuses to start on a value outside its range, as for the others (ADR-0046).
- **A run on a long document takes longer and sends more.** A document longer than the
  budget is read in parts before its sections draft. In ADR-0049's synthetic case that is 48
  reading calls and 24 to 40 minutes at the default `worker_concurrency` of 2, and about 3.4
  million input tokens a memo where it was about 0.8 million. On a provider that caches prompts
  that is about 1.95 million input-token equivalents, and a later run that reuses every reading
  about 0.96 million (ADR-0049, *Cost note*). Raise `worker_concurrency` within the provider's
  rate limits. On a provider slower than about 45 tokens a second, set
  `CAM_READING_MAX_OUTPUT_TOKENS=4096`.
- **Compose passes every setting.** `docker-compose.yml` now gives each service the settings it
  reads, every `CAM_KNOWLEDGE_*` setting among them (before, `CAM_KNOWLEDGE_BLOCK_ENABLED=false`
  and `CAM_KNOWLEDGE_EDITS_AUTO=false` did nothing in a compose deployment), each with the
  `.env.example` default. A test holds every setting to compose except five, each named with
  its reason.
- **Stored settings keep working.** A stored `rag_mode` of `off` or `keyword` reads as the
  built-in ranking, and `embedding` adds the embedding model where one is set up. `rag_top_k` is
  still accepted and checked, and no run reads it.
- **Stored documents are not extracted again.** A spreadsheet stored with the old 200-row cut
  stays cut, and the cut is shown, until it is uploaded again. In a PDF stored before this
  release, the pages after its last page with text cannot be known.


---

## Upgrading to no caps on a model call (ADR-0051)

- **A reply runs to the model's own maximum.** `CAM_GENAI_MAX_TOKENS`,
  `CAM_READING_MAX_OUTPUT_TOKENS` and `CAM_KNOWLEDGE_MAX_OUTPUT_TOKENS` are gone. A deployment that
  still sets one starts, and the value is ignored; take them out of the env file when convenient.
  A *Max tokens* saved on the LLM endpoint screen is no longer applied, and the field is gone. A
  reply that stops at a length limit fails as `reply_cut_off` instead of going into the memo.
- **A call may run 30 minutes.** `CAM_GENAI_DEADLINE_SECONDS` now defaults to 1800 and may be
  set from 10 to 1800. An env file copied from the old `.env.example` sets 150: change it to 1800,
  or remove the line. `CAM_GENAI_TIMEOUT_SECONDS` (120) is now the longest a streamed Claude reply
  may go silent before it is tried again. The gateway waits 1,830 s on `/api/genai` and 180 s on
  every other path; a reverse proxy in front of the gateway is not on that path and needs no
  change.
- **A call's documents fill the model's window.** On a model that reports its window, a run's
  document text per call is that window less 48,000 tokens and the knowledge-base block: about
  2.8 million characters on a 1M-token model. The *Document text per model call* setting applies
  only to a model that reports none, and may now be set up to 10,000,000. Each run records which
  figure it used (`grounding_budget_source`).
- **Cost.** A section that uses a long annual report now carries all of it. With the provider's
  prompt cache that is about one full read of the report a memo plus a tenth of it for each other
  section; ADR-0051 gives a worked figure.

## Upgrading to PDFs sent as the file itself (ADR-0053)

- **On by default.** A PDF that a memo call sends whole now goes to the model as the PDF file,
  where the call's budget has room for its pages' pictures, on Claude's own API, an
  OpenAI-compatible endpoint or Azure OpenAI. The platform still extracts every file, and the
  figure checks read that text. `CAM_DOCUMENT_OBJECTS_ENABLED=false` in genai's environment sends
  text only, as before; restart genai after changing it.
- **The endpoint must take files.** genai sends Claude a `document` block and an
  OpenAI-compatible endpoint a `file` part. A gateway between genai and the model must pass them
  on unchanged. One that refuses them (400, 415 or 422) is sent the text, and genai sends no file
  again until its provider is rebuilt: save the model settings, or restart genai. One that drops
  them without a word leaves the model with neither the file nor the text, so test a gateway once:
  run a memo with a short PDF; its section's sources should say "PDF file", and the trace's
  `tokens_in` for that section should be well above the same run with files off.
- **Request limits.** Set `CAM_DOCUMENT_OBJECTS_MAX_REQUEST_MB` to the endpoint's request limit:
  20 (the default) for Amazon Bedrock, 30 for Google Cloud, 128 for Claude's own API.
  `CAM_DOCUMENT_OBJECTS_MAX_FILES` (20) and `CAM_DOCUMENT_OBJECTS_MAX_PAGES` (100, at most 600; a
  model window under 1M tokens holds it to 100) bound one request. `CAM_DOCUMENT_OBJECTS_PAGE_TOKENS`
  (4784) is what a page's picture is counted as; 1568 suits older Claude models.
- **genai reads the file through the gateway**, as `GET /api/documents/{id}/file?case_id=`, with
  its own service token. Nothing to open: it is the gateway genai already calls.
- **Which PDFs go.** Where genai reports the model's window (ADR-0051), most PDFs of up to a
  hundred pages go as the file. Where it does not, the budget is the *Document text per model
  call* setting (200,000 characters) and a page's picture counts as 14,352 of them, so only a
  short PDF goes; raise the setting to send longer ones.
- **Cost.** A page sent as the file costs up to 4,784 tokens more than its text, on each call that
  sends it; the prompt cache serves it again across a memo's sections.
- **Scanned PDFs.** With files on, a scanned PDF counts as present when a run is created, and is
  read as the file. Figures the model takes from a page with no text are flagged as not traced, and
  the sources and the memo's Sources appendix name the pages: "no text of pp. 3–5 to check figures
  against".

## Going to production

Developer mode (`CAM_DEV_MODE`) is what makes the local walkthrough work, and it
must be off in a deployment. Three things change when it is:

1. **A service refuses to start on the built-in signing key.** `CAM_JWT_SECRET`
   defaults to a value published in `src/cam/common/config.py`, which signs every
   user and service token — so with dev mode off, a service that finds it still in
   place exits with an error naming the variable to set. Set `CAM_JWT_SECRET` to a
   secret of your own, the same value for every service.
2. **No accounts are seeded.** The seven walkthrough accounts on a shared password
   are created only in developer mode. Provision the first user either through SSO
   (`CAM_AUTH_OIDC_ENABLED=1` and the `CAM_OIDC_*` settings — the first sign-in
   JIT-provisions the user), or with `CAM_BOOTSTRAP_USERNAME` and
   `CAM_BOOTSTRAP_PASSWORD`, which create ONE `it_admin` account with credentials
   you choose. Configure one or the other: with neither, the user table stays empty
   and nobody can sign in, which the auth service says in its startup log.
3. **The sign-in page stops listing accounts.** It reads `dev_mode` from
   `/api/auth/config` rather than deciding for itself.

Also worth setting before a deployment carries real files:

- `CAM_LLM_PROVIDER` and its credentials. The default is the **offline composer**,
  which produces a complete memo with no model configured — useful, and it means a
  deployment that forgets egress produces memos rather than failing. Every offline
  verdict labels itself and each export names the model that wrote it, so this is
  visible rather than silent, but it is not what you want in production.
- `CAM_SMTP_FROM`, or leave notifications off. The default sender is on a reserved
  `.example` domain so unconfigured mail is visibly unconfigured.
- Public-document retrieval, if it is to fetch anything. **First, the switch:** a
  business admin ticks *Masters → Settings → Documents from the internet* (the setting
  `internet_documents_enabled`, ADR-0042). It ships off, on a new installation and on an
  upgrade alike; while it is off, or master-config cannot be read, nothing is fetched
  from the internet, nothing fetched is stored or filed, and every lookup is refused with
  `409 internet_documents_off` (`503` when the setting cannot be read) before anything is
  written. It is the bank's switch, audited, and independent of the memo's web search and
  news connectors. Then `CAM_RETRIEVAL_CONTACT`, the
  operator's own mailbox or URL, sent in every request's User-Agent. **Without it the
  service sends no request at all** — not to GLEIF, a feed or a site — and every
  lookup falls back to an analyst; no default is shipped, and the service logs a
  warning at startup while it is unset. Then the keys by env-var NAME —
  `SERPAPI_API_KEY` (via `CAM_CONNECTOR_SERPAPI_KEY_ENV`), `COMPANIES_HOUSE_API_KEY`,
  `EDINET_API_KEY`, `DART_API_KEY` (via `CAM_RETRIEVAL_*_KEY_ENV`). Then clear each
  country, under its sign-off reference, on the admin Public documents page. No
  country is cleared by default, and a deployment fetches nothing until one is.
  Receipts are kept for ever unless `CAM_RETRIEVAL_RECEIPT_RETENTION_DAYS` is set,
  which spec §10 leaves to the bank (recommended: the credit file's period).
- Retention (`CAM_RETENTION_*`), off by default.
