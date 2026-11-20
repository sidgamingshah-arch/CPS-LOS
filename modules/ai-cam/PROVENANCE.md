# ai-cam — CPS module

Imported into CPS from `sidgamingshah-arch/AI-Credit-Memo` at commit `8befae0` (branch `main`). The source repository is not modified; this copy is part of the CPS product and evolves here.

## Changes made in CPS

- **CPS figures of record as a structured run input** (ADR-0054, module step 4). `POST /api/runs`
  takes an optional `cps_input` (text + hashes + skip list): frozen on the run, sent whole ahead of the
  documents, listed sections skipped with CPS's reason, an acknowledgement echoed on the run, and each
  drafted section's own `cps.drafted_offline` record. Inert when absent (`tests/test_cps_input.py`).

Embedding as a built-in CPS service (`cps-run.sh`):

- **Ports.** The gateway listens on **8092**, not 8080: CPS's own gateway holds 8080 (its services
  8081-8089) and routes `/aicam/**` here with `StripPrefix=1`. The services stay on 8101-8110.
  Every port moves by environment (`scripts/run_stack.py` `SERVICE_TABLE`), every service is handed
  the gateway and routes actually started, and in CPS embedded mode 8080-8089 and 5173 are refused.
  `Settings.gateway_url` / `app_base_url`, `.env.example`, this module's `docker-compose.yml` and the
  scripts' default base URL follow.
- **CPS embedded mode** (`CPS_EMBEDDED=1`, `src/cam/common/embedded.py`). At the gateway, a request
  from a trusted client (`CAM_CPS_TRUSTED_CLIENTS`, default loopback) carrying `X-Actor` is
  authenticated as that principal: the actor is canonicalised by CPS's own rule, roles come from
  `X-CPS-Roles` through one fixed table (`CAM_CPS_ROLE_MAP` extends it; no header means
  `CAM_CPS_DEFAULT_ROLES`, default `analyst`; a header naming only unmapped roles is refused), and the
  gateway mints the same internal user token a password login mints, so the services and the audit
  trail see an ordinary user. In this mode the signing secret must be at least 32 characters and not
  a published value, even in dev mode. With `CPS_EMBEDDED` unset none of this is consulted.
- **`GET /health`** at the gateway: 200 only when every backend answers its `/healthz`, else 503.
- **`GET /api/auth/me`** describes a CPS principal (no local account) from its token, in embedded mode.
- `.gitignore` (the import carried none), `scripts/cps_smoke.py`, `tests/test_cps_embedded.py`.

Not imported: the source's `frontend/` (the SPA). The tests that read its sources fail to find them.
