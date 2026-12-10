# Run Guide

How to start the platform, what each entry point is for, and where things land.

---

## The entry points

| Command | What it does | Use it when |
|---|---|---|
| `./start-linux.sh` / `start-windows.bat` | first-run setup, then the whole platform + browser | showing somebody the product |
| `make stack` | the eleven services, nothing else | you already have a venv and a built UI |
| `make frontend-dev` | Vite dev server on `:5173`, proxying `/api` → `:8080` | working on the SPA with hot reload |
| `make e2e` | the acceptance walkthrough on its own isolated stack | proving the platform works |
| `docker compose up --build` | PostgreSQL + every service in containers | testing the PostgreSQL path |

`make stack` and `make e2e` both bind fixed ports. **Only one stack at a time** —
see Troubleshooting in [HANDOFF.md](../../HANDOFF.md) for how to clear a stale one.

---

## What runs where

Eleven processes. The gateway is the only one a browser or a developer should ever
call: it is the single origin, it terminates authentication, and it serves the
built SPA so the whole application is one URL.

| Port | Service | Owns |
|---|---|---|
| **8080** | **gateway** | authentication, routing, rate limiting, the SPA |
| 8101 | auth | users, roles, tokens, OIDC |
| 8102 | master-config | prompts, templates, code lists, KPIs, policy, settings — all under maker-checker |
| 8103 | document | uploads, malware scan, text extraction, blob storage |
| 8104 | tagging | document-type classification |
| 8105 | orchestration | run lifecycle, the section pipeline, analytics |
| 8106 | genai | the only egress to a model provider |
| 8107 | output | the memo, versions, chat, suggestions, exports |
| 8108 | audit | the hash-chained trail |
| 8109 | rules | policy and target-market assessment |
| 8110 | retrieval | an entity's published documents from official feeds or its own site, only where permitted; the link register, the review queue, permission receipts, the countries table |

The services talk to each other **through the gateway**, not directly, so a
service token is as constrained as a user token.

---

## Where state goes

Everything under the data directory: `CAM_DATA_DIR` when it is set, else `.data-dev` for
`make stack` and `run_stack.py` (a relative path is taken against `cam-platform/`). A service
started on its own reads `CAM_DATA_DIR`, default `.data`. Each of these folders is
git-ignored whole:

```
.data-dev/
├── auth.db  master-config.db  document.db      one SQLite file per service
├── orchestration.db  output.db  audit.db  retrieval.db
├── blobs/          uploaded documents
├── extracts/       extracted text
├── exports/        generated .docx and .pdf
└── logs/           one log file per service
```

**This directory is regenerated, never migrated.** Deleting it is the supported
way to get back to a clean platform: the next start recreates the schemas and
re-installs the shipped masters. Different `CAM_DATA_DIR` values give fully
isolated platforms, which is how `make e2e` (`.data-e2e`) avoids touching your
development data.

---

## A first pass through the product

With the stack up on <http://localhost:8080>, signed in as `analyst1`:

1. **New transaction** — borrower, segment, industry, products, exposure country.
2. **Upload documents** — financials, an offer letter, a CAD report. Each is
   scanned, text-extracted and auto-classified; you confirm or correct the tag.
3. **Generate** — sections draft in parallel against the bank's published
   prompts. The run records which prompt version wrote each section.
4. **Workspace** — read the memo, edit inline, or ask the assistant for a
   revision and review it in the document at full width.
5. **Finalise** — the sign-off sweep re-checks every hand-edited section and
   refuses a stated total its own figures contradict. Then export `.docx`/`.pdf`.

As `admin1`: the masters workbench (prompts, templates, code lists, settings),
the findings dashboard, and the audit trail searchable by borrower name.

**Public documents.** On a case, the Public documents card fetches a named entity's
published reports into the case. **It starts switched off**, here as in a deployment:
until a business admin ticks *Masters → Settings → Documents from the internet* (as
`admin1`, then *Save settings*), the card and the Industry reports card say fetching
is switched off and offer no lookup, and nothing is fetched, stored or filed
(ADR-0042); a case page already open sees the switch turned on, on both cards, from
either banner's *Check again*, which says so when the switch still reads off (a change
can take about ten seconds to show). The local stack runs in developer mode, where a
demo overlay treats every country as cleared — say so to anyone watching: it is not a
legal sign-off, and a deployment fetches nowhere until a country has one. Until
`CAM_RETRIEVAL_CONTACT` names you as the operator, the service sends no request at
all, and the card says so as a setup step rather than as a site's refusal; the stack
prints the same warning when it starts. With the switch on and no outbound network,
the lookup still runs and every kind lands as an analyst fallback naming why. As
`reviewer1`, Governance → Public documents shows the review queue and the link
register. As `admin1`, the same page shows the countries table, where a clearance
needs its sign-off reference. See
[ADR-0039](adr/0039-a-public-document-is-fetched-only-where-its-source-permits-it.md).

### Seeding, if you want data to look at

```bash
make seed         # fill any gaps in the shipped configuration
make showcase     # one transaction with its CAM already drafted
make seed-check   # validate the shipped config offline, without a stack
```

`make seed` is idempotent — the service installs the baseline itself at startup,
so this only fills gaps and never overwrites what an admin has edited.

---

## Running against a real model

Offline by default: `CAM_LLM_PROVIDER=mock` uses a deterministic composer, which
is why the tests and the walkthrough need no credentials. To use a real model,
set the provider and its key in `.env`:

```bash
CAM_LLM_PROVIDER=anthropic       # or openai | azure
ANTHROPIC_API_KEY=sk-...         # read by the SDK, never persisted or logged
```

Then `pip install -e ".[anthropic]"` and restart. `genai` is the only service
with model egress, and the GenAI plane is closed to user tokens — the gateway
refuses a user-token call to `/api/genai/*`, which the walkthrough asserts.
`retrieval` is the only service that fetches from the public web, and it does so
only through its one polite fetcher.

Offline drafts are **marked as such** throughout the product, so a memo drafted
by the stand-in can never be mistaken for one a real model wrote.

---

## Logs

```bash
tail -f .data/logs/orchestration.log     # or any service name
```

Every line is redacted before it is written (`CAM_LOG_REDACTION_ENABLED=true`):
bearer tokens, JWTs, emails and long digit runs are scrubbed. Only logs are
touched — never API responses, exports or memo content.
