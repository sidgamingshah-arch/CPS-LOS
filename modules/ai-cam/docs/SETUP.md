# Setup Guide

Getting the platform running on a machine that has never seen it.

Everything below was verified on 2026-09-09 against a clean `git clone` with no
access to the original developer's working tree — see
[VALIDATION.md](VALIDATION.md) for what was run and what it produced.

---

## 1. Prerequisites

| | Version | Needed for | If missing |
|---|---|---|---|
| **Python** | 3.11 or newer (`requires-python = ">=3.11"`) | everything | required — nothing runs without it |
| **Node.js** | 18 or newer (verified on 22.x) | the web UI only | the API still starts; the launcher says so and serves no UI |
| **npm** | ships with Node | the web UI only | as above |
| Docker | any recent | the PostgreSQL compose stack only | skip it; SQLite is the default |

No database server, message broker, cache or cloud account is required. The
default configuration runs entirely on SQLite with an offline model stand-in, so
a laptop with Python and Node can run the whole platform with no credentials at
all.

Check what you have:

```bash
python3 --version     # need >= 3.11
node --version        # want >= 18
```

---

## 2. The one-command path (recommended first run)

```bash
git clone <repository-url>
cd <repo>/cam-platform
./start-linux.sh          # macOS and Linux
start-windows.bat         # Windows
```

That script finds a suitable Python, then hands over to `scripts/launch.py`,
which on a first run:

1. creates `.venv` and installs the platform into it (~1 min),
2. installs and builds the web UI if Node is present (~1 min),
3. installs the shipped masters and drafts one illustrative transaction,
4. starts all eleven services and opens <http://localhost:8080>.

Later runs skip the steps already done and start in seconds. `Ctrl-C` stops
everything. Nothing outside the repository directory is touched.

**Sign in** with any seeded walkthrough account — password `Demo#2026`:

| Username | Role | Sees |
|---|---|---|
| `analyst1` | analyst | own transactions, drafting, the workspace |
| `admin1` | business_admin | the masters workbench, dashboard, full trail |
| `admin2` | business_admin | a *second* admin, so maker-checker can be demonstrated |
| `reviewer1` | reviewer | review and sign-off |
| `auditor1` | auditor | the audit trail and its exports, read-only |
| `itadmin` | it_admin | user administration, and deliberately no case access |

These exist **only** while `CAM_DEV_MODE=true`. With dev mode off nothing is
seeded and every service refuses to start on the built-in signing key — see
§5.

---

## 3. The explicit path (what to use in CI, or when the launcher hides too much)

```bash
cd cam-platform

make install        # python3 -m venv .venv && pip install -e ".[dev]"
make test           # 10451 tests (10449 pass, 2 skip), ~15 min

cd frontend && npm ci && npm run build && cd ..    # the SPA
make stack          # all eleven services, gateway on :8080
```

`npm ci` rather than `npm install`: it installs exactly what
`package-lock.json` pins and fails if the lock and `package.json` disagree,
which is what you want on a machine you are trying to reproduce.

### Optional extras

Installed with `pip install -e ".[<extra>]"`; none is needed to run locally.

| Extra | Brings | Needed when |
|---|---|---|
| `dev` | pytest, anthropic | running the tests — included in `make install` |
| `anthropic` | the Anthropic SDK | `CAM_LLM_PROVIDER=anthropic` |
| `postgres` | psycopg | `CAM_DB_URL` points at PostgreSQL |
| `azure` | azure-storage-blob, azure-identity | Azure Blob storage backend |
| `opik` | opik | Opik as the section-prompt system of record |
| `tokenizer` | tiktoken | exact BPE token counts instead of the local estimate |
| `docs` | python-pptx | regenerating the architecture deck |

---

## 4. Configuration

**Nothing needs configuring to run locally.** The defaults are a working
offline platform. Create a `.env` only when you want to change that:

```bash
cp .env.example .env        # then edit
```

`.env` is git-ignored; `.env.example` is the tracked template. It documents 147
of the platform's 148 settings with their defaults and the reasoning behind them.
The one left out is `service_name`, which each service sets for itself in code.
The tuning values of the public-document retrieval service (timeouts, host
spacing, the terms re-read window, the industry library's thresholds and the like)
are also described in [contracts.md §9](contracts.md). The variables you are most
likely to touch first:

| Variable | Default | Why you would change it |
|---|---|---|
| `CAM_LLM_PROVIDER` | `mock` | `anthropic`, `openai` or `azure` for a real model |
| `CAM_DATA_DIR` | *(unset → `.data-dev` under `make stack` and `run_stack.py`; `.data` for a service started on its own)* | the data directory: the SQLite files (when `CAM_DB_URL` is empty), uploads and their extracted text (unless Azure Blob Storage holds them), exports and each service's log. Under the stack a relative path is taken against `cam-platform/`; the systemd template sets `/var/lib/cam` |
| `CAM_DB_URL` | *(empty → SQLite)* | a SQLAlchemy URL for PostgreSQL |
| `CAM_DEV_MODE` | `false` | `true` to seed the walkthrough accounts |
| `CAM_JWT_SECRET` | `change-me` | **must** be replaced outside development |
| `CAM_RETRIEVAL_CONTACT` | *(empty)* | **required for public-document retrieval to fetch anything**, with the admin switch below on: the operator's own mailbox or URL, sent in every request's User-Agent. Empty, the service sends nothing and every lookup falls back to an analyst |

**Public-document retrieval also needs an admin switch, which is not an environment
variable.** *Masters → Settings → Documents from the internet* (the master setting
`internet_documents_enabled`, ADR-0042) ships **off**, on a new installation, on an
upgrade and on the local stack alike, because developer mode does not turn it on. While
it is off, nothing is fetched from the internet and nothing fetched is stored or filed:
the Public documents and Industry reports cards say so and offer no lookup, the API
refuses one with `409 internet_documents_off`, and the industry library keeps its reports
but files and opens none. To turn it on, sign in as a business admin (`admin1` locally),
tick *Fetch and store documents from the internet* and *Save settings*. It is independent
of the web search and news connectors on the same tab.

### How secrets are handled

A key **value** is never stored in platform configuration. Settings hold only
the **name** of the environment variable holding the secret — for example
`CAM_OCR_API_KEY_ENV=AZURE_DOCUMENT_INTELLIGENCE_KEY` — and the value is read
from the environment at call time, never persisted to the settings table, never
logged, and never sent to the front end (NFR-06). Log redaction is on by
default and scrubs tokens, JWTs and PII from every line before it is written.

The public-document retrieval service follows the same pattern for every key it
uses: `CAM_CONNECTOR_SERPAPI_KEY_ENV` (default `SERPAPI_API_KEY`),
`CAM_RETRIEVAL_COMPANIES_HOUSE_KEY_ENV` (`COMPANIES_HOUSE_API_KEY`),
`CAM_RETRIEVAL_EDINET_KEY_ENV` (`EDINET_API_KEY`) and
`CAM_RETRIEVAL_DART_KEY_ENV` (`DART_API_KEY`). GLEIF and SEC EDGAR need no key.
What every request needs is the operator named in its User-Agent,
`CAM_RETRIEVAL_CONTACT`: with it empty the service sends no request at all, to
GLEIF, a feed or a site, and no default is shipped, because a contact copied from
an example would name somebody else. None of these is needed to run locally:
once the switch above is on, a lookup without them, and without network, makes every
kind an analyst fallback that names what was missing.

---

## 5. Before this leaves a laptop

Development mode is convenient and unsafe: it accepts the built-in signing key
and seeds seven accounts on a published password. Two changes make the platform
refuse it:

```bash
CAM_DEV_MODE=false
CAM_JWT_SECRET=<a real secret, from a vault>
```

Every service checks these at startup and **refuses to start** while the
built-in key is still in place, so this cannot be forgotten silently. Then
provision the first real user, either through SSO
(`CAM_AUTH_OIDC_ENABLED=true`) or with a one-time bootstrap admin
(`CAM_BOOTSTRAP_USERNAME` / `CAM_BOOTSTRAP_PASSWORD`, honoured only while the
user table is empty).

**Upgrading a deployment that already fetches public documents** switches that off
until a business admin turns it back on (ADR-0042): the new setting has no stored row,
and with none it reads as off. Every lookup is then refused and the industry library
files nothing; nothing is deleted. Tick *Masters → Settings → Documents from the
internet* after the first restart if the deployment is to go on fetching.

[DEPLOYMENT.md](DEPLOYMENT.md) covers containers, PostgreSQL, the offline
wheelhouse for air-gapped installs, and systemd units.

---

## 6. Containers, instead of the above

```bash
cd cam-platform
docker compose up --build      # PostgreSQL + every service
docker compose config -q       # validate the file without starting anything
```

The compose file sets `CAM_DB_URL` for you, so this is also the quickest way to
see the platform on PostgreSQL rather than SQLite.
