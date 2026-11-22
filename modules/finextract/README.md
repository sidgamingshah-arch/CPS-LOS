# FinEx backend

FastAPI application + the document-extraction pipeline.

## Running inside CPS

CPS runs this module as a built-in service on `127.0.0.1:8091`; its gateway routes `/finextract/**`
here with the first segment stripped, so the API is `/finextract/api/v1/...` through the gateway and
`/api/v1/...` here, with `GET /health` → `{"status":"ok","module":"finextract",...}`.

```bash
modules/finextract/cps-run.sh start    # venv at .venv (core deps only) on first use; waits for health
modules/finextract/cps-run.sh status   # exit 0 running, 3 stopped
modules/finextract/cps-run.sh health   # exit 0 only when /health answers
modules/finextract/cps-run.sh stop
```

Log `/tmp/cps-finextract.log`, pid `/tmp/cps-finextract.pid`; the SQLite database and object store
live in `${HELIX_DATA_DIR:-<repo>/data}/finextract/` (`FINEX_DATABASE_URL`, `FINEX_OBJECT_STORE_ROOT`).

- **Identity.** The script starts the process with `CPS_EMBEDDED=1`: a request carrying `X-Actor` is
  that principal, with no session login (CPS's own trust model). Its role comes from `X-CPS-Roles`
  (comma list; the first that maps through `[cps.role_map]` decides), else `[cps] default_role`
  (`analyst`). A valid FinExtract session still outranks the header, and without `CPS_EMBEDDED` the
  header is ignored. The actor owns its uploads and is recorded on every run and audit entry.
- **Reachability.** That trust holds only because nothing but CPS can reach the port: the script
  binds `127.0.0.1`, and under CPS's `docker-compose.yml` the container binds `0.0.0.0` but sits
  alone on a private `internal` network (`finextract-net`) shared only with CPS's gateway (which
  removes a client's `X-CPS-Roles` and refuses this module's own login route) and
  origination-service. Never publish the port or attach the container to a shared network.
- **Offline defaults.** `config.toml` ships the `stub` LLM (no model call; the deterministic route)
  with TLS verification on, and the `stub` OCR engine (text-layer PDFs only). A real provider is
  switched on only in the gitignored `config.local.toml` (see `config.local.example.toml`).
- **Template.** Four templates ship with a line-item set in force, so `[extraction]
  default_template_key = "output_csv_indas_v1"` names the one an unpinned run uses; a pin still wins.

## Install & run

```bash
pip install -e ".[dev,pdf,cjk]"
pytest -q
uvicorn app.main:app --reload
```

The CPS copy ships the offline `stub` LLM. To use a real provider, set `provider`, `base_url` and
`model` in `config.local.toml` (`[llm]`) and put the key in the variable `api_key_env` names
(`LLM_GATEWAY_TOKEN`, or a line in the gitignored `.env`). The source repository's `Start-FinEx.bat`
and web app are not part of the CPS copy.

## Scanned pages: offline OCR with Docling

A page with a text layer (a native PDF) is always read from that layer, exactly as printed; OCR is
only for pages without one. Docling reads those pages **entirely on this server**: its models sit in
`[ocr] docling_models_dir` (default `models/docling`), the adapter hands Docling that folder and
switches the Hugging Face client offline, so nothing is downloaded and nothing leaves the machine.

Admins switch it on and off on the **Settings** screen ("Read scanned pages (OCR)", on by default).
The OCR card there shows whether Docling is installed and its models are present.

Three ways to get it onto a server, all ending with no network access needed at run time:

| Route | Where you run it | Then |
|---|---|---|
| **Docker image** (recommended) | `docker build -t finex-backend .` on a machine with network access | run the image anywhere; models are baked in |
| **Offline bundle** | `./scripts/build_offline_bundle.sh` on a networked machine with the target's OS and Python | copy `dist/finex-docling-offline.tar.gz`; on the server: `tar xzf …`, `pip install --no-index --find-links offline/wheelhouse -e ".[pdf,docling]"`, `cp -r offline/models/docling models/docling` |
| **Direct** | `pip install -e ".[docling]"` then `python scripts/fetch_docling_models.py` | — |

Models and bundles are never committed (they are hundreds of MB): `backend/models/`, `offline/` and
`dist/` are git-ignored. Keep built images or bundles in your container registry or artifact store.

## A hosted document engine: Kensho Extract

Kensho Extract can read a filing in place of the PDF's own text or OCR. It is sent the whole PDF
once and returns every page's text and table cells with their positions; those become positioned
words, and the same row-and-column reader as a native page reads them. **Off by default** — it
sends the filing outside this server.

1. In `config.toml` `[document_engine]`, set `kensho_submit_url` and `kensho_result_url` from
   Kensho's API documentation for your account (`{request_id}` in the result address is
   replaced by the id the submit call returns).
2. Put the token in the environment: `KENSHO_ACCESS_TOKEN`, or set `kensho_token_url` and
   `KENSHO_REFRESH_TOKEN` to exchange a refresh token for short-lived access tokens.
3. On the Settings screen, set **Document extraction engine** to `kensho` and choose **Pages the
   document engine reads**: `scanned` (in place of OCR) or `all` (in place of the text layer).
   The OCR card shows whether the addresses and a token are configured.

A page Kensho does not return, or a run where the call fails, is read as before, and the run log
says why (`extract:document_engine_failed(...)`). The engine plugs in through
`app/ports/document_engine.py`; another hosted engine is one adapter registered under
`document_engine`.

## Layout

```
app/
  config.py            Settings (env-driven; SQLite + local store + stub engines by default)
  main.py              FastAPI app; wires routers, registers adapters, init_db()
  core/
    models/            Pydantic domain model that flows through the pipeline
    pipeline.py        Ordered stage orchestrator
    stage.py           Stage protocol + PipelineContext
  ports/               Adapter Protocols (OCR, table, LLM, embeddings, object store, FX) + Registry
  adapters/            Concrete impls: local object store + stubs (real engines added here)
  schemas/             Template + LineItemSet schemas (one config engine), loader/validator, language parity
  services/            mapping (ensemble), working_view (LineItemSet -> the matcher's view),
                       numbers (locale parse+sign), reconcile (§20), documents
  stages/              ingest, integrity, language, classify, reconstruct, extract,
                       map_ontology, normalize, link_notes, reconcile, confidence
  db/                  SQLAlchemy base + ORM models
  api/                 Routers: documents, extractions, templates, line_items, languages, review
tests/                 Unit/golden tests + synthetic fixture generators
```

## Design principles

- **Everything external is a swappable adapter** behind a `Protocol`; the core never
  imports a vendor. Selection is config-driven via the registry. Default engines are
  stubs so the app installs and tests without heavy ML wheels.
- **One document model flows through stages**, each *enriching* it — independently
  testable and re-runnable, with provenance recorded per enrichment.
- **Provenance is first-class**: every value carries a normalized `(page, bbox)` so
  the frontend can hyperlink to the exact source region.
- **Deterministic first, LLM last**: heuristics/rules do the cheap auditable work;
  the LLM is a bounded, schema-constrained tie-breaker.

## Configuration (env vars, prefix `FINEX_`)

| Var | Default | Purpose |
|---|---|---|
| `FINEX_DATABASE_URL` | `sqlite:///./finex.db` | Postgres URL in prod |
| `FINEX_OBJECT_STORE_BACKEND` | `local` | `local` / `s3` / `minio` |
| `FINEX_OCR__ENGINE` | `stub` (CPS copy) | OCR for scanned pages: `docling` / `azure` / `paddleocr` / `stub` |

**The LLM is not an env var.** It is defined in one place, `config.toml`'s `[llm]` table; only
its API key comes from the environment (or `.env`), under the name `[llm].api_key_env` gives.
`FINEX_LLM__*` is ignored and named in a startup warning, and the Settings screen does not edit it.

See `docs/architecture/` for the full design.
