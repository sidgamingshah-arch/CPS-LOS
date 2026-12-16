# CAM Platform — Service & API Contracts (v1)

Single source of truth for every service boundary. Backend and front-end are built
against THIS document; deviations must be reconciled here first.

All routes are exposed **through the gateway** (APIM stand-in) at `http://localhost:8080`
with prefix `/api`. Services never call each other point-to-point; they call the gateway
(NFR-04). The front-end talks only to the gateway.

## Ports (local dev)

| Component | Port | Uvicorn app |
|---|---|---|
| gateway (APIM stand-in) | 8080 | `cam.gateway.main:app` |
| auth-adapter | 8101 | `cam.services.auth.main:app` |
| master-config | 8102 | `cam.services.master_config.main:app` |
| document | 8103 | `cam.services.document.main:app` |
| tagging | 8104 | `cam.services.tagging.main:app` |
| orchestration | 8105 | `cam.services.orchestration.main:app` |
| genai-gateway | 8106 | `cam.services.genai.main:app` |
| output | 8107 | `cam.services.output.main:app` |
| audit | 8108 | `cam.services.audit.main:app` |
| rules | 8109 | `cam.services.rules.main:app` |
| retrieval | 8110 | `cam.services.retrieval.main:app` |
| frontend (Vite dev) | 5173 | proxies `/api` → 8080 |

Gateway routing table (path prefix → service):
`/api/auth` → auth · `/api/masters` → master-config · `/api/cases`, `/api/documents`,
`/api/knowledge` → document · `/api/tagging` → tagging · `/api/runs` → orchestration ·
`/api/genai` → genai · `/api/cams` → output · `/api/audit` → audit · `/api/rules` → rules ·
`/api/retrieval` → retrieval (`CAM_ROUTE_RETRIEVAL`).
Both `/api/genai` and `/api/rules` are the internal model/rule plane — reachable
by service identities only (NFR-10); the gateway blocks end-user tokens there.
The gateway also refuses an end-user token on one path under a user-facing prefix,
`POST /api/cases/{id}/documents/retrieved` (§3): what it files is stamped
`retrieved`, a claim that a permission receipt stands behind the file, and a person
posting there would be forging that provenance.

## Conventions

- IDs: UUID4 strings. Timestamps: ISO-8601 UTC (`2026-07-16T10:00:00Z`).
- Errors: HTTP status + envelope `{"error": {"code": "<slug>", "message": "<human>", "details": <any|null>}}`.
  Codes used: `unauthorized`, `forbidden`, `not_found`, `validation_error`, `conflict`,
  `maker_checker_violation`, `quarantined`, `not_published`, `rate_limited`.
- Auth: `Authorization: Bearer <JWT>` on every call. HS256, secret `CAM_JWT_SECRET`.
  User claims: `sub`, `username`, `display_name`, `roles: [..]`, `typ: "user"`, `exp`, `iat`.
  Service-to-service: same secret, `typ: "service"`, `svc: "<service-name>"`, `roles: ["service"]`.
  The only unauthenticated routes are the sign-in surface: `/api/auth/token`,
  `/api/auth/config`, `/api/auth/oidc/login`, `/api/auth/oidc/callback`.
  Enterprise SSO mints the same HS256 token as password login (NFR-05).
- Correlation: gateway injects `X-Correlation-ID` (uuid) if absent; all services propagate
  it on outbound calls and include it in audit events.
- Content is **markdown** everywhere a section body appears.

## Roles → capabilities (BRD §4)

| capability | business_admin | it_admin | analyst | reviewer | auditor | service |
|---|---|---|---|---|---|---|
| `masters:read` | ✔ | – | ✔ (published only) | ✔ | ✔ | ✔ |
| `masters:draft` / `masters:submit` | ✔ | – | – | – | – | – |
| `masters:approve` (checker ≠ maker) | ✔ | – | – | – | – | – |
| `masters:settings`, `org_defaults:set` | ✔ | – | – | – | – | – |
| `case:create`, `docs:manage` | – | – | ✔ | – | – | – |
| `case:read` | – | – | own | all | all (read) | ✔ |
| `case:hold` (legal hold: exempts a case and its memos from retention) | – | – | – | ✔ | ✔ | – |
| `generate:run`, `cam:edit`, `cam:converse`, `cam:finalise`, `cam:download` | – | – | ✔ | ✔ | – | – |
| `audit:read` | all except `user.*` | only `user.*` | own cases | case-level | all | ✔ |
| `audit:export` (CSV / JSON of the trail) | – | – | – | – | ✔ | – |
| `analytics:read` (the dashboard: aggregates + findings) | ✔ | – | own runs | all | all | ✔ |
| `users:admin`, `env:config` | – | ✔ | – | – | – | – |
| `prefs:own` | ✔ | ✔ | ✔ | ✔ | ✔ | – |
| `internal:write` (audit ingest, cam create, genai call) | – | – | – | – | – | ✔ |
| `retrieval:run` (start a public-document or industry lookup, resolve a fallback, read the industry library) | – | – | own cases | all | – | – |
| `retrieval:read` (the link register, the review queue, the industry library; lookups and receipts read-only) | – | – | – | ✔ | ✔ | – |
| `retrieval:review` (decide a flagged site; retire, approve or reject an industry-library report and open its library copy — a default until the bank names the queue's owner) | – | – | – | ✔ | – | – |
| `retrieval:countries` (record a country decision; read the per-country counts) | ✔ | – | – | – | – | – |
| `knowledge:read` (read the sector knowledge-base guides, their versions and diffs) | ✔ | – | ✔ | ✔ | ✔ | – |
| `knowledge:manage` (upload to the knowledge base, review and accept or discard, edit and roll back a guide) | ✔ | – | – | – | – | – |

`genai` accepts only `typ=service` tokens (NFR-10: no direct model calls from front-end).
`retrieval:read` is withheld from business_admin on purpose: every register and queue row
names a company the bank is examining, and business_admin reads no case identity
(ADR-0016). It holds `retrieval:countries`, whose counts are a country and a number. The
industry library names publishers and reports, not companies the bank is examining, so
`retrieval:run` reads it too; business_admin, which holds neither, is refused it.

---

## 1. auth-adapter (`/api/auth`)

Password login is the dev stand-in for bank IdP SSO; enterprise SSO (OpenID
Connect) is built in and enabled per-deployment (`CAM_AUTH_OIDC_ENABLED`). Both
paths mint the **same** internal token, so the gateway and every downstream
service are identical whether the user came in via password or SSO (NFR-05).

- `GET /api/auth/config` (**public**) → `{oidc_enabled: bool, password_enabled: bool, oidc_login_url: str|null}` — the SPA reads this to decide which sign-in affordances to show.
- `POST /api/auth/token` `{username, password}` → `200 {access_token, token_type:"bearer", expires_in, user: User}`. Returns `403` when `CAM_AUTH_PASSWORD_ENABLED=false` (SSO-only deployments).
- `GET /api/auth/oidc/login` (**public**) → `302` to the IdP authorization endpoint (authorization-code + PKCE). `404` when SSO is disabled.
- `GET /api/auth/oidc/callback?code&state` (**public**) → on success, `302` to `{post_login_redirect}/auth/callback#access_token=…&expires_in=…` (token in the URL fragment, kept out of server logs/Referer); the SPA adopts it. IdP groups map to CAM roles via `CAM_OIDC_ROLE_MAP` (fallback `CAM_OIDC_DEFAULT_ROLES`); the user is JIT-provisioned on first sign-in. Any failure `302`s to `{app}/login?sso_error=…`.
- `GET /api/auth/me` → `User`
- `GET /api/auth/users` (it_admin) → `[User]`; `POST /api/auth/users` (it_admin) `{username, display_name, email, roles, password}` → `User`; `PATCH /api/auth/users/{id}` `{roles?, active?}` → `User`
  · **both validate `roles` against `rbac.ASSIGNABLE_ROLES`** (the matrix minus `service`) and answer `422 unknown roles: [...]` otherwise. `service` is the internal service-to-service identity, minted only by `create_service_token`; a person holding it would carry `case:read`, `internal:write` and `genai:call` without having been granted them. The PATCH used not to validate at all, so an it_admin could edit any user into it. The OIDC group mapper validates against the same set, so an IdP claim naming `service` is dropped like any unrecognised group.
- `GET /api/auth/users/by-username/{username}/contact` (**service identities only**) → `{username, display_name, email, active}` — used by orchestration to resolve where to email a run's creator; never exposed to end users.
- `GET /api/auth/preferences` → `PreferenceProfile` (own; falls back to org default)
- `PUT /api/auth/preferences` `PreferenceProfileInput` → `PreferenceProfile`
- `GET|PUT /api/auth/preferences/org-default` (PUT: `org_defaults:set`) → `PreferenceProfile`

```
User               = {id, username, display_name, email, roles: [str], active: bool}
PreferenceProfileInput = {tonality: "crisp"|"narrative", structure_bias: "bullets"|"paragraphs",
                          table_usage: "auto"|"prefer"|"avoid", length: "concise"|"standard"|"detailed"}
PreferenceProfile  = PreferenceProfileInput + {scope: "user"|"org_default", updated_at}
```

**Developer-mode accounts** (`CAM_DEV_MODE=1` only, password `Demo#2026` for all):
`admin1`, `admin2` (business_admin), `itadmin` (it_admin), `analyst1`, `analyst2`
(analyst), `reviewer1` (reviewer), `auditor1` (auditor). With dev mode off none of
them is created, `GET /api/auth/config` reports `dev_mode: false` so the SPA offers
no account list, and the first user comes from SSO or from
`CAM_BOOTSTRAP_USERNAME` + `CAM_BOOTSTRAP_PASSWORD` (one `it_admin`). A service
also refuses to start outside dev mode while `CAM_JWT_SECRET` is still the built-in
development key.

---

## 2. master-config (`/api/masters`)

Generic versioned-master engine, maker-checker controlled (FR-A03/A19). Master types
(`{mtype}` path segment): `prompts`, `templates`, `doctypes`, `industries`, `kpi-sets`,
`codelists`, `policies`, `validities`.

Version lifecycle: `draft → in_review → published | rejected`; publishing retires the
previously published version (`retired`). Only `published` versions resolve at runtime.
Approve enforces checker ≠ maker (`maker_checker_violation` otherwise).

- `GET /api/masters/{mtype}` → `[ItemSummary]` `{key, item_id, latest_version: int|null,
  latest_status: str|null, published_version: int|null, updated_at}`
- `POST /api/masters/{mtype}` `{key, payload, change_note}` → `Item` (creates item + draft v1)
- `GET /api/masters/{mtype}/{key}` → `{key, item_id, versions: [VersionMeta], published_version}`
- `GET /api/masters/{mtype}/{key}/versions/{no}` → `Version` (meta + payload)
- `POST /api/masters/{mtype}/{key}/versions` `{payload, change_note, effective_from?}` → new draft `Version`
- `POST .../versions/{no}/submit` → `Version(in_review)`
- `POST .../versions/{no}/approve` → `Version(published)` · `POST .../versions/{no}/reject {reason}` → `rejected`
- `POST .../versions/{no}/rollback` → new **draft** cloned from version `{no}` (then submit/approve as usual).
  The copied payload is first held to today's rules, as the same payload sent as a new version
  is: a version saved before a rule was added that the rule refuses gets `422
  validation_error`, and no draft is made. The SPA's toast, on the masters page and the prompts
  page, gives up to three of the reasons in `details`: "Version N cannot be rolled back to: it
  does not pass today's checks (...). Make the change in a new version instead."
- `POST /api/masters/{mtype}/{key}/retire` `{reason}` (masters:submit) → the published version, now
  carrying `retire_requested_by` / `retire_requested_at` / `retire_reason`; `POST …/retire/approve`
  (masters:approve, approver ≠ proposer) sets its status to `retired`; `POST …/retire/cancel`
  (masters:approve) drops the proposal and leaves the master in service. Retiring the ITEM is not the
  same as superseding it: publishing a new version leaves something resolvable, this leaves nothing,
  so it walks maker-checker like any other governed change. There is deliberately **no DELETE** —
  every version stays readable so a memo generated last year can still be explained.
  409 `conflict` while any PUBLISHED master still points at this one, naming each dependent (a prompt
  grounding a section on a doctype, a template holding a prompt as a section, a variant falling back
  to its base, a code list that template or policy keys are validated against). Only published
  dependents count, so an obsolete set is retired from the top down: the templates, then the prompts,
  then the document types they named. The check runs AGAIN at approval, because a template published
  between proposal and approval would otherwise be broken by an approval that was safe when made.
  A dependent in a published version SCHEDULED to come into force blocks too, with its own message
  ("template 't' (v2, in force from 2027-01-01) requires it"), at proposal and again at approval, so
  a retirement proposed before that rule shipped is refused at approval (ADR-0047). The 409 names at
  most five; it is the impact report's `blocking` list, which names them all.
- `GET /api/masters/{mtype}/{key}/impact[?version=N]` (`masters:read`; for a draft or in-review
  version also `masters:draft` or a service token, else `403` "only published versions are visible
  to this role") → what retiring the item (no `version`) or publishing version N would affect
  (ADR-0047). A read: it writes nothing, emits no audit event and names no case.
  ```
  {mtype, key, change: "retire"|"publish", version: int|null, replaces: int|null,
   effective_from: str|null, blocking: [Ref], affected: [Ref],
   changes: [{field, added?: [str], removed?: [str]} | {field, before, after}],
   not_assessed: [{what, why}]}
  Ref = {mtype, key, version: int|null, via, effect: "blocks_runs"|"degrades"|"informational",
         message}
  ```
  `blocking` is exactly what the retire guard refuses on. `affected` is reported and never blocks:
  `{{doc:x}}` placeholders, policy `evidence_doc_types`, validity rules, `kpi.sections` (with the
  current `kpi_injection_enabled`), a variant's `product_code`, code-list children, a doctype's
  `active` flag; a retired policy ("every new run for a case exposed to country {KEY} stops checking
  its {n} item(s)", or "every new run, for any case, …" for the generic policy) and a retired
  variant (new runs for the transactions it matches are drafted from the base prompt instead) as
  `degrades`; a document type the platform reads by its code ("the platform's own code names this
  type, so …") as `degrades`; and the outbound references of a version that retiring brings back
  into force, or that comes into force on its day, as `blocks_runs` entries that name what to
  publish or what else to retire. A first version (`replaces` null) lists `changes: []`.
  `not_assessed` names what lives elsewhere: the house heading mapping, the industry library, runs
  already created ("each keeps the master versions it was created with"), and, where they apply,
  cases and the platform's own code. `via` is a code for a tooltip; `message` is the sentence.
- `GET /api/masters/{mtype}/{key}/diff?from=1&to=3` → `{diff: "<unified diff of canonical payload JSON>"}`
- `GET /api/masters/resolve/template/{key}` → `ResolvedTemplate` (below) — 404/`not_published` if any part unpublished
- `POST /api/masters/kpi-sets/bulk` (multipart `file`=CSV) → `{created:[], updated:[], errors:[{row, message}]}` (drafts only)
- `GET /api/masters/kpi-sets/export.csv` → CSV of published KPI sets
- `GET /api/masters/bulk-template` (`masters:read`) → `.xlsx` workbook: one sheet per
  master type (codelists, doctypes, industries, prompts, kpi_sets, policies, validities,
  templates + template_sections),
  worked example rows, and a README. List cells are `|`-separated; a row is ignored if its
  key cell is blank or starts with `#`/`example`.
- `POST /api/masters/bulk-upload` (multipart `file`=.xlsx, `masters:draft`) →
  `{created:[{entry, version_no}], updated:[{entry, version_no}], unchanged:[entry],
  errors:[{entry?|sheet+row, message}], note}` — parses the workbook, imports every row as a
  DRAFT in dependency order (same idempotency/ordering as import-bundle). Audit `master.bulk_uploaded`.
- `POST /api/masters/prompts/{key}/sandbox-test` `{sample_docs: [{doctype_code, text}], placeholders?: {}}` → `{content, model, usage}` (FR-A05; calls genai with the DRAFT latest version)
- **Per-section external queries** — a section's prompt master may declare `external_queries:
  [{kind: "news"|"search", query, recency_days?, max_items?}]`: what THIS section asks the
  outside world (ADR-0025). `query` may interpolate only `borrower_name`, `subject_name`,
  `industry_name`, `exposure_countries`, `case_type`, `relationship`,
  `presentation_currency`, `today` — a deliberate subset of the prompt's placeholders, because
  `{{industry_kpis}}` and `{{exchange_rates}}` render as multi-line blocks and a block in a
  search box spends a vendor credit to retrieve nonsense. At most 4 per section; duplicates
  refused; **refused entirely unless `uses_external_context` is true**, or the queries would be
  stored, approved and silently never run. A section declaring none receives the run-level
  default (the borrower and its industry), which is what every opted-in section used to get.
- **Code-value masters** — `segment`, `relationship`, `exposure_country`, `product` (and any other reference list) are governed `codelist` masters (`/api/masters/codelists`, payload `{name, description, parent_list, entries:[{code,label,active,order,parent_code}]}`), versioned + maker-checker like every master. A list naming a **`parent_list`** is DEPENDENT: each entry's `parent_code` names the parent entry it belongs to (empty = valid under every parent), which is how `product` depends on `segment`. Templates carry `segment`/`relationship` as codes and `products` as the product codes they serve (empty = every product in the segment), all validated against the published lists (enforced only once a list exists). Dropdown sources: `GET /api/masters/published/codelist/{key}` → `{key, parent_list, entries:[{code,label,parent_code}]}` (active only); `GET /api/masters/published/sections` → `[{code,name}]` (published section prompts, for the template section dropdown); `GET /api/masters/published/industries` → `[{sector_code, sector_name, industry_code, industry_name}]`, published only, ordered by sector then industry. Two levels (D-24, ADR-0052): the screens call the sector the **Industry** and the industry the **Sub-industry**; the intake screen offers each Industry, then its Sub-industries as an optional second choice, and a case's `industry_code` holds the Sub-industry's code when one is chosen, else the Industry's (`sector_code`). An industry master whose `sector_code` is another item's `industry_code`, or whose `industry_code` is a sector code, is refused with `422`, so a code names one level everywhere. The industry LISTING endpoint returns item keys and version metadata only, so a caller that renders from it shows the analyst a slug (`oilfield_services`) where the industry's name belongs.
- **Template coverage** — `GET /api/masters/published/templates?segment=&product=` → `[{key, name, segment, relationship, products, version, serves_all_products}]`: which published templates can serve a segment/product combination. The transaction screen offers only covered products, and run creation rejects (409) a template that does not serve the transaction's segment and every product on it.
- **Credit-policy master** — `policies` (key = an `exposure_country` code, or the reserved `generic` bank-wide policy). Payload `{country_code, name, description, items:[{code, requirement, category, severity: breach|deviation|advisory, guidance, evidence_doc_types, exception_family: credit_policy|tmrac|documentation, metric, operator: gte|lte|eq|range|qualitative, threshold, unit, basis: as_reported|annualised|ltm|forward_12m|null}]}`. An item is an OBJECTIVE check: `exception_family` says which row of the format's exception table it reports under (which is what lets that table be rendered), and the metric/operator/threshold triple carries the test where the requirement has one — the same vocabulary a risk-acceptance criterion uses, so a limit reads identically whichever it came from (ADR-0011). A qualitative requirement leaves the triple unset and is still assessed, in words.
- **Document validity master** — `validities` (key = a doctype code; ADR-0041). Payload
  `{doctype_code, valid_for: int, unit: "months"|"years", measured_from: "period_end"|"received",
  note: str (≤500, default "")}`: how long a document of that TYPE stays current, measured from
  the end of the period its label names (`period_end`) or from when the platform received it
  (`received`). `valid_for` is a STRICT integer, 1 to 120 months or 1 to 10 years. A 422
  `validation_error` carries one string per refusal in `details`: `doctype_code: unknown document
  type 'x'` (checked against every doctype ITEM, so a retired code still validates);
  `payload.doctype_code must equal the item key 'k'`; `key must be a lowercase slug`;
  `valid_for: Input should be greater than or equal to 1` / `… less than or equal to 120`;
  `valid_for: Input should be a valid integer` (also for `true`, `1.5`, `"3"`, `1.0`);
  `valid_for: 11 years is longer than the 10-year maximum`; `unit: Input should be 'months' or
  'years'`; `measured_from: Input should be 'period_end' or 'received'`; `note: String should
  have at most 500 characters`. What the maker typed is what publishes: 12 months is not
  normalised to 1 year. **A type with no published rule never expires.** Expiry **flags, never
  blocks**: it is computed when a case's documents are read (§3 `Tag.validity`, completeness
  `warnings`) and never stored. **No retire blocker**: retiring a doctype is not refused because
  a rule is keyed on it (its documents keep being dated), and retiring the rule means the type no
  longer expires. The lifecycle, Excel sheet (`validities`: `doctype_code, valid_for, unit,
  measured_from, note`; a `valid_for` that is not a whole number, such as `1.5` or text, is the
  row error `valid_for: a whole number of months or years, not '…'`, never rounded), bundle import
  order (after doctypes) and `master.*` audit (`entity_type` `master:validity`) are every
  master's.
- **There is no RAC master.** Risk-acceptance criteria are negotiated per obligor, so they are uploaded as a `rac_criteria` document attributed to a party and read at run creation (ADR-0010). `RacCriterion` survives as the SHAPE an extracted criterion takes — `{code, metric, operator: gte|lte|eq|range|qualitative, threshold, unit, severity, basis, guidance, quote}` — so the deviation agent, the `ref` a finding quotes and the rendered section are unchanged by where the criteria came from.
- `GET /api/masters/resolve/checklist?country=&products=&industry=` → `{policy_items, master_versions:{policy:{}}, resolved_for:{country,countries,products,industry}, empty}` — the MASTER half of the checklist: the `generic` policy + the policy of EVERY country of exposure. `country` accepts a comma-separated list (a transaction declares up to three) and each one's policy is layered on in declared order; a single code behaves exactly as before. Every item carries `source`/`source_key` so a finding is attributable, and each contributing version is returned for the run's immutable lineage. `products` and `industry` are still accepted so a future policy dimensioned on either needs no contract change. `empty` describes the POLICY only — a transaction with no policy published can still be assessed against an uploaded RAC sheet, so a caller must not read it as "nothing to assess".
**Policy assessment, once — and TWO outcome vocabularies (ADR-0011, ADR-0012).** The transaction is
tested against its whole checklist — the published policy items plus the criteria read from the
obligor's uploaded RAC sheet — by ONE call to `/api/genai/deviations`, made by the
`p2_policy_exceptions` job. Two sections render those outcomes: that section renders the format's
mandated three-row table, and the generated `_deviations` annexure sets out every item.
`checks.deviation.reused_policy_assessment` says whether the annexure rendered the section's
assessment or (when a template carries no policy section) ran its own.

The two halves of the checklist are NOT the same claim, and each has its own vocabulary. A
credit-policy item (`kind: "policy"`) is a CONTROL: `compliant` | `deviation` | `not_assessable`,
where not-assessable is a gap in something the bank requires. A risk-acceptance criterion
(`kind: "rac"`) is a target-market PARAMETER: `outside` | `within` | `not_positioned`, where
`outside` is an exception for the committee to accept on stated grounds, `within` is recorded but
never reported as a pass (the format nowhere asks for confirmation that parameters are within
TM-RAC), and `not_positioned` is a disclosure rather than a missing control. An unrecognised or
absent outcome falls to that half's OWN inconclusive value, never the favourable end. The endpoint
sanitises per item kind and translates across vocabularies (`deviation`→`outside` for a parameter)
rather than discarding a judgement that carried the wrong label. `checks` counts are reported per
half: `{policy: {items, deviation, compliant, not_assessable}, rac: {items, outside, within,
not_positioned}}`.

**The assessment's evidence is DECLARED, not pooled (ADR-0013).** The `p2_policy_exceptions`
section's `depends_on` *is* the evidence set: `_assess_policy` reads only those sections, so the
same graph gives the same assessment under any concurrency. Pooling every completed section instead
meant Part I summaries were read as evidence for Part II controls, and that narrowing the declared
set moved only the release gate. Presentation order is unaffected — these edges control drafting
order alone.

A prompt may declare `uses_rac_parameters`, and an opted-in section is handed the obligor's
negotiated parameters as a grounding document (filtered to its own party's sheets plus the
transaction's) so it can position its own figures and comment. The same block reaches the
materiality and consistency checkers, since a departure the draft ignores is a material omission.
A section may ALSO sit downstream of the assessment and receive its rendered table as
`section_output` grounding — `p2_key_risks_mitigants` does, because the format asks it for the
basis of risk acceptance. It gets both: the table names the departures, the parameters name the
criteria they were measured against. What such a section must not do is appear in the assessment's
own evidence set, which the acyclicity check enforces.

- `POST /api/genai/rac-criteria` `{documents:[{doctype_code,label,text}], agent_rules?}` → `{criteria:[…RacCriterion + quote…], notes, model, usage}` — the RAC EXTRACTION AGENT (service token only). Shape is guaranteed here rather than by payload validation: an unparseable reply returns no criteria, an unrecognised operator falls to `qualitative` (still assessed, in prose) and an unrecognised severity falls to `deviation` — never to `advisory`, which would quietly downgrade a real breach. Capped at 40 criteria per sheet.
- **Per-master Excel** — `GET /api/masters/{type}/xlsx-template` downloads a single-master-type workbook and `POST /api/masters/{type}/xlsx-upload` (multipart) imports it as drafts (per-entry report), for each type separately — alongside the combined `bulk-template`/`bulk-upload`. Sheets map by header NAME, so a workbook downloaded before a column existed still imports. An import **replaces** the entry rather than merging into it, so a blank cell publishes the field empty: this bites on the prompts sheet's `checks` (the structure contract) and on the codelists sheet's `parent_list`/`parent_code` (uploading `product` with those blank publishes it flat, so every product offers under every segment). The generated README states both; the safer path for a dependent list or a contract is the Masters screen.
- `GET /api/masters/opik/status` (`masters:read`) → `{enabled, backend: opik|local, configured, forced_off, has_credentials, detail, url?, project?, sdk_installed?, reachable?}` — where **section-prompt** content is stored. Opik engages automatically only once its path/credentials are configured; **until then the normal database is used** (`backend: "local"`). When engaged, publishing a section prompt writes its text to the Opik prompt library and stamps the returned commit on the version's `provenance.opik`; resolution reads the text back (fail-open to the master-config snapshot). The key is never returned — only `has_credentials`. Standing/agent rules are unaffected.
- `GET /api/masters/export-bundle` (business_admin/auditor) → `{bundle_version, masters:
  [{mtype, key, version, payload}], settings}` — every published master, for environment
  portability. `POST /api/masters/import-bundle` `{masters, settings?}` (business_admin) →
  imports as DRAFTS in dependency order (doctypes → industries → prompts → KPI sets →
  templates), skipping entries identical to the published payload; maker-checker still governs
  publication. An entry exactly equal to the published payload is `unchanged` before any
  validation, so this system's own export imports back even under a rule added since; every
  other entry is validated as a new version is.
  → `{created, updated, unchanged, errors, settings_restored: [key],
  settings_refused: [{key, code, allowed}], settings_not_restored: [{key, why}], note}`.
  `settings` (the export's block) is applied at once, as the settings PUT applies it, and only
  when the caller holds `masters:settings` (otherwise it is ignored and `note` says so); only
  the keys below are restored, each listed in `settings_restored`, and audited as
  `settings.updated` `{restored_from_bundle: [key], refused_from_bundle?: [key]}`. Each key is
  checked as the settings PUT checks it (ADR-0046): coerced the same way (`"3"` restores as 3,
  `true` as 1), a null refused. A refused key is not restored; it is listed in `settings_refused`
  with its `code` (`below_min`, `above_max`, `not_a_number`, `not_a_whole_number`, `not_finite`,
  `not_allowed`, `not_true_or_false`, `no_value`) and the range `allowed`, and `note` gains
  ` (<key> <words>, so it was not restored)` for it. LLM config keys and keys nothing reads are
  never restored: `settings_not_restored` lists each with `why: "llm_config"|"unknown"`.
  `master.bundle_imported` records counts only: `{created, updated, unchanged, errors,
  settings_restored, settings_refused}`. **`internet_documents_enabled` is
  restored only as a real `true` or `false`** (ADR-0042): any other value is left out of
  `settings_restored` and `note` gains ` (internet_documents_enabled was not true or false, so
  it was not restored)`. A bundle that changes the switch's effective value also emits
  `settings.internet_documents_changed` with `via: "bundle"` (below), first of the import's
  events, before `master.bundle_imported` and `settings.updated`; its `rev_after` is hashed
  from the rows read back as stored, so it is the `_rev` the next GET gives. An import that
  restores settings holds the settings table as the settings PUT does (below), before it reads
  anything, until it commits, its masters included, and on SQLite answers `409 settings_busy`
  as the PUT does when kept waiting. CLI:
  `scripts/masters_bundle.py export|import bundle.json` and
  `scripts/masters_bundle.py template|bulk-upload masters.xlsx`.
- `GET /api/masters/settings` (`masters:read`) → `{tagging_confidence_threshold, tagging_mode,
  agents_materiality_enabled, agents_consistency_enabled, agents_deviation_enabled,
  agent_revision_limit, consistency_scope, worker_concurrency, max_concurrent_runs,
  email_notifications, connectors_search_enabled, connectors_news_enabled,
  internet_documents_enabled, kpi_injection_enabled, rag_mode, rag_enabled, rag_top_k,
  grounding_budget_chars, grounding_max_facts, reading_facts_per_section, reading_reuse_enabled,
  peer_benchmark_enabled, _llm:{provider, model, base_url, max_tokens, api_key_env, api_key_configured,
  embed_provider, embed_model, embed_base_url, embed_dim, embed_api_key_env,
  embed_api_key_configured}, _rev}` — every key is its stored value, or its default when none
  is stored. `_llm` is a read-only view of the effective LLM egress — no secret value — asked
  of the genai gateway on every GET (up to five seconds); `_rev` is the revision of these
  settings (a hash of the stored rows of the keys above, `DEFAULT_SETTINGS`'s, and of no
  other row of the table: the LLM overrides `PUT /api/masters/llm-config` writes there leave
  it as it was) ·
  `PUT /api/masters/settings` (`masters:settings`, business_admin; whitelist — only the
  scalar/bool keys above, not `_llm` or `_rev`, each optional, plus `rev?`) → the same shape
  as the GET, `_rev` included, so the next save is checked against the revision this one
  made. That `_rev` is the one the next GET gives, whatever session the rows came from: each
  row's `updated_at` is hashed as the UTC instant it is (a naive one as UTC already), and the
  PUT reads its rows back as stored before hashing them, so a save that updated a row is not
  refused as stale on the screen's next save (ADR-0042). **`rev`** is the `_rev` the edit was
  made against: when it is sent and no longer matches, the PUT is a `409 stale_settings`
  ("these settings were changed elsewhere (by another admin, or on another screen) since this
  screen loaded them; reload and re-apply your change") and nothing is written;
  absent, the last write wins, as for a caller written before it. **The check and the writes
  are one compare-and-set** (ADR-0042 §1): the PUT holds the settings table before it reads
  the rows it checks, as its transaction's first statement (`BEGIN IMMEDIATE` on SQLite,
  `LOCK TABLE settings IN SHARE ROW EXCLUSIVE MODE` on PostgreSQL), reads its rows back and
  hashes them before it commits, and lets go at the commit; the audit events are emitted after
  it, the flip's first. Of two saves sent with one `rev`, the second waits for the first, reads
  what it wrote, and is the `409 stale_settings`; one sent with no `rev` waits, then saves. The
  hold blocks other writes to the table and no read, so
  `GET /api/masters/settings/internet-documents` answers during a save. PostgreSQL waits on
  the lock as long as it is held. On SQLite a save that waits longer than the driver's busy
  timeout (five seconds) is a `409 settings_busy` ("another configuration change was being
  saved at that moment; try saving again"), with nothing written; the Settings tab shows the
  message and, unlike for `stale_settings`, does not reload, so the edit is kept to save
  again. Audit: `settings.updated`
  `{before: {stored key: value}, after: {sent key: value}}` (`before` holds stored rows only, so
  a key never stored before reads as unset). `agents_deviation_enabled` (bool, default true)
  is the policy/RAC deviation agent's switch (FR-D09).
  **Long documents (ADR-0049).** `grounding_budget_chars` (int, default 200,000, 20,000–10,000,000)
  is "Document text per model call": a call's documents go whole when they fit it, and a longer
  document is read in full in parts of this size before its sections are drafted. It is used only
  for a model that reports no window: on one that does, the run's figure is the window's
  (ADR-0051, §4 `POST /api/runs`).
  `grounding_max_facts` (int, default 120, 20–1,000) is "Facts per model call", the most facts one
  call is given. `reading_facts_per_section` (int, default 12, 5–80) is "Facts per section from each
  part", the most facts the reading pass's first call on a part takes for one section; a section
  with more is read again alone. `reading_reuse_enabled` (bool, default true) lets a run reuse a
  reading an earlier run of the case made under the same key (ADR-0049 §9). All four are
  snapshotted on each run. `rag_mode` (off | keyword | embedding) is now the passage ranking: `off`
  and `keyword` both mean the built-in ranking (BM25 over the document's own pages, no index; a
  stored `keyword` still makes intake index the passages' text, which no run reads, ADR-0049
  Follow-ups); `embedding` means the built-in ranking merged with the embedding ranking where a
  document is indexed and an OpenAI-compatible or Azure embedding model is set up, and the
  built-in ranking otherwise. The legacy boolean `rag_enabled` is still accepted and maps True → `embedding`.
  `rag_top_k` (1–50) is still stored and accepted, so bundles, snapshots and saves that carry it
  keep working; no run reads it and it is no longer on the Settings tab.
  `consistency_scope` (per_section | post_generation, default post_generation) selects
  WHEN the consistency-check agent runs — per section, or once memo-wide after every
  section is drafted (re-drafting only the sections it flags). `agents_materiality_enabled`
  and `agents_consistency_enabled` are KILL SWITCHES, not overrides: a section that asks
  for a critic (`checks` on its prompt master, ADR-0018) still does not get it when the
  bank has turned it off, and a section may decline a critic the bank has left on. `worker_concurrency`
  (1–64) is the number of jobs (sections, and parts of long documents being read) run in parallel; it applies at runtime (clamped
  to `CAM_WORKER_POOL_SIZE`, the pool spawned at startup) without a restart.
  `max_concurrent_runs` (1–64, default 4) is how many runs generate at once — bursts
  beyond it queue and start automatically as running runs finish. `email_notifications`
  (bool, default true) additionally emails the run's creator on completion; sending
  requires SMTP configured at deploy time (`CAM_SMTP_*`) — with no SMTP host the mailer
  logs the message rather than sending, so the toggle is safe to leave on.
  `kpi_injection_enabled` (bool, default FALSE) re-links the central KPI framework: when on, an
  industry's published KPI set is injected as `{{industry_kpis}}` into every section whose prompt
  sets `uses_industry_kpis`. Off is the current design — sector metrics belong in the section's
  industry-specific prompt (see §2) — and the KPI masters, their import and the placeholder are
  retained either way.
  `peer_benchmark_enabled` (strict bool, default TRUE; ADR-0050, D-22) sets each Financial
  Analysis block beside the latest audited figures of other borrowers with a signed memo in its
  industry, or its sector when the industry has fewer than 3. On unless a business admin turns it
  off: it prints other borrowers' names and signed figures in a memo, for everyone who can read
  it. A row saved while the default was false keeps its value. It is
  read once, when a run is created, and the peers are frozen on the run (§5); signed memos are
  read into peer figures whether it is on or off (§7, `POST /api/cams/peer-candidates`). The
  minimum of 3 peers, the 24-month window and the 8 listed peers are fixed in
  `cam.common.peers`, not settings.
  **`internet_documents_enabled`** (bool, default FALSE; ADR-0042) is the one master switch for
  documents from the internet: every request the retrieval service sends (GLEIF, the registry
  feeds, the SerpApi searches that find a company's site and an industry's reports, robots.txt,
  terms, company and publisher pages and files), keeping what it fetches in the industry
  library, and filing fetched or library copies into cases (§9). It ships off on a new
  installation and on an upgrade alike, since a key with no stored row reads as its default,
  and it is on only when the stored value is exactly `true`. The PUT takes a real bool only
  (`StrictBool`: `"true"`, `1` or `"yes"` is a `422`). One business admin changes it, with no
  maker-checker; a change of its effective value emits, besides `settings.updated` and before
  it, **`settings.internet_documents_changed`** (`entity_type: settings`, `entity_id: global`,
  `detail: {before: bool, after: bool, via: "settings"|"bundle", rev_before, rev_after}`; none
  when the value is unchanged), configuration-family. `rev_before` is the `_rev` read under the
  hold before anything was written, the one `rev` is checked against, and `rev_after` the
  `_rev` the save left, 16 hex characters each: in sequence one flip's `rev_after` is the next
  one's `rev_before`, so flips the audit service received out of order can be put back in
  order, unless another save came between them (`settings.updated` carries no revision). It is independent of `connectors_search_enabled` and
  `connectors_news_enabled`, which fetch no document, and orchestration never reads it.
- `GET /api/masters/settings/internet-documents` (`masters:read`, which the service identity
  holds) → `{enabled: bool}` — the switch alone, from the stored row (default off; on only for
  a stored `true`), with no genai call, for the retrieval and document services to read before
  they fetch, store or file (ADR-0042). The settings GET waits on genai for its `_llm` block,
  and a reader with a three-second timeout that fails closed would read a slow gateway as off.
- **Limits on these numbers (ADR-0046).** Every number the settings PUT, the LLM config PUT and a
  prompt's `model_overrides` take is held to its row of `common/limits.py`, and refused on write,
  never clamped: `tagging_confidence_threshold` 0–1, `agent_revision_limit` 0–3,
  `worker_concurrency` and `max_concurrent_runs` 1–64, `rag_top_k` 1–50, `grounding_budget_chars`
  20,000–10,000,000, `grounding_max_facts` 20–1,000, `reading_facts_per_section` 5–80. A value outside its row
  is `422 validation_error`; so is NaN, Infinity or 1e400 (a non-finite threshold reads
  "tagging_confidence_threshold must be within [0, 1]", a whole-number field "Input should be a
  finite number"). A stored value found out of range where it is used is clamped there and
  recorded (`run.limit_clamped`, `settings.limit_clamped`, §8).
- `GET /api/masters/llm-config` (`masters:read`) → the admin-set LLM overrides (only keys that
  were set; absent → the gateway's env default), plus `call_deadline_seconds`: the deployment's
  `CAM_GENAI_DEADLINE_SECONDS`, read-only (the PUT ignores it, ADR-0043). `PUT /api/masters/llm-config` (business_admin)
  `{llm_provider?: mock|anthropic|openai, genai_model?, genai_base_url?, genai_temperature?,
  genai_timeout_seconds?, genai_auth_scheme?, genai_api_key_env?,
  genai_embed_provider?: mock|openai|azure, genai_embed_model?, genai_embed_base_url?,
  genai_embed_api_key_env?, genai_embed_dim?, azure_openai_endpoint?,
  azure_openai_api_version?, azure_openai_api_key_env?, azure_openai_reasoning?}`
  (llm_provider also accepts `azure`) → persists the non-secret egress config
  (chat AND embeddings) and pushes a live reload to the gateway (no restart). The API key
  VALUE is never accepted or stored (NFR-06) — set it in the env/vault var named by
  `genai_api_key_env` / `genai_embed_api_key_env`. `base_url` required (http/https) when
  the respective provider is `openai`; `genai_embed_model` required for an openai embedder.
  Audits `settings.updated` (entity `llm_config`). Limits: `genai_temperature` 0–2,
  `genai_embed_dim` 16–8192, `genai_timeout_seconds` 1–1800 and never
  above the call deadline, else `422` "the timeout cannot exceed the call deadline of N s".
  There is no `genai_max_tokens` (ADR-0051): one sent is ignored, and one saved before is not
  applied, so a reply runs to the model's own maximum.
- `GET /api/masters/published/doctypes` → `[doctype payload]` (all currently-published doc types;
  used by tagging/document services — avoids N+1 version lookups)
- `GET /api/masters/published/validities` (`masters:read`) → `[{doctype_code, doctype_name,
  valid_for, unit, measured_from, note, version}]`, sorted by `doctype_code` (ADR-0041).
  Published and EFFECTIVE versions only: a rule dated forward is absent until its day, a retired
  rule is absent, and a doctype with no entry never expires. `doctype_name` is the doctype's
  published name, else its code (a retired doctype has no published version), so a warning names
  a document a credit officer can read. Read by the document service on every read of a case's
  documents, and by the retrieval service once per industry lookup and once per library list,
  for the `industry_report` rule alone (§9, *Staleness*).
**`shipped_baseline` means this version ARRIVED WITH THE SOFTWARE** (ADR-0023): the product
installs its own configuration at master-config startup, authored by `system:product-baseline`
with **`approved_by` null** — no maker proposed it and no checker approved it. A caller that
renders an approver must print that statement; an empty `approved_by` drawn as a dash reads as a
hole in the maker-checker record rather than as the fact that there was none. The item listing
(`GET /api/masters/{mtype}`) carries `on_shipped_baseline` for the same reason at the list level:
which masters are still the defaults and which the bank has reviewed.

The install is **per item and never overwrites**: a key that exists is left alone forever, so an
administrator's versions survive a restart and a master they retired stays retired. Disabled with
`CAM_INSTALL_BASELINE_MASTERS=false` (the e2e fixture and the unit suites, which publish their
own vocabulary).

- `GET /api/masters/published/standing-rules?agent=` → `{global_rules: {prompt_key, version,
  prompt_text}|null, agent_rules: {prompt_key, version, prompt_text}|null}` — the two governed
  prompt layers a caller needs to compose one model turn, resolved to their currently-published
  text in a single request. `agent` names a role in `AGENT_RULE_KEYS`; an unknown role is a `404`
  rather than a silent `null`, so a typo in a caller cannot read as "this bank published nothing".
  Either layer is `null` when that master has never been published — the caller composes without
  it (a bank that has not written house rules still gets a working assistant).
  It exists for the **conversational** roles. A pipeline role receives its rules from
  orchestration, which already holds the resolution; the editor is called straight from the output
  service on an analyst's keystroke and had no way to reach them — see ADR-0022.

```
ExternalQuery = {kind: "news"|"search", query, recency_days?, max_items?}
VersionMeta = {version_no, status, created_by, created_at, submitted_by?, approved_by?,
               approved_at?, effective_from?, change_note, provenance,
               shipped_baseline: bool}
Version     = VersionMeta + {payload}
```

### Payload schemas (validated at save; placeholder syntax validated per FR-A04)

```
prompt   : {section_code, section_name, scope: "section"|"global",
            industry_code?: str, product_code?: str,   # which transactions this wording serves
            prompt_text,
            source_doc_types: [doctype_code], uses_industry_kpis: bool,   # legacy, see below
            uses_external_context: bool,   # opt this section into news/web connectors
            uses_rac_parameters: bool,      # hand this section the obligor's TM-RAC envelope
            rendering_hints?: str, model_overrides?: {model?, temperature?, max_tokens?},
            checks?: {materiality: bool, consistency: bool, structure: bool,
                      critic_prompt?: str,
                      tables?: int, decimals?: int, no_empty_cells?: bool,
                      headings?: [str], required_lines?: [str], max_extra_lines?: int,
                      table_specs?: [{columns?: [str], rows?: [str],          # exact
                                      column_count?: int, columns_start?: [str],
                                      columns_end?: [str],                    # generated headers
                                      rows_required?: [str], rows_prefixed?: [str],
                                      row_count?: int, min_rows?: int,        # generated labels
                                      totals?: [{row, of: [str]}],
                                      decimals?: int, no_empty_cells?: bool}]}}
           `columns`/`rows` are exact and in order. The other forms exist because this
           format GENERATES parts of a header or label, and pinning the authored
           placeholder literally is not a stricter check but a WRONG one: a prompt that
           says "the five row labels are RELATIVE, not literal — replace them with the
           two latest audited years" is failed by an exact pin on every compliant draft.
           So the mandated part is pinned instead — the count, the literal columns at
           either end, the row-label prefix before the date the drafter supplies.
           `required_lines` are mandated lines that are neither table nor sub-heading (a
           page-header field, a closing `Pack gaps:` line); they are prefix-matched, in
           order, and excluded from `max_extra_lines` so a line is never charged twice.
           An exact list refuses the weaker forms beside it, and `tests/
           test_compliant_drafts.py` asserts a draft doing exactly what each prompt says
           still passes.
template : {name, segment: "corporate"|"fi"|"project_finance", relationship: "etb"|"ntb",
            template_instructions: str,
            sections: [{order:int, section_code, mandatory: bool,
                        include_if_doctype?: doctype_code|null, length_guidance?: str,
                        fixed_format: bool}],
            required_doc_types: [doctype_code]}
           `required_doc_types` is the CRITICAL document set — what a review
           cannot be written without. It is stored on the template, but it is
           never authored there: the shipped default is read from the `critical`
           flag on the bank's own document list (seed/doctypes.json), so the
           required set is always a subset of the documents the bank has. An
           admin may still amend it per template under maker-checker.
doctype  : {code, name, description, synonyms: [str], keywords: [str], active: bool,
            file_constraints?: {formats:[".pdf",...], max_mb:int, max_count:int},
            feeds_sections?: [section_code]}
industry : {sector_code, sector_name, industry_code, industry_name}
           # sector_code must be a code a guide can be named by, ^[a-z0-9_]{1,64}$, on
           # every new item or version, rollback and import (ADR-0048). This check, like
           # the slug checks on keys and codes, takes the whole value: a final line
           # break is refused
kpi-set  : {industry_code, kpis: [{code, name, definition, unit, polarity: "higher_better"|"lower_better",
            benchmark?: str|null, sections: [section_code]}]}
validity : {doctype_code, valid_for: int 1..120 (≤10 when unit is years),
            unit: "months"|"years", measured_from: "period_end"|"received", note: str ≤500}
```

Item `key`: prompts → composed from `section_code` + the two axes (below); global rules use key
`global_standing_rules`; templates → slug; doctypes → `code`; industries → `industry_code`;
kpi-sets → `industry_code`; validities → `doctype_code`.

#### Industry / product specific section prompts

A section's BASE prompt serves every transaction. Alongside it a bank may publish VARIANTS that
serve one industry, one product, or one pairing of the two; generation resolves the most specific
published match and falls back to the base. The dimensions live in the item key, COMPOSED from
`payload.industry_code` and `payload.product_code` so a key can never disagree with the prompt it
holds:

```
p2_financial_analysis                       base — serves everything
p2_financial_analysis__steel__any           steel, any product
p2_financial_analysis__any__term_loan       any industry, term loans
p2_financial_analysis__steel__term_loan     steel term loans
```

`__` separates the axes (no master code contains a double underscore) and `any` is reserved for
"not dimensioned on this axis" — a real industry or product code of `any` is rejected. A variant
may only be saved once the section has a base prompt to fall back to (422 otherwise), it must be
section-scope, and a template section names the SECTION, never a variant.

Specificity order, most specific first — industry outranks product because the bank's format
organises its analytical sections by sector while product shapes the structure sections:

1. `section__industry__product` (each of the transaction's products, in the order it lists them)
2. `section__industry__any`
3. `section__any__product`
4. `section`

The industry axis has two rungs (D-24): a variant may name a Sub-industry or an Industry (a
sector code). For a case filed under a Sub-industry the ladder is Sub-industry + product,
Sub-industry, Industry + product, Industry, product, base; a Sub-industry with no wording of its
own is served by its Industry's. A case filed at the Industry level has one rung, its own. The
same holds for each `subject_industries` code.

`GET /api/masters/resolve/template/{key}?industry=<code>&products=<code,code>&subject_industries=<code,code>`
performs the resolution; called with no axes every section resolves to its base prompt. Each
resolved section carries `prompt: {key, section_code, version, payload, provenance, selected:
{industry, product, variant: bool, considered: [key]}}`. `considered` is the ladder actually
walked, so a run distinguishes "the bank chose this wording" from "the bank has not written the
more specific wording yet".

`subject_industries` names the OTHER industries on the transaction — the parties that do not do
what the transaction does. Each section then also carries `prompt_by_industry: {industry_code:
<same shape>}`, but ONLY for industries whose resolution actually DIFFERS from the
transaction's, so the snapshot grows by the variants a run really uses rather than by the number
of parties on the file (measured: one extra industry added 9 KB to a 187 KB resolution).

##### `{{industry_kpis}}` is delinked

The central KPI framework used to be injected into a generic prompt at runtime. Sector metrics now
live in the section's industry-specific prompt, where they are versioned together with the wording
that uses them, so the injection is OFF: `{{industry_kpis}}` resolves to a short note saying there
is no central framework. Everything behind it is retained — the KPI-set masters, their CSV import,
`GET /api/masters/resolve/kpi-set/{industry_code}`, the renderer and the placeholder — and the
`kpi_injection_enabled` setting restores the old behaviour for any section whose prompt still sets
`uses_industry_kpis`.

`GET /api/masters/resolve/kpi-set/{code}` → `{industry, kpi_set_code, kpi_set_version, kpis}`.
`code` is a Sub-industry or an Industry (D-24). The Sub-industry's own KPI set is used, else its
Industry's; `kpi_set_code` names the one used (`null` with `kpis: []` when neither has one).
`industry` is the master payload with `level: "sub_industry"`, or, for an Industry code,
`{sector_code, sector_name, industry_code: <the code>, industry_name: <the sector's name>, level:
"industry"}`, so `{{industry_name}}` prints the level the case was filed at; `null` for a code
neither level has.

Allowed placeholders in prompt/template text (FR-A04): `{{borrower_name}}`, `{{subject_name}}`,
`{{subject_role}}`, `{{case_type}}` (the `review_type` code list's LABEL — what kind of
application this is, e.g. "Annual Review — unchanged basis"; NOT the coverage segment),
`{{relationship}}` (etb/ntb), `{{industry_name}}`, `{{industry_kpis}}`,
`{{doc:<doctype_code>}}`, `{{today}}`, plus the presentation-basis and support tokens documented
below. Unknown placeholders or unknown doctype codes → `422 validation_error` with a
list of offending tokens.

`{{borrower_name}}` and `{{subject_name}}` are deliberately distinct. The first always means the
TRANSACTION's borrower; the second means whoever the current block is about, which on a
per-entity section of a support-dependent facility is a guarantor rather than the borrower
(FR-D12). Splitting them keeps `{{borrower_name}}` meaning what it always meant in prompts that
already use it, and gives a prompt author a way to address the party being assessed. Where a
section has no single subject — the transaction itself, or a combined commentary —
`{{subject_name}}` falls back to the borrower, so it can be used unconditionally.
`{{subject_role}}` names what that party is to the transaction — `obligor`, `guarantor` or
`insurer / ECA` — so a guarantor's block does not read like an obligor's. The role wording has
one definition, shared by the placeholder and the block instruction the worker prepends, because
a prompt calling the subject an obligor beneath an instruction calling it a guarantor is worse
than either alone. All seven per-entity sections of the seeded format address their subject by
both tokens while still naming `{{borrower_name}}`, so a guarantor's block knows whose deal it
stands behind.

Note for offline runs: the mock provider composes from the resolved placeholder MAP and never
reads the prompt text, so it reads `subject_name` directly. Resolving a token into a prompt
cannot reach it.

```
ResolvedTemplate = {template_key, template_version, template: <payload>,
                    global_rules: {prompt_key, version, prompt_text}|null,
                    sections: [{order, section_code, mandatory, include_if_doctype, length_guidance,
                                fixed_format,
                                prompt: {key, section_code, version, payload, provenance,
                                         selected: {industry, product, variant, considered}},
                                prompt_by_industry?: {industry_code: <same shape>}}],
                    doctype_master_versions: {code: version_no},
                    settings: {tagging_confidence_threshold}}
```

---

## 3. document (`/api/cases`, `/api/documents`, `/api/knowledge`)

Owns cases, document intake (VAF pipeline), tags, completeness. Binaries and text
extracts go to blob storage (`.data/blobs`, `.data/extracts`) — never the DB (NFR-03).

- `POST /api/cases` `{borrower_name, segment, relationship, industry_code,
  exposure_countries?: [code], group_proposal?, products?: [code], borrowers?: [name],
  structured_transaction?, has_guarantor?, guarantor_count?, guarantors?: [name],
  has_insurance?, insurer_count?, insurers?: [name], repayment_support_dependent?,
  party_industries?: {name: industry_code}, party_refs?: {name: customer_ref}}`
  → `Case`. The TRANSACTION inputs:
  `exposure_countries` and `products` are code-list codes (products are filtered by segment and
  by template coverage); `borrower_name` is the PRIMARY borrower and `borrowers` adds the
  further entities of a group proposal. `group_proposal` and `borrowers` must agree (422).

  **Every stated code is validated against the published masters** — `segment`, `relationship`,
  `industry_code`, each `exposure_countries` entry and each `products` entry — and an unpublished
  one is a 422 naming the field, the value and the list. `product` is a DEPENDENT list, so
  membership is not enough: a product whose entry names a different segment is refused too
  (`'fi_line' is not offered under the 'corporate' segment`), which is the invariant the
  dependent dropdown enforces client-side. An entry with no `parent_code` is offerable under
  every segment. Each list is checked independently and each check is SKIPPED when its list comes
  back empty, so a masters outage or a taxonomy published in stages degrades to no enforcement
  rather than closing intake. Enforcing this at intake matters because nothing downstream fails
  on an unknown code — it resolves to nothing: an unpublished segment matches no CAM template and
  an unknown exposure country applies no country credit policy, so the memo is drafted as though
  the bank had no rule for either.

  **There is ONE country field: `exposure_countries`, and nothing else.** It is a LIST because
  a transaction can be exposed in more than one place, capped at `MAX_EXPOSURE_COUNTRIES` (3)
  server-side as well as in the form — a cap the client owns is not a cap. Exceeding it is a
  422 rather than a silent truncation, which would drop a declared credit fact; a repeated code
  is de-duplicated (a slip with one obvious reading) before the cap is applied, and analyst
  order is preserved.

  **There is no primary country field** — not entered, not derived, not stored. The first entry
  is the primary because the analyst put it first, and it is what keys the country credit
  policy. There used to be one: `Case.booking_country`, derived as `exposure_countries[0]` and
  carried beside the list. Derived or not, it was a second place the same fact lived, and it
  kept a word the bank had stopped using alive in the schema, the API response, the masters
  workbench and every audit record. It is gone, along with the single-country request shorthand
  that fed it, the two placeholder fallbacks that read it when the list was empty, and its key
  on the run's `resolution` snapshot. The vocabulary is now one word in one place: the code list
  is `exposure_country`, the form says Exposure country, the policy master is keyed by an
  exposure-country code, and the case states `exposure_countries`.

  Snapshotted onto the run's `case` block like every other credit fact, given to the policy
  assessment as transaction context, and exposed to prompts as `{{exposure_countries}}`
  (upper-case codes; `none stated` when absent — never a guess, since a memo naming a country
  nobody declared asserts a credit fact on the analyst's behalf).

  **Every declared country's credit policy applies.** `GET /api/masters/resolve/checklist`
  accepts `country` as a comma-separated list and layers each country's policy on top of the
  bank-wide `generic` one, in declared order, returning `resolved_for.countries`. Resolving
  only the primary would report its checks as the whole checklist, and an absent check reads as
  a satisfied one.

  Structure and third-party support (FR-C01a) are credit facts, not metadata, so they are
  declared at intake and snapshotted onto every run. The DECLARED party count is stored
  alongside the names because the two legitimately differ — an analyst may know there are
  three guarantors and be able to name two; the shortfall is disclosed in the memo's gap
  trailer rather than reconciled silently. Naming MORE parties than declared is the opposite
  case: not incomplete information but a contradiction, and rejected (422). Support parties
  without their flag, a flag with no party behind it, duplicate names, and
  `repayment_support_dependent` on a transaction with neither a guarantor nor an insurer are
  all 422. `repayment_support_dependent` is the consequential one: it tells the memo that the
  obligor's own cover ratios do not evidence repayment capacity, so the support provider must
  be assessed as the primary source of repayment.

  `party_industries` states WHAT EACH NAMED PARTY DOES, keyed by its name — a map rather than
  parallel arrays because names are already unique across a transaction (documents are
  segregated by matching them). A steel obligor may be guaranteed by a bank and insured by an
  ECA, and assessing all three under the steel framework measures a bank on metal spread. A
  party left out of the map inherits the transaction's `industry_code`, which is the behaviour
  before parties could carry one. Two 422s, both because the alternative is a silent wrong
  answer: naming a party that is not on the transaction (a typo would leave the real party on
  the transaction's industry), and an industry outside the published taxonomy (which would
  resolve to no KPI set and no prompt variant). The taxonomy check is skipped while no
  industries are published — the same warm-up rule the segment/product checks follow.

  `party_refs` gives the bank's own customer identifier (CIF) of each named party, keyed by its
  name as `party_industries` is (ADR-0050). It is optional, and a party left out carries `""`.
  An identifier is trimmed and its inner spaces folded to one; it must then be at most 64
  letters, digits, spaces, dots, dashes or slashes, starting with a letter or digit (422
  `customer_ref must be …`). Naming a party that is not on the transaction is a 422 (`party_refs
  names no party of this transaction: <names>`). `case.created` carries `party_refs` in its
  detail when any party has one. The portfolio peer comparison tells borrowers apart by it
  (§5, §7): names drift between memos, the identifier does not.
- `GET|POST /api/cases/{id}/parties` → `[Party]` / `Party` (`{name, kind, industry_code?,
  customer_ref?}`), `kind` one of `borrower` | `guarantor` | `insurer`; `?kind=` filters the
  listing. `Party` carries `industry_code` — blank means "not stated", and the transaction's
  industry stands in at the point of use, so the record keeps "stated" and "inherited"
  distinguishable — and `customer_ref`, the bank's identifier under the rule of `party_refs`
  above (`""` when not given).
  `DELETE /api/cases/{id}/parties/{party_id}` → 204. Parties are the transaction's NAMED
  ENTITIES and documents are attributed to one of them (FR-C04a), which is what keeps a
  guarantor's audited accounts out of the obligor's analysis. Names are unique case-wide, not
  per kind, because segregation matches on the name — two parties sharing one would be mutually
  unattributable. Naming a guarantor or insurer sets its flag and raises the declared count to
  at least the number named; REMOVING one does not lower the count, so an un-named declared
  party stays a disclosed shortfall. The primary borrower cannot be removed, nor can any party
  that still has documents attributed to it (409).
- `PATCH /api/cases/{id}/parties/{party_id}` `{customer_ref}` (`case:create`) → `Party`: sets or
  clears a party's customer identifier, under the rule of `party_refs` above (422), for a case
  opened before the field existed or one where it was not to hand (ADR-0050). Nothing else of a
  party changes this way; its name is what its documents are matched by. An unknown party is a
  404. A change emits `case.party_updated` `{party, kind, customer_ref: {from, to}}` (§8); saving
  the identifier the party already has records nothing.
- `GET|POST /api/cases/{id}/borrowers` → `[Borrower]` / `Borrower` (`{name, customer_ref?}`) — the
  `kind=borrower` view of the same rows; 
  `DELETE /api/cases/{id}/borrowers/{borrower_id}` → 204. The primary borrower cannot be
  removed, nor one that still has documents attributed to it (409).
- `PATCH /api/documents/{id}` `{party_id?}` → `Document` — re-attribute a document to a
  borrower of the transaction (empty string clears it).
- `GET /api/cases` → `[Case]` (analyst: own; reviewer/auditor/service: all)
- `GET /api/cases/{id}` → `Case`
- `POST /api/cases/{id}/documents` — **multipart, exactly ONE file per request** (FR-C02/NFR-07;
  FE fans a multi-select out into sequential single-file requests). Optional form fields:
  `origin` (`upload`|`chat`|`repository`, default `upload`), `period_label`, `borrower_id`
  (attribute the document to one borrower of the transaction; absent = the whole transaction).
  `origin: retrieved` is a real origin and a `422` here: it says a permission receipt stands
  behind the file, and only the retrieval service's own route below may set it.
  Pipeline (synchronous): validate (ext/size) → AV scan (built-in EICAR + optional ICAP) → sha256 + duplicate check
  → store blob → extract text → auto-tag via tagging service.
  → `201 Document` (status `ready`|`no_text`) or `201 Document` with status `quarantined`
  (the record is created so the user sees the reason; quarantined docs are never usable).
- `POST /api/cases/{id}/pull` `{source: "repository", external_ref: str}` → `Document`
  (repository-pull stand-in; loads a fixture blob through the SAME pipeline — FR-C03)
- `GET /api/cases/{id}/documents` → `[Document]`
- `GET /api/documents/{id}` → `Document` · `GET /api/documents/{id}/text?case_id=` (service or
  case-scoped user) → `{text, page_map, text_chars, extract_cuts, empty_pages, sha256,
  no_text_reason, file}`: the stored extract and what it records about itself, read together so a
  page map, a cut or an empty page can never be paired with another extract (ADR-0049). `sha256` is
  the extract's (`Document.extract_sha256`); a reading of the document is tied to it. A document
  stored before these were recorded gets them on this read, once, from its stored extract. `file`
  describes the uploaded file, never its bytes, for a plan that may send a PDF as the file itself
  (ADR-0053): `{media_type, size_bytes, sha256, pages}`. `media_type` is `application/pdf` for a
  PDF (by its content type or a `.pdf` name), else the stored content type; `sha256` is the file's
  (`Document.sha256`); `pages` is the page map's length or the last page in `empty_pages`, whichever
  is more, and null for a file that is not a PDF. A scanned PDF has no text, and every page of it
  is in `empty_pages`.
- `GET /api/documents/{id}/file?case_id=` (service or case-scoped user) → the file as it was
  uploaded, `inline`, with its content type. A quarantined file is never served (`409
  quarantined`). `case_id` pins the read to one transaction, as on the text route (`403` "document
  belongs to a different transaction"): genai reads a PDF it sends as the file this way, through
  the gateway (ADR-0053).

  **The listing fills in older documents.** `GET /api/cases/{id}/documents` fills in `text_chars`,
  `extract_cuts`, `empty_pages`, `extract_sha256` and `no_text_reason` once for each document
  stored before they existed, from its stored extract: its length and hash; a cut when its length
  is exactly the old 2,000,000-character cap or the current one (`total: null`, since the original
  length is not known); `rows_old` when it holds the old 200-row cut's line; for a PDF, the pages
  its page map skips (`no_text_layer`; pages after the last page with text cannot be known); and
  why a `no_text` file has none. An extract it cannot read is skipped, and tried again on the next
  listing.

  On these two reads, and ONLY these two, every tag carries `validity` (ADR-0041): computed
  when the list is read, from the published document validity rule (§2) and today, and never
  stored, so publishing a new rule re-dates every document on the next read. It is absent from
  every write response (upload, pull, retrieved filing, tag add or patch, document patch); the
  SPA reloads the list after a write. The document service reads the master once per read
  request, with a 3-second timeout and no cache, after its database session has closed, and
  skips the read when no document in the response has a tag. Dates are **UTC calendar days**.

  `case_id` PINS the read to one transaction: supplied and mismatched is a `403`. Own-scoping is
  waived for service principals here (the pipeline reads across cases), so a service token carries
  no case boundary of its own — and any endpoint forwarding a USER-SUPPLIED document id under that
  token is as wide as the whole corpus. The CAM chat did exactly that with
  `attached_document_ids`, so a hand-crafted request named another borrower's document and read
  its extracted text back through the model's reply. Optional here because generation legitimately
  reads a case's documents without stating one; **mandatory in the output service's helper**, which
  is the caller that forwards client input.
- `POST /api/documents/retrieve` (service or case-scoped user) `{doc_ids: [str], query, top_k?, mode?: embedding|keyword}`
  → `{results: [{doc_id, chunks: [{ordinal, text, score, char_start, char_end}], reason}], query_embedded, mode}`
  — the most relevant indexed chunks per document for the query. A run calls it only for the
  hybrid passage ranking (`rag_mode: embedding` with an embedding model set up, ADR-0049 §4), in
  `embedding` mode with `top_k` 50; a hit with no character span ranks nothing. Fail-open: a
  document with no chunks (or an unembeddable query) returns an empty `chunks` list and the
  caller ranks that document by the built-in ranking alone. No run falls back to the document's
  first part.
- `POST /api/documents/{id}/reindex` (`docs:manage`) → `{document_id, chunks, mode, indexed, embedded}` —
  (re)chunk + embed a document on demand (idempotent), for documents uploaded before the
  embedding ranking was enabled or after an embedding-config change. 409 `no_text` if the
  document has no extract.
- `DELETE /api/documents/{id}` → 204 (cascades to tags and retrieval chunks)
- `POST /api/documents/{id}/tags` `{doctype_code, period_label?, seq_order?, page_range?}` → `Tag`
- `PATCH /api/documents/{id}/tags/{tag_id}` `{doctype_code?, period_label?, seq_order?, confirmed?: bool}` → `Tag`
  Either route, leaving the document with an `industry_report` tag, takes back a party that was
  inferred for it (`party_id` null, `document.reattributed`); a chosen party is kept (§4 PARTY
  SEGREGATION, ADR-0040).
- `DELETE /api/documents/{id}/tags/{tag_id}` → 204
- `GET /api/cases/{id}/completeness?template_key=<key>` →
  `{required: [doctype_code], present: [doctype_code], missing: [doctype_code],
  unreadable: {doctype_code: [filename]}, can_proceed: true, validity_assessed: bool,
  warnings: [ReadinessWarning]}`. `present` is every doctype tagged on a `ready` document;
  `unreadable` lists the REQUIRED types held only by `no_text` documents (ADR-0034).
  **`warnings` are document validity (ADR-0041) and never block**: an expired required document
  still counts as present, and nothing here feeds `missing` or `can_proceed`, so the memo can
  still be drafted. They cover every tagged non-quarantined document, required or not, and do not
  depend on `template_key`. `validity_assessed` is false only when the master could not be read
  (then `warnings` is exactly one `validity_unassessed`); "no rules published" is assessed, with
  `warnings: []`. **A published read the service cannot parse is the same outage, never "no
  rule"**: a body that is not a list (`null` included), or a list holding any row
  `Rule.from_payload` cannot parse (an unknown unit or basis, a length out of range, a field of
  the wrong type, no doctype, no object), makes every tag `unassessed` and `validity_assessed`
  false, a well-formed rule beside it included, and logs the first such row's doctype code and
  version once per read ("the published document validity rule <code> v<version> cannot be
  parsed, so the document validity master is read as one that could not be read"). Grouping: tags are deduplicated by `(party_id, sha256, doctype_code,
  period_label trimmed and lower-cased)`, grouped by `(party_id, doctype_code)`, and an
  `industry_report` tag also by the report its label names (the label without its period and
  the library's trailing `-<6 hex>`; a label that names only a period is a group of its own,
  so a report on another industry is never "newer"). An expired or expiring-soon tag is
  `superseded` when its group holds a `ready` document on other bytes whose `valid_until` is
  later and that was NOT dated from its receipt as a fallback (`validity.fallback` false: a
  missing or unreadable label says when a file arrived, not what period it covers), and
  `superseded_by` names the latest of those. Every expired tag is raised; an
  expiring-soon one only when not superseded. Order: expired, then expiring soon, then
  superseded expired; within each by `valid_until`, `filename`, `tag_id`. `severity` is the
  constant `"warning"`: nothing reads it to block. `text` is printed verbatim by the SPA:

  | `code` | when | `text` |
  |---|---|---|
  | `document_expired` | not superseded | `{filename} ({doctype name}) expired on {31 December 2025}. {basis}. Obtain a current one if the credit policy needs it: this one stays on the file, and the memo is not blocked.` |
  | `document_expired` | superseded | `{filename} ({doctype name}) expired on {date}; a newer one is on the file, {newer filename}, valid until {date}.` (or `…, which itself expired on {date}.`) ` The memo is not blocked.` |
  | `document_expiring_soon` | `days_left` ≥ 2 / 1 / 0 | `{filename} ({doctype name}) expires on {date}, in {n} days. {basis}.` / `…, in 1 day. {basis}.` / `{filename} ({doctype name}) expires today, {date}. {basis}.` |
  | `validity_unassessed` | the master could not be read | `Document validity could not be checked: the document validity master could not be read. No document is reported as expired, which does not mean none has.` |

  "Expiring soon" is `0 <= days_left <= CAM_DOCUMENT_VALIDITY_WARNING_DAYS` (default 30; a
  negative value is read as 0).

- `PATCH /api/cases/{id}/status` (service only) `{status}` — lifecycle notifications:
  orchestration sets `generating` (run started) / `drafted` (CAM handed off) / `open`
  (run failed outright); output sets `finalised`. Advisory UI state, fail-open callers.
- `POST /api/cases/{id}/documents/retrieved` (**service identity only**; the gateway refuses a
  user token on this path too) — a public filing the retrieval service fetched under a
  permission receipt (§9, ADR-0039), filed into the case. Multipart: exactly ONE `file`, and a
  form field `meta`, a JSON object:
  ```
  {party_id?: str, doctype_code?: str (≤64), period_label?: str (≤64),
   source_url: str (http(s) with a host, ≤2048),   # where the file was fetched from
   lookup_id: str (1–64), kind: str (^[a-z][a-z0-9_]{0,63}$),
   licence_notes?: [str] (≤12, each ≤600 after whitespace is collapsed; blanks dropped)}
  ```
  Keys outside these are ignored rather than refused, because the filing is the last step of a
  lookup that has already fetched the file. `kind` is checked for shape and NOT against the
  retrieval service's list: a kind added there must not be refused here until both ship. A
  blank `party_id`, `doctype_code` or `period_label` reads as absent. A `meta` that is not a
  JSON object, or fails any rule above, is a
  `422` naming each field, before anything is stored; a `party_id` from another transaction is
  a `422`; an unknown case is a `404`. **Before all of those, the master switch for documents
  from the internet** (ADR-0042, §9): this service reads it itself, through
  `GET /api/masters/settings/internet-documents` (3-second timeout, one read answering for 10
  seconds, `document/resolver.fetch_internet_documents_enabled`), whatever the retrieval
  service read, and refuses with `409 internet_documents_off` while it is off ("Fetching
  documents from the internet is switched off, so nothing fetched from it is filed into a
  case. A business admin can switch it on under Masters > Settings.") and while it cannot be
  read ("Whether fetching documents from the internet is switched on could not be read, so
  nothing fetched from it is filed into a case."). Its `details` say which read refused it:
  `{switch: "off"}` or `{switch: "unreadable"}`. Nothing is stored. The retrieval service
  reads this refusal as the switch, never as `fetch_failed` or `filing_refused`, and by that
  read (§9).

  The SAME VAF pipeline as an upload, with nothing waived — a file the platform fetched came
  from a website nobody here controls — except the size limit, which is
  `CAM_RETRIEVAL_MAX_DOCUMENT_MB` (60) rather than the upload's 25: the fetcher's ceiling, and
  the two must agree or a file it accepted is quarantined here for its size alone. The
  document gets `origin: "retrieved"` and the audit action `document.retrieved`, whose detail
  carries `source_url`, `lookup_id` and `kind`, and `licence_notes` when there are any (an
  industry report's licence clauses, quoted from its publisher's terms: recorded where "on what
  terms did this reach the file" is answered, never a reason to refuse the filing; ADR-0040).
  `doctype_code` takes the classifier's place
  (one tag, `source: "auto"`, `needs_review: false`, `confidence: null`, `tag.auto_applied`
  method `retrieval`) — but only when the bank has PUBLISHED that doctype: an unpublished code
  is not applied, the classifier tags the file as it would an upload, and the event records
  `doctype_not_published`. An unreadable published list enforces nothing.
  **`kind: "industry_report"` has no party, ever** (ADR-0040): the document is filed with
  `party_id` null whatever `meta` says, and the classifier's party match is not applied, so
  the report reaches every obligor's blocks of a per-entity section. Any other kind with a
  blank `party_id` is still attributed from the classifier's unambiguous match, as an upload
  is, unless the document's type is `industry_report` (§4, PARTY SEGREGATION).
  → `201 Document`, or `201 Document` with status `quarantined`, exactly as an upload.

```
Case     = {id, borrower_name, segment, relationship, industry_code,
            exposure_countries: [code],        # the ONLY country field, primary first
            group_proposal: bool, products: [code],
            structured_transaction: bool,
            has_guarantor: bool, guarantor_count: int, guarantors: [name],
            has_insurance: bool, insurer_count: int, insurers: [name],
            repayment_support_dependent: bool,
            status: "open"|"generating"|"drafted"|"finalised",
            created_by, created_at, borrowers: [Borrower]}
Party    = {id, case_id, name, kind: "borrower"|"guarantor"|"insurer",
            is_primary: bool, created_at}          # Borrower = a Party of kind 'borrower'
Document = {id, case_id, party_id: str|null, filename, content_type, size_bytes, sha256, status:
            "quarantined"|"ready"|"no_text", quarantine_reason: str|null,
            origin: "upload"|"chat"|"repository"|"retrieved",
            duplicate_of: doc_id|null, extraction: "ok"|"empty"|"unsupported"|"ocr",
            uploaded_by, uploaded_at, tags: [Tag],
            page_map: [{n: int, label: str, char_start: int}],
            text_chars: int|null,                  # the stored extract's length
            extract_cuts: [ExtractCut],            # every cut made at intake
            empty_pages: [{page: int, reason: "no_text_layer"|"low_text"|"ocr_failed"|"extract_failed"}],
            extract_sha256: str|null,              # sha256 of the stored extract, as UTF-8
            no_text_reason: "password"|"parse_error"|"unsupported"|"no_text_layer"|"ocr_failed"|"no_text"|null}
ExtractCut = {kind: "chars", kept, total: int|null, last_page: int|null}    # the intake cap
           | {kind: "rows", sheet, kept, total: int|null}  # CAM_XLSX_MAX_ROWS_PER_SHEET
           | {kind: "rows_old", kept: 200, total: null} # stored before this build
           | {kind: "formulas_uncomputed", sheet, cells}  # formula cells read as formulas
           | {kind: "decode", replaced}                   # characters a text file could not decode
# The five extract fields (ADR-0049) are null on a row stored before them until the case
# listing or the text route fills them in. `no_text_reason` is set only when `status` is
# `no_text`. An empty page's reason: `no_text_layer` (no text, OCR off), `low_text` (an image
# with fewer than 100 letters, or a layer of unreadable characters, OCR off), `ocr_failed` (OCR on
# and it returned nothing for the page), `extract_failed` (the page could not be read). A sheet's
# name in `rows` and `formulas_uncomputed` is its title on one plain line (at most 120
# characters), as in `page_map`; the `[sheet: Title]` heading inside the extract keeps the title
# as the file has it. A sheet is read to its cap and one row more, and no further (SEAM-1), so
# the rows past the cap are counted only as the size the file states. A cut sheet's text ends
# with one note: `[sheet Title: the file states 80000 rows; rows after 50000 were not kept]` when
# the file states a size at least the rows read, else `[sheet Title: rows after 50000 were not
# kept]`. A cut's `total` is that stated size, or null (FX2H-6).
# Stored and not served: `party_inferred` (true when party scoring filled `party_id`, false
# when the analyst chose it, null on a row older than the column, read as chosen; §4 PARTY
# SEGREGATION). It is added at startup to a table an earlier build made.
# `page_map` is where the extracted text's pages BEGIN, so a retrieval offset can be
# resolved to a page a reviewer can turn to (ADR-0038). `n` is the real 1-based page
# number and may have gaps: a PDF page whose text layer yields nothing contributed no
# characters and is omitted, because keeping it had one chunk off page 1 citing
# "pp. 1-50" of a mostly-scanned report. `char_start` indexes the STORED (already
# truncated) extract, so a page beyond the extract cap is dropped rather than left
# pointing past the end. `label` is "" for a PDF page and the sheet title, on one plain
# line, for a workbook. Always a list on the wire, [] for a format with no pages at all
# (docx, txt, csv). A page OCR read (CAM_OCR_ENABLED, page by page) is mapped like any
# other; text OCR recovered from a PDF that could not be opened at all keeps [] and
# cites the whole document, which is the truth about it.
Tag      = {id, doctype_code, confidence: float|null, source: "auto"|"user",
            needs_review: bool, period_label: str|null, seq_order: int|null, page_range: str|null,
            validity?: DocumentValidity|null}   # the two reads only; null = no rule, or quarantined
DocumentValidity = {status: "valid"|"expiring_soon"|"expired"|"unassessed",
            valid_until: "YYYY-MM-DD"|null,      # INCLUSIVE: valid through that day
            days_left: int|null,                 # negative once expired
            measured_from: "period_end"|"received"|null,   # what it WAS measured from
            anchor: "YYYY-MM-DD"|null, fallback: bool,     # rule said period_end; label not used
            basis: str,                          # one sentence, printed verbatim
            rule: {doctype_code, doctype_name, valid_for, unit, measured_from,
                   version: int|null}|null}      # null only when unassessed
ReadinessWarning = {code: "document_expired"|"document_expiring_soon"|"validity_unassessed",
            severity: "warning", document_id, tag_id, filename, party_id, doctype_code,
            doctype_name, period_label, page_range, valid_until, days_left,   # all null on
            basis, superseded: bool,                                          # validity_unassessed
            superseded_by: {document_id, filename, period_label, valid_until,
                            status: "valid"|"expiring_soon"|"expired"}|null, text}
```

**Reading a period label** (ADR-0041). Under a `period_end` rule the tag's `period_label` is read
from its START, after digit-free qualifiers (`Audited`, `Annual Report`, `For the year ended`,
`as at`, …). A date names itself (`31 Dec 2024`, `2024-12-31`, `31/12/2024`: numeric dates are
day first; `12/31/2024` is unreadable). A month, quarter, half, `9M 2025` or bare year is taken
at its CALENDAR end. A fiscal period with no date (`FY2024`, `FY-2024`, `FY2024-25`, `Q3 FY25`)
is taken at its calendar end too, 31 December for a fiscal year (of the FIRST year of a split
one), and marked assumed; a sub-period of a split year is the calendar sub-period of its first
year either way round (`Q3 FY2024-25` and `FY2024-25 Q3` → 30 September 2024). A quarter, half
or `9M` takes its year after a space, a hyphen or a spaced dash (`Q1 - 2025` → 31 March 2025). A range is read by its END (`Apr 2025 - Mar 2026` → 31 March 2026); two
consecutive bare years (`2023-2024`) are one split year. Two-digit years pivot at 49/50. A label
that cannot be read, or that names a period ending more than 366 days after today, falls back to
the received date (`Document.uploaded_at`). The arithmetic keeps a PERIOD end that is a month
end a month end (30 June + 6 months = 31 December); a receipt keeps its day, clamped to a
shorter month (28 February + 3 months = 28 May). `basis` is one of:

| case | `basis` |
|---|---|
| a stated date | `Valid for {span} from the end of its period, {31 December 2024}, as its period label states` |
| month, quarter, half, months to date | `Valid for {span} from the end of its period '{text}', {date}` |
| a bare year | `Valid for {span} from the end of its period '{text}', {date}: the label names only a year, so the year's last day is used` |
| a fiscal period with no date | `Valid for {span} from the end of its period '{text}', taken as {date}: the label names a fiscal period but not the date it ends, so the calendar period end is assumed` |
| no label | `Valid for {span} from receipt on {date}: it has no period label, so the date it was received is used` |
| unreadable label | `Valid for {span} from receipt on {date}: its period label '{label}' could not be read as a period, so the date it was received is used` |
| a period over a year ahead | `Valid for {span} from receipt on {date}: its period label '{label}' names a period ending {date}, more than a year from now, so the date it was received is used` |
| a `received` rule | `Valid for {span} from receipt on {date}` |
| the master could not be read (`unassessed`) | `the document validity master could not be read, so whether this document has expired is not known` |

Accepted formats v1: `.pdf .docx .xlsx .csv .txt` · max 25 MB (or doctype `file_constraints`).

### The sector knowledge base (`/api/knowledge`, ADR-0048)

A package of the document service (`services/document/knowledge/`) with three tables of its
own. It holds one running guide per sector and one general guide. The model writes them in its
own words from files and finalised memos a business admin sends in, and from what analysts
changed in a finalised memo's first draft (D-18); the platform screens what the model wrote for
names, identifiers and amounts; the screened notes and the proposal are kept on the upload until
the admin accepts or discards it, and nothing reaches a guide until the admin accepts it (D-11 to
D-14). `knowledge:read` and `knowledge:manage` are in the matrix above.
Every route is a plain `def` with its gate. Every pattern below matches the whole value, so a
value with a final line break is refused.

| Route | Gate | Answer |
|---|---|---|
| `POST /api/knowledge/uploads` | `knowledge:manage` | `202 KnowledgeUpload`; `201` when the virus check refused the file or no text was read |
| `POST /api/knowledge/uploads/from-memo` | `knowledge:manage` | `202 KnowledgeUpload`; `201` for a memo with no text |
| `POST /api/knowledge/uploads/from-edits` | `knowledge:manage` | `202 KnowledgeUpload` |
| `POST /api/knowledge/edits` | service tokens only (`403` for a user) | `202 {outcome: "suggested", upload_id, reference}`; `200 {outcome: "skipped", reason, reference?}` |
| `GET /api/knowledge/uploads?status=` | `knowledge:manage` | `[KnowledgeUpload]`, newest first, at most 500; `status` is a comma-separated list |
| `GET /api/knowledge/uploads/{id}` | `knowledge:manage` | `KnowledgeUploadDetail` |
| `POST /api/knowledge/uploads/{id}/accept` | `knowledge:manage` | `{upload, guide: Guide, version_no, unchanged, removals: [Removal]}` |
| `POST /api/knowledge/uploads/{id}/remerge` | `knowledge:manage` | `202 KnowledgeUpload` |
| `POST /api/knowledge/uploads/{id}/discard` | `knowledge:manage` | `KnowledgeUpload` |
| `GET /api/knowledge/guides` | `knowledge:read` | `{guides: [GuideSummary], sectors_unavailable: bool}` |
| `GET /api/knowledge/guides/{guide_id}` | `knowledge:read` | `Guide` |
| `PUT /api/knowledge/guides/{guide_id}` | `knowledge:manage` | `{guide: Guide, version_no, unchanged, removals: [Removal], listed_names_left_in: [str]}` |
| `GET /api/knowledge/guides/{guide_id}/versions` | `knowledge:read` | `[VersionSummary]`, newest first |
| `GET /api/knowledge/guides/{guide_id}/versions/{version_no}` | `knowledge:read` | `Version` |
| `GET /api/knowledge/guides/{guide_id}/diff?from_version=&to_version=` | `knowledge:read` | `{from_version, to_version, sections: [{code, name, diff}]}` |
| `POST /api/knowledge/guides/{guide_id}/rollback` | `knowledge:manage` | `{guide: Guide, version_no, from_version_no}` |
| `GET /api/knowledge/block?sectors=&industries=` | service tokens only (`403` for a user) | `Block` |

- **`POST /api/knowledge/uploads`**, `multipart/form-data`. `file`: exactly one part with a
  filename, of which only the extension is read (the SPA sends it as `knowledge<ext>`). `kind`:
  `past_proposal`|`sector_study`|`note`|`other`. `scope`: `general`, a published sector code (an
  Industry), or a published industry code (a Sub-industry), which files under the Sub-industry's
  own guide `sub-<code>` (scope `sub_industry`, `sector_code` its Industry's) and is recorded as
  `industry_code` (sector codes are matched first; D-24). A memo or its edits sent without a
  scope take the case's code and file under its Industry's guide, as before. Optional: `product`
  (`^[A-Za-z0-9_ -]{0,64}$`), `country` (`^[A-Z]{2}$`), `year` (1950–2100) and
  `names_to_remove` (one per line, at most 200 names of at most 200 characters). The route
  reads the body itself, in memory, and parses it with the standard library: Starlette's form
  parser would write a file part over 1 MB to a temporary file. The body is refused past
  `CAM_KNOWLEDGE_MAX_UPLOAD_MB` (25) plus 1 MB for the form, and the capability is checked
  before any of it is read. Each check that fails stops the upload, in this order:
  1. the form: `422 invalid_upload` with `details.reason` `not_multipart`, `missing_field` or
     `bad_field` (both with `details.field`), or `too_large`;
  2. the file's type and size, the case upload's own check: `422 invalid_upload`, reason
     `extension_not_allowed`, `empty_file` or `too_large`. No row is made;
  3. the scope: `422 unknown_scope`, or `503 industry_master_unavailable` when the industry
     list cannot be read, and nothing is stored. This read never fails open: a guide filed
     under a guessed sector would feed the wrong memos;
  4. the same bytes in a live upload (`processing`, `ready` or `accepted`):
     `409 duplicate_upload` with `details.reference`. It is checked again in the transaction
     that writes the row, and a partial unique index on the live rows holds it, so the same
     file sent twice at once gets in once;
  5. the AV scan, unchanged, under the neutral name `knowledge<ext>`: a refusal stores a
     `quarantined` row with `failure_code` `malware_signature`, `malware_detected` or
     `av_unavailable` and answers `201`. The scanner's own words are never recorded;
  6. the text, read in memory: a `.docx` with its paragraphs and tables in document order, the
     other types with the readers case extraction shares but 200 rows a sheet, up to
     `CAM_MAX_EXTRACT_CHARS` or 2,000,000 characters, whichever is less (ADR-0049), and no OCR. No
     text: a `failed` row with `no_text`, `201`;
  7. otherwise a `processing` row, `202`, and a background job.

  `product` is screened (below) with this upload's names before it is stored, listed or sent
  to the model. `names_to_remove` is used for this upload's screen and then dropped: like the
  bytes, the extracted text and the filename, it is never stored, logged or put in an event.
- **The background job** runs on a thread of its own (inline under
  `CAM_KNOWLEDGE_RUN_INLINE`), and `stage` goes `received` → `notes` → `merging` → `done`.
  - *Notes.* The text is cut into chunks of at most `CAM_KNOWLEDGE_CHUNK_CHARS` (24000; at
    blank lines first, then single newlines, then whitespace), with one
    `POST /api/genai/knowledge-notes` each (§6). Their notes are joined per field, an exact
    repeat of a line kept once, then screened and stored. The text is dropped before the merge.
    Notes empty in every field fail as `notes_empty`.
  - *Edit notes*, for an `analyst_edits` upload instead: one `POST /api/genai/knowledge-edit-notes`
    (§6) with the changes and the template's sections. A reply with `nothing_to_add: true`, or
    notes empty in every field once screened, fails as `nothing_to_add` at stage `notes`, with no
    notes kept. The changes are dropped before the merge.
  - *Merge.* Against the guide's current version (`base_version_no`), each field with notes,
    the overview included, is merged into the guide's text by `POST /api/genai/knowledge-merge`
    (one field per call), or taken as it is where the guide has no text for it. Every field the
    merge wrote is then normalised and screened again, all of them in one `screen_content` call,
    so a name learnt in one field goes from the others; each removal names its own field
    (`_overview` or the section code). The result is the `proposal`, the whole guide as it would
    read, and the upload is `ready`.
  - Every write of the job is conditional on the row still being `processing`, so a discard
    wins. At startup every `processing` row fails as `interrupted`: its text was in memory.
  - `failure_code` is one of `no_text`, `notes_empty`, `model_error`, `model_reply_unusable` (a
    reply without `parse_ok: true`), `template_unavailable`, `template_too_large` (more than 100
    sections), `interrupted` (also any error the job does not expect), `nothing_to_add` (analysts'
    edits only), `malware_signature`, `malware_detected` and `av_unavailable`. `failure_detail`
    holds numbers and codes only: for
    `model_error`, `{http_status, error_code, upstream}`, where `upstream` is genai's
    `{reason, status, code, attempts, request_id}` checked again by `upstream_fields`. A call
    genai refused as too long (`413 prompt_too_long`, §6) is `model_error` with `error_code:
    "prompt_too_long"`; the SPA words it as too long for the model, not as an outage (SEAM-6,
    ADR-0048 §10).
- **`POST /api/knowledge/uploads/from-memo`** `{cam_id, scope?, names_to_remove?}`. `cam_id` must
  match `^[A-Za-z0-9-]{1,64}$` (else `422 invalid_upload`, `bad_field`, `field: cam_id`, "Give the
  memo's id: letters, digits and hyphens, at most 64."; the route takes the id alone, and the SPA
  reads it out of a pasted link). `names_to_remove` is at most 200 names of at most 200
  characters (else `422 invalid_upload`, `bad_field`, `field: names_to_remove`). The memo is read
  through `GET /api/cams/{cam_id}` (§7) with a service token, which that route admits through
  `audit:read`. A `404` stays a `404`, any other failure is `503 memo_unavailable`, and a memo
  whose `status` is not `final` is `409 memo_not_final`. Its text is its sections in order
  (`# <part>` at each new part, then `## <name>` and the content), without the generated
  `_gaps`, `_deviations` and `_sources` and without the title, which carries the borrower's name.
  Every party name on its case, and the case's `borrower_name`, join the names to remove. The
  scope is the one given, else the sector of the case's industry, else `422 unknown_scope`. A
  live upload of the same memo or the same text is `409 duplicate_upload`. The row has `kind` and
  `source` `finalised_memo`, `extension` `""`, `size_bytes` and `sha256` of the UTF-8 text, and
  `source_cam_id`; the rest is step 7 above. The memo itself is not copied.
- **`POST /api/knowledge/uploads/from-edits`** `{cam_id, scope?, names_to_remove?}`: what analysts
  changed in a finalised memo's first draft (ADR-0048 §5b), read at an admin's request, for a memo
  finalised earlier or to read a memo's edits again. It works whatever `CAM_KNOWLEDGE_EDITS_AUTO`
  says. The checks, in order; a refusal stores nothing and emits no event:
  1. `cam_id` as for from-memo (`422 invalid_upload`, `bad_field`, `field: cam_id`);
  2. `409 knowledge_off` while `CAM_KNOWLEDGE_BLOCK_ENABLED` is false ("The knowledge base is
     switched off, so the edits were not read.");
  3. `names_to_remove` as for from-memo (`422 invalid_upload`, `field: names_to_remove`);
  4. the edits, read through `GET /api/cams/{cam_id}/edits` (§7) with a service token: a `404` is
     `404 not_found` ("memo not found"), a `409` is `409 memo_not_final` ("Only the edits to a
     finalised memo can be added."), and any other failure is `503 memo_unavailable`;
  5. the plan: no section changed enough is `409 no_edits` `{sections_total}`; fewer changed words
     than `CAM_KNOWLEDGE_EDITS_MIN_WORDS` is `409 edits_below_threshold` `{words_changed,
     sections_changed, threshold_words}`;
  6. the scope: the one given (`422 unknown_scope`, or `503 industry_master_unavailable`), else
     the sector of the case's industry, else the general guide when the case has no industry or
     no published sector holds it; an industry list that cannot be read is `503
     industry_master_unavailable`;
  7. `409 duplicate_upload` `{reference}` while an `analyst_edits` upload of the same memo, or
     the same sha256, is live; after a discard or a failure the edits can be added again;
  8. otherwise a `processing` row, `202`, and a background job.

  The plan (`knowledge/edits.py`) compares each section's first draft, its earliest version
  written by the model, with its signed text, word by word: a change of case, spacing or
  punctuation is no change, and a change of figures alone is none either. A section counts with
  3 changed words or more; fixed-format sections and the generated sections are not read, and
  only the first 60,000 characters of each side are compared. Each change keeps 12 unchanged
  words on each side, each side is cut to at most 1200 characters, and at most 8 changes per
  section and 16 sections (the most changed, in memo order) are sent, within
  `CAM_KNOWLEDGE_CHUNK_CHARS` in all. Every party on the case and its `borrower_name` join the
  names to remove. The changes live only in the job's arguments. The row has `kind` and
  `source` `analyst_edits`, `chunks` 1, `chars` the characters sent, `size_bytes` and `sha256`
  of what was sent (the hash prefixed so it never equals a file's or a memo's), `extension`
  `""`, `source_cam_id`, `edit_summary` with `trigger: "admin"`, and `created_by` the admin. A
  memo's own upload (from-memo) and its edits upload are one each, and both can be live. The two
  settings are read when a service starts: `CAM_KNOWLEDGE_EDITS_MIN_WORDS` (40; 1 to 5000, a
  value outside it stops the service) is the threshold on both paths, and
  `CAM_KNOWLEDGE_EDITS_AUTO` (true) turns the offer at finalise off and leaves this route as it
  is.
- **`POST /api/knowledge/edits`** `{cam_id}` (service tokens only): the output service's notice
  that a memo was finalised. It makes at most one suggestion per memo, whatever became of an
  earlier one. `422 invalid_upload` for a bad id. With `CAM_KNOWLEDGE_BLOCK_ENABLED` or
  `CAM_KNOWLEDGE_EDITS_AUTO` false it answers `200 {outcome: "skipped", reason: "off"}` and
  records nothing. Otherwise any earlier `analyst_edits` upload of this memo, in any status,
  skips it as `duplicate`; then the edits are read, planned and filed as for from-edits, with the
  case's names only and the default scope. Each step that stops it answers `200 {outcome:
  "skipped", reason}` and emits one `settings.knowledge_edits_skipped`, with reason `duplicate`
  (the answer carries `reference`), `memo_unavailable`, `memo_not_final`, `no_edits`,
  `below_threshold` or `industry_master_unavailable`. A suggestion answers `202 {outcome:
  "suggested", upload_id, reference}`, with `edit_summary.trigger` `"finalise"` and `created_by`
  the calling service (`svc:output`).
- **Review.** `KnowledgeUploadDetail` is the summary (which carries `notes_available`) plus
  `{current_version_no, guide_changed, sections: [{code, name, before, after, changed, diff}],
  removals: [Removal], removal_counts: {name, identifier, figure}}`. `before` is the guide at
  `base_version_no`, `after` the proposal and `diff` a unified diff from `version N` to
  `proposal`. The overview comes first, then the sections in the guide's order; a section with
  no text on either side is left out. `guide_changed` is `current_version_no != base_version_no`. `removals` and
  `removal_counts` are what the screen removed from THIS upload, its notes' records and then its
  merge's, and never a placeholder the guide already held. While there is no proposal (before
  the merge has finished, and once the upload is accepted or discarded) `sections` and
  `removals` are empty.
  - **accept** `{content?: {overview, sections}, note?}`. `409 not_ready` unless the upload is
    `ready`. `409 guide_changed` `{base_version_no, current_version_no}` when the guide moved on,
    and when two accepts race for one version number. `422 unknown_section` `{codes}` for a
    section in neither the guide nor the template. An edited `content` is normalised, and only
    the fields whose text differs from the proposal's are screened again, together in one
    `screen_content` call; the other fields are saved exactly as the proposal holds them. That is
    what is saved, and the changed fields' records are the answer's `removals`. An accept with no
    `content`, or with content equal to the proposal, screens nothing and answers `removals: []`.
    It writes version current+1 (`source`
    `upload`, `finalised_memo` or `analyst_edits`, after the upload's source; `upload_refs` the
    previous ones plus this reference), unless
    the content's sha256 equals the current version's: then nothing is written, `unchanged` is
    `true` and `version_no` is the current one. Either way the upload is `accepted`, and its
    notes and proposal are cleared.
  - **remerge**: for an upload that is `ready`, or `failed` with its notes kept; else
    `409 not_remergeable`, and `409 duplicate_upload` when the same file is live again under
    another upload. It clears the proposal and runs the merge again against the current version.
  - **discard** `{note?}`: in any status but `accepted` and `discarded` (`409 not_discardable`,
    "This upload was already accepted or discarded.", `details: {reason: "decided", status}`;
    when the upload's status moves twice while the discard is tried, the same code with "This
    upload changed while it was being discarded. Reload it and try again." and `details: {reason:
    "changed"}`). It clears the notes and the proposal. The SPA says "This upload was already
    accepted." or "... discarded." by `details.status`, and the race's own sentence for `changed`.
  - Every `note` is at most 2000 characters, and is screened before it is stored or put in an
    event.
- **Guides.** A guide's id is `general`, `sector-<sector_code>` (an Industry guide) or
  `sub-<industry_code>` (a Sub-industry guide, D-24).
  - The list holds the general guide, each published sector's guide in code order with the
    stored guides of its Sub-industries after it, then any stored guide whose sector is no longer
    published. A Sub-industry's guide is listed once something is filed under it. A guide with no version shows `version_no`
    0. When the industry list cannot be read, the list holds the general guide and the stored
    ones, with `sectors_unavailable: true`.
  - `GET` of a guide with no version yet, the general guide or a published sector's, answers
    `version_no` 0, empty content and the template's sections; any other id is `404`, and a
    sector with no stored guide is `503 industry_master_unavailable` while the industry list
    cannot be read. On a read its message is "The industry list could not be read. Try again
    later."; a route that would have saved says "The industry list could not be read, so nothing
    was saved. Try again later."
  - **PUT** `{content, note?, base_version_no, names_to_remove?}`. `409 guide_changed` unless
    `base_version_no` is the current version. A guide's first write needs its sector published
    (`422 unknown_scope`, `503 industry_master_unavailable`). `503 template_unavailable` when the
    template cannot be read, and `422 unknown_section`. `names_to_remove` is at most 200 names of
    at most 200 characters (else `422 invalid_upload`, `bad_field`, `field: names_to_remove`). The
    SPA sends every field; only the fields whose normalised text differs from version
    `base_version_no` are screened, together in one `screen_content` call with the names given.
    A field the edit did not change is stored exactly as it was, even when it holds a name listed
    now (D-17), and `removals` covers the changed fields only. `listed_names_left_in` lists each
    field the save left as it was (its text equal to version `base_version_no`'s) that still holds
    one of `names_to_remove`, as `_overview` or a section code, in the guide's order. The names are
    matched as the screen matches listed names (ignoring case, a hyphen matching a space or
    nothing, and a suffixed name's stem of two words or more too), and nothing in those fields is
    changed; it is `[]` when no names were listed. The content is saved with `source:
    "manual_edit"`; an unchanged sha256 writes nothing and answers `unchanged: true`.
  - **rollback** `{version_no, note?, base_version_no}` copies that version's content into a new
    version with `source: "rollback"` and its `upload_refs`. `404` for an unknown guide or
    version, `409 guide_changed`, `503 template_unavailable`. History is never rewritten.
  - **diff**: `to_version` defaults to the current version and `from_version` to the one before;
    version 0 is the empty guide; only changed fields are listed; a version outside 0 to the
    current one is `404`.
  - A new version's `sections_meta` is the template's sections in order, then any section of an
    earlier version that still has text but has left the template, under its old name. The
    template is `CAM_KNOWLEDGE_TEMPLATE_KEY`, else the first published template by key.
- **The screen** (`knowledge/screen.py`, pure; ADR-0048 §3 has the rules and their examples)
  runs on the joined notes, on everything a merge wrote, on the fields an admin's edit changed
  (at accept and in a PUT), on `product` and on every note. It is a backstop, not a complete list
  (D-17). It replaces with `[name removed]`, `[identifier removed]` or `[figure removed]`:
  - the listed names (this upload's `names_to_remove`, and for a memo its case's parties),
    ignoring case, a hyphen matching a space or nothing and either apostrophe; every party and
    borrower name on the platform, a one-word name only in its own capitalisation or in
    capitals. A name under four characters is skipped, except a listed or learnt one of two or
    three capital letters, which matches only as that whole word;
  - up to seven capitalised words, numbers or a place in brackets before one or two legal
    suffixes, in two tiers. An unambiguous legal form (`LLC`, `Ltd`, `PJSC`, `Pvt. Ltd.`, `HUF`,
    `A/S`, `Sdn.Bhd.`, `(Pty) Ltd` and the rest of `LEGAL_SUFFIXES`) makes any such words a name,
    unless they are only articles, role or opening words, or a kind of company: up to four
    places, institutions, free zones, legal-structure descriptors (the acronyms for a kind of
    company, such as `SPV`, `JV`, `NBFC` and `SOC`, among them) or "<X>-listed" words, then only
    the words of a legal form ("a UAE LLC", "a Mainland LLC", "an ADGM Ltd company", "an SPV
    LLC"). A suffix in `_WEAK_SUFFIXES`, also an everyday word or a short abbreviation (`Group`,
    `Company`, `Holdings`, `Trust`, `Est.`, `Sons`, `SE`, `KG`, `OPC`, and the 42 firm endings
    such as `Exports`, `Steels` and `Logistics`), needs a distinctive word before it: one in no
    list of the vocabulary, no period and no finance acronym. A place and words of the vocabulary
    are no name before it ("the Mumbai Port Trust", "Sohar Example Company"). With `&` or `and`
    straight before it and a capitalised word that is no suffix after it, it is a heading
    ("Borrower Profile & Group Structure", "Northwind & Co. Chartered Accountants"). "and" joins a
    name only before `Sons`, `Partners`, `Associates`, `Company` and the like, or between two
    distinctive words. A suffix counts as written, in capitals, as `Plc` or `Llc`, and in lower
    case for 13 common abbreviations (`llc`, `ltd`, `pvt` ...); a word suffix in lower case is
    none, and so is the capitals spelling of a mixed-case form that is an acronym of the
    vocabulary (`SPA`, `BHD`, `APS`, `INVIT`: "Signed SPA" stays). `&`, `+`, `of`,
    `for` and the like may stand between words, a comma before most suffixes, and a word with one
    full stop when the name goes on ("Contoso Inds. Ltd."). A name may run onto the next line of
    a paragraph, but not out of a markdown heading line or into one, and not past a full stop
    that ends a sentence, or that ends a line after a word that is no suffix word, firm prefix,
    honorific, initial or `NAME_ABBREVIATIONS` entry;
  - a firm named by `M/s` or `Messrs`, and a company named by `PT`, `CV` or `UD` before two
    distinctive words, or a distinctive word and a place;
  - an honorific and up to six capitalised words or initials after it, with the connectors of
    the markets between them (`bin`, `binti`, `bte`, `a/l`, `a/p`, `anak`, `s/o` ...), in two
    tiers: an unambiguous one (`Mr`, `Smt.`, `Sheikh`, `Dato'`, `Bapak`, `Janab`, `S/o` ...) takes
    the words after it, a business or place word at the end included unless a title or another
    capitalised word follows; an ambiguous one (`Capt`, `Prof`, `CA`, `Lord`, `Major`, `Mirza`,
    `Chief`, `Late`, and `MR`, `MS`, `DR` in capitals ...) only two or more whose first two are no
    business, role, title or place word, and no word of the vocabulary at all in a capitals line
    or after an honorific that is itself an everyday word. After `Dr` and `Haj` a short list of
    words ends the name ("Dr Balance", "Haj Pilgrims"). An honorific that opens a listed place of
    several words, such as a road named after a ruler, names that place;
  - a short name defined straight after a name: in round or square brackets, quoted or not,
    after "hereinafter (referred to as)", or each quoted term of an "or" list; or, without
    brackets, two to six capitals after ", referred to as", ", hereinafter", ", known as" or ",
    called", before "for short", or between dashes. It goes even when it is a finance acronym, a
    period or an everyday word; a place, an institution, a currency or a rating grade in brackets
    is none;
  - every later mention of a name it removed, in that field and, for `screen_content`, in every
    field screened with it. It learns only from what it removed, in title case when the name was
    in capitals, never a company's everyday, business, sector or place word, a period or an
    acronym of the vocabulary, and at most eight words. A name led by a place teaches its first
    distinctive word, never the place alone, and a head made only of a place and words of the
    vocabulary is never learnt. A surname is
    learnt only when it is no word of the vocabulary. A defined short name that is a period, a
    finance acronym or an everyday word is learnt for its own field only;
  - identifiers: emails (the log redactor's pattern), IBANs (from a country of the IBAN registry
    and at its length, or any after the word "IBAN"), UAE Emirates IDs, the log redactor's other
    patterns (a bearer token only when it has a digit, a sign, an inner capital or twenty
    letters; a card or Aadhaar shape unless it is all years or all round hundreds), and runs of
    eight digits or more unless a tariff word stands before them; with no cue, the distinctive
    shapes (GSTIN, CIN, Udyam, Aadhaar in groups, MyKad, CNIC, NPWP, SSN, UEN, NRIC, NINO, HKID,
    KRA PIN, Ghana card, an LEI or ISIN whose check digits hold, a UPI handle of a known app) and
    phone numbers (international, a national number with its leading 0, an Indian mobile, a North
    American number; two in a row both go, since the scan reads on from the end of the span a rule
    keeps and a national number's head stops before the next number's area code); after an
    identifier's cue word, the next value of letters and digits with at least four digits (eight
    after an account or card word), and after a phone cue each run of 7 to 15 digits. A year, a
    period, a date, a notification's number and a rate stay, and so do standards, HS codes and
    section, rule and form numbers;
  - a currency sign (every Unicode one; `US$`, `S$`, `HK$` and the like whole), code or word
    next to a number, either way round, with or without a space; a short code (`SR`, `KD`, `BD`,
    `QR`, `RO`, `RM`, `TL`, `LE`, `Re`, `RS`) only with a grouped number, a decimal or a scale
    word, and `PHP` or `IRR` only with a grouped number or a scale word; the scale words of the
    markets' languages ("milyon", "juta", "miliar", "tỷ", "Mrd."), also as a header's unit; a
    code, a unit, then the number; chained scales; negative, bracketed or ranged amounts; an
    amount in words with its currency word before or after it; and a currency table header with
    the figure on its line, or with each number cell after it in a table row, the header and the
    bars kept.

  Percentages and multiples such as `1.25x` are kept, and a number with `%`, "per cent",
  "percent" or "pc" after it stays whatever currency stands before it. The first pass runs every
  rule and pattern once; a later pass runs the newly learnt names and the patterns in 300
  characters around each new placeholder that touches a word, at most 16 passes, a window
  reading its line's capitals and heading from the whole text. `screen_content` repeats a
  learning round over every field until nothing new is learnt, and screens an earlier field
  again when a later one taught a name. Each removal's offsets point at its placeholder in the
  screened text, and screening screened text finds nothing. The public names are unchanged:
  `PLACEHOLDERS`, `KINDS`, `OVERVIEW`, `LEGAL_SUFFIXES`, `ARTICLES`, `COMMA_SUFFIXES`, `NameIndex`
  (`NameIndex(listed, known, learnt=())`, `add`, `find`, a word trie inside), `screen_text` and
  `screen_content`. `_PATTERNS` stays a list of `(priority, kind, matcher)`, each matcher's
  `finditer(text, pos, endpos)` yielding objects with `.start()` and `.end()`: a compiled
  pattern, or a wrapper that applies a rule to each match or skips a text without the literal
  the pattern needs. The words it measures against are in `common_words.py`, which joins those of
  the bank's markets from `market_words.py`; the screen reads them only through `common_words.py`
  (`PLACES`, `PLACE_PHRASES`, `INSTITUTIONS`, `DESCRIPTORS`, `BUSINESS`, `GENERAL`, `ACRONYMS`,
  `NAME_ABBREVIATIONS`). The log redactor (`common/logredact.py`) and what it does to log lines
  are unchanged.
- **The block** that a run freezes (§5). `sectors` holds 0 to 20 codes of `^[a-z0-9_]{1,64}$`,
  duplicates dropped, keeping the first; a bad code or more than 20 is `422 validation_error`.
  The general guide always comes first, then each sector asked for, in that order. The text is
  canonical, so the same guides always give the same bytes: `# General guide`,
  `# Industry guide: <name>` or `# Sub-industry guide: <name>` (D-24), then `## Overview` and ``## <name> (`<code>`)`` for each field with
  text, in `sections_meta` order (any other field after, by code). Each field is normalised
  (`\r\n` and `\r` become `\n`, trailing spaces and the blank lines at either end go), and all
  are joined by a blank line, with no trailing newline and no version number. A guide with no
  text is left out and listed in `skipped`. Nothing is screened again here, and there is no size
  cap (D-15).
- **Events.** All nine are `settings.*`, so the audit service files them under configuration
  (§8). None carries `case_id`, `run_id` or `cam_id` (a memo's id is `source_cam_id` in the
  received event's detail and in the skip event), and none carries a filename, the names to
  remove, the file's text, a memo's edits, the notes or the proposal; an admin's `note` is
  screened before it is put in an event. The background job's events are written as
  `svc:document`.

  | Action | Entity (label) | Detail |
  |---|---|---|
  | `settings.knowledge_upload_received` | `knowledge_upload` (its reference) | `reference, kind, source, scope, sector_code, industry_code, guide_id, guide_name, sha256, size_bytes, extension, chars, chunks, names_listed` (a count), `source_cam_id`; for `analyst_edits` only, also `trigger, sections_changed, words_changed, changes_sent, changes_dropped` |
  | `settings.knowledge_upload_quarantined` | `knowledge_upload` | `reference, sha256, size_bytes, extension, failure_code` |
  | `settings.knowledge_upload_failed` | `knowledge_upload` | `reference, stage, failure_code, failure_detail, source, notes_available` (whether the screened notes are kept; `false` for `no_text` at receipt) |
  | `settings.knowledge_upload_ready` | `knowledge_upload` | `reference, guide_id, guide_name, base_version_no, sections_changed` (codes), `removal_counts, notes_calls, merge_calls` |
  | `settings.knowledge_upload_accepted` | `knowledge_upload` | `reference, guide_id, guide_name, version_no, base_version_no, sha256, unchanged, edited, removal_counts` |
  | `settings.knowledge_upload_discarded` | `knowledge_upload` | `reference, previous_status, failure_code` (the code the upload had stopped on, `""` if none), `note` |
  | `settings.knowledge_guide_edited` | `knowledge_guide` (the guide's name) | `guide_id, version_no, base_version_no, sha256, unchanged, removal_counts, note` |
  | `settings.knowledge_guide_rolled_back` | `knowledge_guide` | `guide_id, version_no, from_version_no, base_version_no, sha256, note` |
  | `settings.knowledge_edits_skipped` | `cam` (the memo's id, no label) | `source_cam_id, trigger: "finalise", reason`, and by reason: `sections_changed, words_changed, threshold_words` (`below_threshold`), `sections_total` (`no_edits`), `reference` (`duplicate`), `http_status` (`memo_unavailable`; `knowledge_unavailable`, null when the knowledge side was not reached) |

  `settings.knowledge_edits_skipped` says why a finalised memo made no suggestion. The document
  service emits it for the reasons `below_threshold`, `no_edits`, `duplicate`,
  `memo_unavailable`, `memo_not_final` and `industry_master_unavailable` (and never for `off`);
  the output service emits it, as itself, with reason `knowledge_unavailable` when its notice
  raised, could not reach the knowledge side or was answered 4xx or 5xx.

```
KnowledgeUpload = {id, reference: "KB-0007",
     kind: "past_proposal"|"sector_study"|"note"|"other"|"finalised_memo"|"analyst_edits",
     source: "upload"|"finalised_memo"|"analyst_edits",
     scope: "general"|"sector"|"sub_industry", sector_code, industry_code, guide_id, guide_name,
     product, country, year: int|null,
     status: "processing"|"ready"|"accepted"|"discarded"|"failed"|"quarantined",
     stage: "received"|"notes"|"merging"|"done", failure_code, failure_detail: {},
     sha256, size_bytes, extension, chunks, chars,      # counts, never the text
     base_version_no: int|null, accepted_version_no: int|null, source_cam_id,
     created_by, created_at, updated_at, decided_by, decided_at, decision_note,
     notes_available: bool,                             # its screened notes are kept
     edit_summary: EditSummary | {}}                    # {} for every other source
EditSummary    = {trigger: "finalise"|"admin", sections_total, sections_changed, sections_sent,
                  words_changed, changes_sent, changes_dropped}   # numbers, never the changes
# The table made before analyst_edits gains the edit_summary column at startup.
GuideSummary   = {guide_id, scope, sector_code, name, version_no, chars, est_tokens, updated_at}
Guide          = {guide_id, scope, sector_code, name, version_no,
                  content: {overview: str, sections: {code: str}},
                  sections_meta: [{code, name}], upload_refs: [reference],
                  chars, est_tokens, updated_at, updated_by}
VersionSummary = {version_no,
                  source: "upload"|"finalised_memo"|"analyst_edits"|"manual_edit"|"rollback",
                  change_note, upload_refs, sha256, chars, est_tokens, created_by, created_at}
Version        = VersionSummary + {guide_id, content, sections_meta, template_key,
                  template_version, upload_id, removals: [Removal], base_version_no}
Removal        = {kind: "name"|"identifier"|"figure", field, start, end}  # field: a code or "_overview"
Block          = {text, sha256,          # of text; the empty block carries the hash of ""
                  chars, est_tokens,     # len(text), common.tokens.heuristic_count(text)
                  guides: [{guide_id, scope, sector_code, name, version_no}],
                  skipped: [{guide_id, reason: "empty"}]}
# scope is "general", "sector" (an Industry guide, `# Industry guide: <name>` in the text) or
# "sub_industry" (a Sub-industry guide, `# Sub-industry guide: <name>`, whose sector_code is its
# Industry's); D-24. The block holds the general guide, each sector asked for, then each
# Sub-industry asked for in `industries`, at most 20 codes in each list.
# A version is never updated or deleted. Its chars and est_tokens are of the guide rendered
# alone, its sha256 is over its normalised content, and its removals are what the screen
# removed at that write (none for a rollback, or an accept with no edit).
```

---

## 4. tagging (`/api/tagging`) — internal (service tokens; admins may call for testing)

- `POST /api/tagging/classify` (**a service token OR `masters:settings`**) — the document
  service calls it on every upload; a business administrator may also call it by hand to
  check that a change to the doctype masters tags a sample file as intended. Everyone
  else gets 403. `{filename, text, parties?: [{id, name, kind}]}` →
  `{candidates: [{doctype_code, confidence: 0..1}], threshold, llm_consulted: bool, mode,
    best: {doctype_code, confidence, needs_review, method: "keyword"|"llm", rationale?},
    party: {best: {party_id, name, kind, score, confidence, rationale}|null,
            candidates: [...], ambiguous: [name]}}`
  Classification is AI-based, governed by master setting `tagging_mode`:
  * `ai_first` (default) — LLM classification via `POST /api/genai/classify`
    `{filename, text, doctypes}` → `{code|null, confidence, rationale, model, usage}` is
    PRIMARY; the keyword scorer corroborates (LLM/keyword disagreement ⇒
    `needs_review: true`). LLM unavailable or abstaining ⇒ keyword result stands.
  * `keyword_first` — explainable scorer first; LLM consulted only when it finds nothing
    or only a below-threshold guess.
  * `keyword_only` — the model is never consulted.
  The model must pick from the catalogue or abstain (invented codes ⇒ null); all LLM
  calls are fail-open — intake never blocks on them. `needs_review` additionally follows
  `confidence < threshold`.

  PARTY SEGREGATION (FR-C04a) is the second half of the same call and is always
  deterministic — no model, because an attribution that files a guarantor's accounts against
  the obligor must be explainable and correctable. Matching is on a party's FULL name as a
  phrase (plus the name minus its trailing legal form), never on its separate words: a group
  proposal's obligors differ by one token, so "Emirates Steel" alone cannot decide between
  "Emirates Steel Industries PJSC" and "Emirates Steel Trading LLC". A party's initials are
  matched against the FILENAME only, scored below a full-name hit, because a scanned PDF
  leaves nothing but `ESI_audited_FY2025.pdf` to go on while three capitals in prose mean
  nothing. Where two parties match equally the result is deliberately NO attribution, with the
  tie reported in `ambiguous`: nobody reviews a field that is already filled in. An explicit
  `party_id` on upload always wins — the engine only fills a blank, and records
  `document.party_inferred` with its rationale when it does. The applied method is recorded on
  the `tag.auto_applied`
  audit event.
  **No party is ever inferred for an industry report** (ADR-0040), on any route: a document
  whose established doctype is `industry_report` (the caller's `doctype_code` on a retrieved
  filing, else the classifier's best type) is filed with the party it was given, and none is
  filled in. Whether a document's party was inferred or chosen is stored as
  `documents.party_inferred` (true when the engine filled it, false once the analyst sets it
  with `PATCH /api/documents/{id}`, null on a row written before the column existed, which
  reads as chosen), and is not served. A tag of `industry_report` added or changed by
  `POST|PATCH /api/documents/{id}/tags` takes back a party that was INFERRED: the document's
  `party_id` becomes null, with a `document.reattributed` event (`detail: {before, after:
  null, reason}`). A party the analyst chose is kept.

---

## 5. orchestration (`/api/runs`)

- `POST /api/runs` `{case_id, template_key, preference_override?: PreferenceProfileInput, proceed_with_gaps?: bool}`
  → `202 Run` (snapshots ResolvedTemplate versions, KPI set version, preference profile,
  computes gaps; refuses `conflict` if gaps exist and `proceed_with_gaps` is not true).
  **`cps_input?`** (CPS embedded, ADR-0054): `{source (1..120), reference (1..60), package_sha256
  (64 hex), text (1..200,000 chars), text_sha256 (64 hex, verified), package (object, ≤400,000
  serialised), skip: [{section_code, reason (1..240)}] (≤60)}`. 422 on a sha mismatch, a skip code not
  in the template, or an oversize input. The text is frozen on the run and sent whole, first, to every
  drafted section (doctype `cps_figures`); each listed section (the policy section included) is created
  `skipped` with the given `skip_reason`. The Run then carries `cps_input {source, reference,
  package_sha256, text_sha256, chars, skipped}` and each drafted section `cps {drafted_offline, model}`
  — the module's own record of whether the kept draft came from a model. Absent → nothing changes.
  When genai's config says a PDF may go as the file (`document_objects.enabled`, §6), a PDF intake
  found no text in counts as present: its doctype is not a gap, it is in its sections'
  `input_docs`, and a section sends it as the file where its budget has room (ADR-0053). One locked
  by a password, one that could not be opened (`no_text_reason` `password`, `parse_error`) or one
  with no pages counted stays unreadable. Regeneration and the chat's attachments read it alike.
  Bursts are ACCEPTED and QUEUED — a run starts `queued` and the worker admits it when a
  concurrency slot frees (see §5); submission is never rejected with `429` (FR-D07).
  The run's settings snapshot is held to `common/limits.py` (ADR-0046): `agent_revision_limit`
  0..3, `rag_top_k` 1..50, `grounding_budget_chars` 20,000..10,000,000, `grounding_max_facts`
  20..1,000 and `reading_facts_per_section` 5..80, each stored value read as the settings PUT reads
  it (a numeric string is its number; 0, null or a value that is not a number gives `rag_top_k` 6).
  A snapshot without one of the three long-document keys reads its default (200,000, 120, 12) and
  records no clamp; a snapshot without `reading_reuse_enabled` reads true. A clamped
  run keeps `resolution.settings_clamped: [{key, stored, applied, reason}]` (`stored: null` with
  `stored_type` for a value that is not a number) and emits one `run.limit_clamped` (§8). Every
  new run records `audit_contract` (2), in its row and in `run.started`.
  **The model's window (ADR-0051).** When genai reports the model's `context_window_tokens`
  (`GET /api/genai/config`), the snapshot's `grounding_budget_chars` is
  `max(MIN_PART_CHARS, (window − 48,000) × 3 − the knowledge block's characters)`, set after the
  clamp, with `grounding_budget_source: "model_window"`; the settings' figure is then not used.
  Without a reported window the snapshot keeps the settings' figure and has no
  `grounding_budget_source`.
- `GET /api/runs/{id}` (`case:read`) → `Run` (poll target) · `GET /api/runs?case_id=`
  (`case:read`) → `[RunSummary]`. Both narrow an analyst to their own runs. Run detail
  used to require authentication only, which admitted an it_admin — a role with no read
  capability over credit — and formed the middle link in a chain from an MRM sample's run
  id to a cam id to the memo.
- `GET /api/runs/{run_id}/audit-completeness` (`case:read` AND `audit:read`; an analyst only on
  their own runs; a business admin or an IT admin gets `403`) → whether the audit trail holds
  every event the run's rows call for (ADR-0045). Always `200` with a state (`404` for a run that
  does not exist), `Cache-Control: no-store`, and nothing written.
  ```
  {run_id, state: "complete"|"incomplete"|"in_progress"|"not_assessable",
   reason: "trail_unreadable"|"predates_audit_contract"|"trail_too_large"|null,
   run_status, stalled: bool, expected: int, found: int,
   missing:  [{rule, job_id: str|null, section: str|null, kind: str|null,
               db_status: str|null, expected_actions: [str], since: str|null}],
   awaiting: [same shape as missing],
   disagreements: [{rule, job_id: str|null, db_status: str|null,
                    trail_action: str|null, seq: int|null}],
   checked_at, grace_seconds: {settlement: 30, run_end: 60, delivery: 300}}
  ```
  `rule` is R1–R7, R9, R10, `case_mismatch`, `event_hash_mismatch` or `unknown_job` (no R8).
  `not_assessable` wins over `incomplete`, which wins over `in_progress`; `complete` only when
  nothing is missing, awaited or in disagreement. An expected event is `awaiting` until its grace,
  counted from `since`, has passed, then `missing`. `stalled`: the run is queued or running, every
  job is complete, failed or skipped, and the latest finished more than 900 s ago. The trail is read
  as the run's `run` and `run_section` events, at most 5000 (`trail_too_large` beyond).
- `POST /api/runs/{id}/sections/{section_code}/retry` → 202 (failed → queued; FR-D02). Only the
  section's initial jobs that failed, else `409` "only failed sections can be retried
  (status=…)". Each re-queued job starts clean: `error`, `agent_trace`, `tokens_in` and
  `tokens_out` are cleared (ADR-0043). A partial or failed run is set running again. Emits
  `run.section_retried` `{section, job_ids, claims: {job_id: attempts}}`.
- `POST /api/runs/{id}/sections/{section_code}/regenerate` → 202 (complete → new generation;
  on success POSTs the new content to output service as a new section version, source `regeneration`)
- The run's `resolution` additionally snapshots the merged deviation **checklist** (flattened
  policy items + RAC criteria, each with a stable `ref` of `kind:source:code`) and
  `master_versions.checklist` records each contributing policy version, and `rac_documents` the identity of each uploaded RAC sheet read (id, sha256, party, criterion count, `unreadable`) — a document has no version number (ADR-0010), so the memo's
  deviations are reproducible after the masters move on. A sheet longer than the run's "Document
  text per model call", or one the model could not read in time, is read whole by the rule-based
  reader: its entry adds `read: "rule_based"` and `reason: "too_long"|"timeout"|"outage"`,
  `resolution.rac_rule_based` lists it, and the gap trailer names it (ADR-0049 §13). A sheet the
  model read keeps the entry it had.
- `GET /api/runs/usage/summary` (business_admin/auditor) → `{runs, sections, tokens_in, tokens_out, retries, regenerations, failed_sections}`.
  Reading jobs, like the reconcile phase, count in the tokens and not in `sections` or
  `failed_sections`; a claim a section spent waiting for a reading is not a retry.
- `GET /api/runs/{run_id}/readings?doc_id=&section_code=` (`case:read`, or a service token; an
  analyst only on their own runs) → the run's reading jobs for the documents named (`doc_id`
  repeats; all when none is), with the settings the run reads them under (ADR-0049):
  ```
  {budget_chars, max_facts, facts_per_section,
   jobs: [{job_id, doc_id, status, updated_at, grounding: ReadingGrounding, facts: [ReadingFact]}],
   documents: [{doc_id, doctype_code, label, filename}],
   section_doc_ids: [doc_id]}
  ```
  `documents` labels each named document as the run labelled it (its doctype and
  `doctype:period` label, from a section that uses it, else from the case listing as a run
  would); `section_doc_ids` is the order the section named by `section_code` (at most 64
  characters) sends its documents in. The output service's chat reads it to plan an attachment as
  the run would and to send the same documents block (§7). Ids, counts, pages, facts and reasons
  only; never a document's text.
- `POST /api/runs/{run_id}/readings` (service only) `{doc_id, section_codes?: [code] (≤ 60),
  focus?: str (≤ 600), doc_sha256?: str, text_chars?: int, cause?: "chat"}` → `202 {set_id,
  job_ids, parts, created: bool, section_codes, filename}` — read a document the chat attached
  in full, in parts. With no `section_codes`, the reading is made for the memo sections whose
  prompts take the document's doctype, or for one `_chat` pseudo-section when none does, so a chat
  file is not read once per section. A set for the document, with the same extract, naming those
  sections and still pending or complete, is returned instead (`created: false`). A document of
  another transaction is a `403`. Emits `run.reading_planned`.

In-app notifications (the run creator is told when generation finishes):
- `GET /api/notifications?unread_only=&limit=` → `{notifications: [{id, kind, title, body,
  run_id, case_id, cam_id, read, created_at}], unread}` — the caller's own, newest first.
- `POST /api/notifications/{id}/read` → mark one read (404 if it isn't the caller's).
- `POST /api/notifications/read-all` → `{marked}`.

```
Run = {id, case_id, template_key, status: "queued"|"running"|"complete"|"partial"|"failed",
       cam_id: str|null, created_by, created_at, correlation_id,
       applied_preferences: PreferenceProfileInput + {source: "user"|"override"|"org_default"},
       master_versions: {template: int, prompts: {section_code: int},
                         prompt_keys: {section_code: prompt_item_key},
                         prompts_by_industry: {industry_code: {section_code: {key, version}}},
                         kpi_set: int|null,
                         doctypes: {code:int}, global_rules: int|null,
                         knowledge?: RunKnowledge},    # absent on a run made before it
       model_identity: str, gaps: [{doctype_code, reason}],
       sections: [{section_code, name, order, status: "queued"|"running"|"complete"|"failed"|"skipped",
                   prompt_key, prompt_version, subjects?: [name], subject_industries?: [code],
                   citation_summary: {figures, quoted, derived, unattributed,
                                     external_only, ambiguous},
                   attempts, error: str|null, tokens_in, tokens_out, untraceable: [str],
                   facts_count: int,
                   checks: {materiality?: {passed, omissions, flags, notes, revisions},
                            consistency?: {passed, inconsistencies, notes, revisions}},
                   agent_trace: [{agent, model, tokens_in, tokens_out, ...,
                                  cache_read_tokens?, cache_write_tokens?,
                                  call?: {attempts, request_id?, reported_model?,
                                          requested_model?, cache_read_input_tokens?,
                                          cache_creation_input_tokens?}}]}],
       jobs: [RunJob],
       readings?: [RunReading]}       # only when the run has reading jobs (ADR-0049)
RunJob = {id, section_code, name,
          kind: "initial"|"regeneration"|"reconcile"|"policy"|"deviation"|"reading",
          status, subject_name}
RunReading = {job_id, doc_id, name, part, parts, pages: "pp. 1–55"|"p. 3"|"",
              status, facts: int, calls: int, offline: bool,
              reused_from?: {run_id, job_id},
              gaps: [{pages, reason, words}]}   # words rendered by the server, printed as given
RunKnowledge = {status: "used"|"not_sent"|"empty"|"off"|"unavailable", sha256, chars, est_tokens,
                guides: [{guide_id, name, version_no}], sectors: [sector_code],
                sub_industries?: [industry_code],     # only when the memo has any (D-24)
                unmapped_industries: [industry_code],
                reason?: "timeout"|"connection"|"http_error"|"unreadable"|"sha_mismatch",
                http_status?: int}   # reason only when unavailable; http_status only with http_error
```

`jobs` (ADR-0045) is on the `202` of `POST /api/runs`, on every item of `GET /api/runs` and on
`GET /api/runs/{id}`, so a reader can name what the audit check names by id. It has one entry for
every job of the run, of every kind, superseded and skipped jobs included, and nothing else from
the job; `subject_name` is `""` for a job with no party. Its order is stable: the section's order,
the party's name, initial before any other kind, `updated_at`, then `id`. `sections` keeps one row
per section. A section's `attempts` counts claims, analyst retries included (the run page calls it
"Times run"); `call.attempts` counts the tries at one model call (ADR-0043), and `call` is present
only for a live call, or for an offline call whose stand-in cache reports cache counts (§6).

**Long documents: the reading pass (ADR-0049).** A document longer than its share of a section's
"Document text per model call" is read in full before that section is drafted. A **reading set** is
one job per part of the document (`kind: "reading"`, `section_code: "_reading"`, `order_no: -1`,
`name: "Reading: <document>, part k of n"`, `prompt_key: "reading:<reuse key>"`), made for every
section that maps the document: when the run is created, from the listing's `text_chars`; when a
section is claimed and its documents need one; after a section's budget is halved; for a
regeneration or an analyst's retry (which also reads again, once, the parts whose gaps a later
reading may clear); and for the chat (above). A reading job is claimed before any section and
leased, heartbeated, fenced, retried and reaped like any job (ADR-0044); it never settles a run,
is not in `sections`, and is in `jobs` and `readings`. A section that needs a reading goes back to
`queued` with `grounding.waits_for` and is claimable once every job it names is settled; it waits at
most 3 times (`grounding.waits`), then drafts with what it has and names what was not read. A
section of a cancelled run never waits. Each wait emits `run.job_requeued` with `reason:
"waiting_for_reading"` (§8) and clears the claim's trace and tokens, except the calls a too-long
prompt made before it, which are kept (`grounding.carried`) and return to the trace.

`SectionJob.grounding` (JSON, `{}` by default) holds on a reading job:
```
ReadingGrounding = {set_id, doc_id, label, filename, doctype_code, doc_sha256, text_chars,
                    part, parts, part_chars, cause: "run_start"|"section"|"prompt_too_long"
                    |"regeneration"|"retry"|"reread"|"chat",
                    facts_per_section, output_cap, reuse_key, created_at,
                    sections: [{section_code, name, focus}],
                    range: [start, end], pages: [int], groups, calls, split,
                    answered: [[start, end, [section_code]]],
                    page_scores: {section_code: {page: score}},
                    gaps: [{start, end, codes: [section_code]|null, reason, upstream, split?,
                            pages, knowledge_chars?, guides?}],
                    unread_pages: [int], more_left: [section_code], facts_dropped,
                    offline: bool, reuse_from?: {run_id, job_id}, reused_from?: {run_id, job_id}}
ReadingFact = {item, value, unit, period, page: int|null, page_label?, passage?, quote,
               section_code, doc_id, part, source}
```
and on a section: `waits_for`, `waits`, `budget_chars` and `halvings` after a too-long prompt,
`unreadable` (the case's files of its doctypes nothing could be read from, as
`{doc_id, doctype_code, label, filename, party_id, reason}`), `rereads`, and `retried` after an
analyst's retry. A gap's `reason` is one of `part_failed` (with `upstream`: `timeout`,
`connection`, `refusal`, `status` or `unreadable`), `prompt_too_long`, `prompt_truncated`,
`knowledge_too_long`, `unparsed`, `more_than_limit`, `call_limit`, `document_unavailable`,
`text_changed`, `run_cancelled`; the words for each are rendered by the server
(`grounding.REASON_WORDS`). `knowledge_too_long` (SEAM-4) carries `knowledge_chars`, the size of
the run's knowledge block, and `guides`, the guides' names joined by ", " (at most six, then
"and N more"): a call still refused as too long at its smallest piece, with the block more than
half of the prompt it sent, stops the job at once, and every stretch left to read gets this
gap. Its words are "the knowledge-base guides sent with every model call (General guide) hold
41000 characters, more than half of the prompt the model refused as too long. An admin should
shorten them in the knowledge base". A reading job of the same run that finds such a gap with
the same block size, before its first call or after a refused one, makes no more calls and names
what it has left the same way. A reading job never keeps the part's text.

**Usage.** `usage` also carries `cache_read_tokens`, `cache_write_tokens` and `cache_share` (the
share of the run's input tokens a provider's cache served; 0.0 when none reported any) on every
run, and, only on a run with reading jobs, `reading_parts`, `reading_calls` and
`reading_follow_up_calls` (a reading call that is not a group's first call on a part or on a piece
split off it). A part reused from an earlier run makes no call.

**Section jobs and their lease (ADR-0044).** A claim on a job is a lease of
`CAM_JOB_LEASE_SECONDS` (600, 60–7200) that a heartbeat renews every
`CAM_JOB_HEARTBEAT_SECONDS` (unset: a third of the lease, at most 60 s, at least 1 s). The reaper
re-queues a job whose heartbeat has stopped, clearing its trace and tokens (`run.job_requeued`),
or fails it at `CAM_MAX_SECTION_ATTEMPTS` (3) with "worker lost after N attempt(s); lease of Ns
expired". A worker whose claim was taken over writes and emits nothing.

`master_versions.prompts` keys a version number by section; `master_versions.prompt_keys` names the
prompt MASTER that served each section, and each section job repeats it as `prompt_key`. Both are
needed once a section can be served by its base prompt or by an industry/product variant: "v3" does
not say v3 of what, and reproducing a memo means resolving the same key, not the current version of
whatever that section resolves to today. `prompt_key` equals the section code where the base served.

`master_versions.prompts_by_industry` adds the prompts a PARTY's own industry brought in, where they
differ from the transaction's — empty on a file whose parties all do what the transaction does. A
per-entity section (FR-D12) is drafted once per party, so the run's single row per section names one
prompt and lists the rest in `subject_industries`; the authoritative per-block record is the section
job, which carries `prompt_key` and `subject_industry` together.

**The knowledge-base block (ADR-0048, D-15).** `POST /api/runs` reads the bank's guides for the
memo ONCE, after the KPI sets, and freezes them on the run.
- **The sectors.** The primary borrower's industry, then every other party's in case order (a
  party with none stated takes the transaction's), then the transaction's own, duplicates
  dropped. Each maps to its sector through the industry payload of its KPI set. An industry
  with no sector, or with a sector code no guide can be named by (`^[a-z0-9_]{1,64}$`), is
  listed in `unmapped_industries` and not asked for. A code that is a Sub-industry (its sector
  differs from it) is also listed in `sub_industries`, in the same order, and its own guide is
  asked for after the sectors' (D-24); a case filed at the Industry level adds none.
- **The read.** `GET /api/knowledge/block?sectors=` (§3), with `&industries=` when there are
  `sub_industries`, with a service token, on
  `CAM_KNOWLEDGE_BLOCK_TIMEOUT_SECONDS` (5). It never stops a run: `used` when the text is not
  blank and its sha256 matches; `empty` when it is blank; `off` when
  `CAM_KNOWLEDGE_BLOCK_ENABLED` is false, with nothing read; `unavailable` otherwise, with a
  `reason` in codes only (`timeout`, `connection`, `http_error` with `http_status`,
  `unreadable` for a body of the wrong shape or text with no guide, `sha_mismatch`).
- **What is kept.** `resolution.knowledge` holds `RunKnowledge` plus the block's `text`.
  `master_versions.knowledge` and the `run.started` detail hold `RunKnowledge`, without the
  text. `text`, `sha256`, `chars` and `est_tokens` are `""` or 0, and `guides` is `[]`, unless
  the status is `used`. The text lives in the resolution only: `GET /api/runs` and
  `GET /api/analytics/runs` do not load the resolution, and `Run` does not carry it.
  Regenerating or retrying a section reuses the frozen block. `audit_contract` stays 2.
- **What a reader is shown.** `Run.master_versions.knowledge` (the `202` of `POST /api/runs`,
  `GET /api/runs`, `GET /api/runs/{id}`) and the `run.completed` detail are derived from the
  sections' traces. A record frozen as `used` reads `not_sent` with `guides: []` until a
  section's trace holds a `knowledge` step; from then on it reads `used` and names only the
  guides those steps name, each once. Every other status reads as frozen. The
  `runs.master_versions` column, `runs.resolution` and `run.started` keep the frozen record.
- **Every model call of the memo** carries the same `knowledge_block` while the status is
  `used` and `CAM_KNOWLEDGE_BLOCK_ENABLED` is true: extraction, every draft and re-draft, both
  checks and their rechecks, the reconcile and its re-drafts, deviations, the RAC sheet's
  extraction at run creation, the reading calls of the reading pass (ADR-0049), whether the run or
  a chat started the reading (SEAM-7), and the hand-off to the output service (§7), whose chat
  then sends it too. The worker checks the switch at each call, not only at run creation, so
  restarting the service with it false stops a block a run already froze. Without a block, no
  payload gains the key.
- **The trace.** Each section drafted with the block gets one zero-token step first,
  `{agent: "knowledge", model: "", tokens_in: 0, tokens_out: 0, sha256, chars, est_tokens,
  guides: [{guide_id, name, version_no}]}`, written only when the calls below it carry the
  block. A step written before `guides` was added is read as naming the frozen block's guides.
  It calls no model, so `usage.agent_calls` and the run page's agent count leave it out (the
  structure step calls none either, and is still counted; so was the retrieval step of a run
  made before ADR-0049). The
  extraction step carries `facts_dropped` when genai dropped facts (§6), and `call` may carry
  `cache_read_input_tokens` and `cache_creation_input_tokens`, which also reach `token_usage` in
  `run.section_completed`.
- **The trailer** (`_gaps`). After the "No data gaps" line is decided, as before, one more line,
  read from the record as a reader is shown it: for `used`, "**Knowledge base:** drafted with
  the bank's knowledge-base guides as guidance on structure and wording (General guide, version
  3; Industry guide: Construction, version 5). The guides are screened for borrower names and
  figures, and an admin reviews every change; nothing in this memo is evidenced by them.",
  naming only the guides the sections' `knowledge` steps name; for `unavailable`, "**Knowledge
  base not available:** the bank's knowledge base could not be read when this memo was started,
  so it was drafted without the bank's industry guides." There is no line for `not_sent` (a run
  switched off before any section ran), for `empty`, for `off` or for a run made before the
  knowledge base.

**The portfolio peers (ADR-0050, D-20).** When the run's settings have `peer_benchmark_enabled`
true and the template has `p2_financial_analysis`, `POST /api/runs` chooses each obligor's peers
ONCE and freezes them.
- **The read.** First `GET /api/masters/published/industries` (30 s), once: the sector each
  industry is in now. Then one `POST /api/cams/peer-candidates` (§7) per (industry, sector) the
  section's subjects need, with a service token and a 60 s timeout. Each subject takes its own
  industry, else the transaction's, and the sector the published industries give it, else the
  one its KPI set's industry payload names. With industries published, the request carries
  `industry_codes`: the industries in that sector now, and the subject's own; each row returned
  is given the sector its industry is in now. With none published it carries none, and rows are
  found by the sector recorded when each memo was read.
- **The choice** (`cam.common.peers.peer_group`): this case's memos out; any row that is the
  same borrower as a party of this case or as the case's borrower out (`same_borrower`: the
  customer identifier decides where both carry one, else the name key, which drops case,
  punctuation and a trailing legal form such as LLC, PJSC or Ltd); then each borrower's latest
  signed memo, borrowers grouped the same way (a row with no identifier joins the one identified
  borrower of its name, and is left out where two identified borrowers share its name); and only
  an audited year whose last day (the last day of its `year_end_month`, December where no source
  stated one) is on or after the run's date less 24 months. `industry` with at least 3 left, else
  `sector` with at least 3, else `""`.
- **The record.** `resolution.peers` = `{as_of, window_months: 24, min_peers: 3, max_listed: 8,
  subjects: {subject_id or "": {name, industry_code, industry_name, sector_code, sector_name,
  level, reason, eligible, candidates: [row]}}}`, a row being the route's. When either read raises:
  `{as_of, …, subjects: {}, unavailable: true, error_type}`, and the run goes on. Absent when the
  switch is off or the section is not in the template. One `run.peers_selected` event (§8).
- **The block.** At the end of the Financial Analysis job's pipeline, after every check and
  revision, the worker appends `\n\n**Portfolio Peer Comparison** — ` and: the intro, the table
  (`| Portfolio peer | FY | Revenue (<CCY>'M) | EBITDA margin | Gross leverage (x) | Net leverage
  (x) | Interest cover (x) | DSCR (x) | Gearing (x) | WC days |`, `<CCY>` the obligor table's
  currency; the obligor's row `<name> (this memo)` read from its drafted block, up to 8 peers
  nearest in revenue, then `Peer median (number of peers)` where at least 3 have the figure) and
  the commentary; or one line when the set is
  `unavailable`, the level is `""`, the subject has no industry, or its own table gives no audited
  year. A subject the set does not name gets nothing. A fault in building it leaves the block as
  drafted. The FY cell is `FY24`, or `FY24 (Mar)` where a source stated a year ending in another
  month. A peer whose row is in another currency keeps its ratios and loses its revenue (`–`),
  and the intro says how many do ("One peer listed reports in another currency, so its revenue is
  not shown or compared."); where no source stated a listed peer's year-end, the intro says so
  ("For four peers listed, neither the memo nor its documents say when the financial year ends,
  and it is taken to end in December.").
- **The commentary** is one `POST /api/genai/generate` (§6) `{layers: {global_rules,
  template_instructions: null, section_prompt: COMMENTARY_PROMPT}, placeholders: {}, fixed_format:
  true, grounding_docs: [{doctype_code: "portfolio_peers", label: "Portfolio peers", text}]}`,
  `text` being the intro, the table and the obligor's position on each measure. Its `content`
  stands only when `offline` is false, `untraceable_numbers` is empty, it is non-empty, at most
  1,500 characters, has no heading, table or list line, and every comparison it makes is true of
  the table (`cam.common.peers.claims_check`); else the platform's sentences, which pass the
  same check. The check cuts each sentence where it turns (`while`, `but`, `;`) and at its commas
  and `and`s, and holds each part that names a measure and a comparing word to the table:
  `stronger`/`weaker` and their kin (`compares favourably`, `lags` …) by whether the measure is
  better high or low, `above`/`below` and their kin (`exceeds`, `falls short of` …) by the
  figures, `in line` to within a tenth of the median; against the peer median, or the peer the
  part names, turned round where the peers are the subject. A part with a measure and no
  comparing word takes the word of the part beside it. A clause that sets a measure against the
  peers with no comparing word it reads is refused, unless it only sets figures side by side
  (`against`, `compared with`). Refused, with the reason recorded: `claim_contradicts_table`,
  `comparison_not_read`, `negation`, `degree` (slightly, materially …), `change_over_time`,
  `rank` (highest, best …), `comparison_without_a_measure`, `figure_set_beside_another_measure`,
  `quality_of_revenue`, and the form reasons `offline`, `untraceable_figures`, `empty`,
  `too_long`, `not_prose`.
- **The trace.** `{agent: "peers", tokens_in: 0, tokens_out: 0, token_method: "deterministic",
  status, level, eligible, listed, cam_ids}` (`status` one of `compared`, `few_peers`,
  `unavailable`, `no_figures`, or `failed` with `error_type`), then `{agent: "peers:commentary",
  …call fields, kept, refused?, error_type?}` when a comparison was made, `refused` being the
  check's reason when the content was set aside. Both carry `trigger: "reconcile"`
  when a reconcile re-draft wrote them. `usage.agent_calls` and the run page's agent count leave
  out `peers`, which calls no model; `peers:commentary` is counted.
- **What else reads the section.** `structure.verify` leaves out any table whose first header
  cell is `Portfolio peer`. The memo-level reconcile is sent each Financial Analysis without its
  comparisons, compares a re-draft with the previous text without them, and gives a changed
  re-draft a fresh comparison from the same frozen set.

### Figure-level citations (FR-D04)

Every figure in a drafted section is traced back to the extracted facts behind it,
deterministically — no model is consulted, so a citation is a statement about arithmetic and
string content rather than a second opinion that can itself be wrong. Three outcomes per figure:

| kind | meaning | cited with |
|---|---|---|
| `quoted` | the figure appears in an extracted fact | the fact, its `source` and its verbatim `quote` |
| `derived` | it appears in no source but is reproduced exactly by arithmetic over extracted facts — which is what a leverage, cover, margin or days figure is | the operands and the arithmetic (`705 / 290`, `(705 − 85) / 290`) |
| `unattributed` | nothing supports it. Three findings under one word: `in_external` = its only source is material from outside the bank's file (context, never evidence — ADR-0026); otherwise `in_sources` separates "in the file but not extracted" from "in no source at all" | — |

Digits inside an identifier or period label (`FY2023`, `..._Jun2025.txt`) are not
figures and carry no citation — `cam.common.numbers.is_standalone`, which the SPA's
mark-up applies verbatim so that every counted figure is one a reviewer can open.
A trailing unit does not make a token an identifier: `512.0mn`, `74bps` and `2.99x`
are figures.

- `GET /api/runs/{run_id}/sections/{section_code}/evidence` (`case:read`) → `{run_id,
  section_code, blocks:
  [{subject_name, subject_kind, prompt_key, facts: [ExtractedFact], citations: [Citation],
  summary, untraceable, input_documents, sources: [SectionSource], structure_contract}]}`.
  Read one section at a time: the
  run view polls every 1.5s while a run is live and a section's fact set runs to kilobytes, so
  the run itself carries `citation_summary` counts only. A per-entity section (FR-D12) returns
  one block per party, because each party's block was drafted from that party's own documents.

```
SectionSource = {doc_id, label, filename, doctype_code, external: bool,
                 kind: "pages"|"passages"|"chunks"|"whole", pages: [int],
                 chunks: [{ordinal: int, score: float}], locator: str,
                 # how the document was read (ADR-0049)
                 read: "whole"|"parts"|"passages"|"none",
                 chars: int, pages_total: int|null,
                 parts: int, pages_read: str,        # "pp. 1–300", or "all 900000 characters"
                 facts: int,                         # reading facts it gave this block
                 passages: [{pages: [first, last], label, chars, score}],
                 ranker: "builtin"|"hybrid"|"", page_scores_used: int, offline: bool,
                 unread: [{pages, reason, words}],
                 reading_job_ids: [job_id], reading_line: str,
                 reading_status?: "complete"|"partial",   # read "parts" only
                 reused_from?: [run_id],
                 reused_parts?: [{run_id, parts: [part]}],  # with reused_from (RC-REUSE-LINE)
                 form?: "file", file_pages?: int,           # sent as the PDF file (ADR-0053)
                 unchecked?: [{pages, reason, words}]}      # with form: pages with no text
```

  One entry per document the block was drafted from, and, since ADR-0049, one with
  `read: "none"` and `locator: "not read"` for each mapped file nothing could be read from (an
  empty extract, or a file of the section's doctypes that is `no_text` or quarantined), with its
  reason in `unread` (`no_text`, `password`, `parse_error`, `unsupported`, `no_text_layer`,
  `ocr_failed`, `quarantined`): a file mapped to a section is never left out silently. `read` is
  `whole` for a document sent whole; `parts` for one read in full in parts by the reading pass,
  then sent as its facts and its passages; `passages` for one too long for the call that no reading
  covered (its pages not sent are in `unread` with `no_reading` or `reading_pending`). `unread`
  also names every cut and empty page intake recorded (`extract_limit`, `rows_limit`,
  `rows_limit_old`, `formulas_uncomputed`, `decode`, `no_text_layer`, `low_text`, `ocr_failed`,
  `extract_failed`), and each gap of the reading, one entry per reason with its stretches under
  one prefix. `reading_status` is `complete` only when every part was read for this section and
  nothing is unread; `reading_line` is then "read in full in 6 parts (pp. 1–300); 14 facts used",
  and otherwise "read in 6 parts (pp. 1–300); pages not read: pp. 101–150; 9 facts used", with
  "by the offline stand-in, not a model" when no model read it. When parts were reused from
  earlier runs (A7), `reused_parts` names each run with its 1-based part numbers, in the order of
  its first part, and the line ends with "; reused from run <id>" only when every part came from
  that one run; otherwise one clause per run, "; parts 1, 3–4 reused from run <id>" ("part 2
  reused from run <id>" for one part), joined by "; " (`grounding.reuse_words`; the reading's
  trace line and the sources panel say the same). `kind` is the tightest claim the evidence
  supports — `pages` when the
  document's own `page_map` pins the passages sent, `passages` when it was sent as passages of a
  document without pages (`locator` "passages 13–15, 20"), `whole` when it went whole; `chunks` is
  kept for entries written before ADR-0049. `locator` is that claim RENDERED ("pp. 4-7, 12",
  "passages 3, 7", "sheet Balance Sheet", "whole document") and it is rendered once,
  server-side, and stored: two formatters drift on the dash and the collapsing of a
  page run, and a reviewer comparing the pack against the screen reads the difference
  as a disagreement about the evidence. `filename` is carried separately from `label`
  because `label` prefers a period label and drops it — "audited_fs:FY2024" does not
  tell a reviewer which upload to open at page 4. `external` marks ADR-0026 material,
  which may inform prose and can never be the source of a figure. See ADR-0038. An
  `industry_report`'s label names its publisher, its title and its hash
  (`industry_report:2026 ferrum-research.example global-steel-outlook-4eb901`, §9), so two
  reports of one year are two sources to the drafter, to the figure tracer (`same_source`)
  and to the appendix. Every label ends with the first six hex characters of the report's
  SHA-256, so two editions of one host, title and year, and two reports of one long host
  and title, are two sources too. A copy filed
  before the library wrote such labels carries the bare period,
  and a run appends its filename to that label, so it is told apart as well (ADR-0040).

  `structure_contract` is the section's declared `checks` block **as it stood when this block was
  drafted**, pinned on the job rather than read from the prompt master (ADR-0024). The master
  moves on; a revision accepted in June has to be measured against the contract the memo was
  written under in March, not against one nobody applied to it. Empty for a section with no
  contract and for jobs written before it was pinned — a caller must report those as NOT
  ASSESSED, because `passed: true` over an empty contract is a pass nobody earned. This endpoint
  is what lets the output service re-verify an accepted revision without holding the resolution
  itself.
- A `Citation` is `{figure, kind, fact_indexes?, derivations?: [{operation, expression,
  fact_indexes, same_unit, units_differ, same_source}], ambiguous?, derivation_count?,
  in_sources?, in_external?}`. `in_external` and `in_sources` NARROW rather than partition —
  an external-only figure is in a grounding text, so both are true of it — so a caller must
  test `in_external` first or it tells a reviewer to verify a press summary against the file. Units have three states, not two: `same_unit` (all stated and equal),
  `units_differ` (stated and different — a basis worth checking), or neither (not stated,
  which supports no claim either way). `figure`
  is the normalised value, and the index is keyed by it rather than by position so an analyst's
  edit cannot misalign it — a figure typed by hand simply has no entry.

The tolerance is the figure's own PRINTED precision, not an epsilon: `2.43x` claims three
significant figures, so a candidate matches when it rounds to 2.43 — 705/290 = 2.43103… matches
and 2.44 does not. Derivations are searched WITHIN one source document before the section as a
whole, and pairs before the single three-operand form `(a − b) / c`; a difference or a sum is
only offered between operands whose units are not stated-and-different; a bare four-digit year
never enters the arithmetic as operand or target, and nor does a day of the month standing next
to a month name. `ambiguous` marks a figure that more than one distinct
arithmetic reproduces. A derived citation claims the figure is CONSISTENT WITH those operands,
never that the model computed it that way.

What counts as a figure is shared with the no-fabrication backstop (`cam/common/numbers.py`) so
the two can never disagree: two digits, or a decimal point or percent sign — the punctuation is
the author calling it a measurement, which a bare digit does not.

**A PDF sent as the file (ADR-0053).** A source whose kept draft's call sent it as the PDF file
itself has `form: "file"` and `file_pages`, its pages; its `read` is `whole`. Every page went to
the model, so the pages intake found no text on are not in `unread` but in `unchecked`: the model
read their pictures, and no figure from them can be checked against the platform's text. A source
genai sent as text, though the plan offered the file, has neither: the worker makes the plan again
with the files genai said it sent.

**What each call was sent (ADR-0049).** A section's `extraction` step records how its documents
were planned: `budget_chars` (after any halving), `knowledge_chars`, `query_words` (the first 12
words of the section's query), `facts_from_reading`, `facts_sent`, `facts_left_out` (when the
"Facts per model call" cap left any out), `files_offered` (the PDFs the plan offered as the file,
ADR-0053, when any) and `grounding`, one record per item:
```
{doc_id, label, kind: "document", read: "whole"|"parts"|"passages", chars, share, sent_chars,
 parts, pages_read, facts, passages: [{pages, chars, score}], ranker, ranker_note, page_scores_used,
 trimmed, offline, unread, reading_job_ids, reused_from?, reused_parts?, reading_status?,
 form?, file_pages?, unchecked?, line}                       # form, file_pages: ADR-0053
{doc_id, label, kind: "document", read: "none", reason, unread, line}     # nothing could be read
{kind: "external"|"rac"|"section_output", label, read, chars, share, sent_chars, line}
{kind: "section_output", label, name, read: "none", reason: "failed"|"skipped", line}
```
`line` is what the run page prints under "Documents:", for example "Annual report — FY2025
(contoso-ar-2025.pdf): read in full in 6 parts (pp. 1–300); 14 facts; passages pp. 4–7, 12" or
"...: sent whole", or, for a PDF sent as the file, "...: sent whole as the PDF file (12 pages); no
text of pp. 3–5 to check figures against". `ranker_note` says when the hybrid ranking was asked for and the built-in one
used ("no embedding model is set up, built-in ranking used"; "embedding ranking unavailable,
built-in ranking used"). The `summarisation`, `materiality`, `consistency` and revision steps
record `facts_sent`, `knowledge_chars` and `facts_left_out`. A prompt the provider rejected as too
long leaves a step `{agent: "prompt_rejected", model: "", tokens_in: 0, tokens_out: 0, error:
"prompt_too_long"|"prompt_truncated", call: "extraction"|"summarisation", budget_chars,
knowledge_chars, query_words, facts_from_reading, facts_sent, tokens_in?, tokens_out?,
token_method?}`: here `call` names the rejected call, and the token counts are those a provider
billed for a prompt it read only in part. A section still refused at its smallest budget fails
with words that name the one fix that can help: lower "Document text per model call" (or "Facts
per model call" when facts were sent), or check the context length set on the model server for
a prompt read only in part. When the knowledge block is more than half of the refused prompt
(its size is genai's `chars_sent`, §6, or, when genai does not say, an estimate from what was
sent), the words name the guides and their size for an admin to shorten instead, since no
setting can help (SEAM-4). The reading pass measures a refused prompt the same way. Every step
may carry `cache_read_tokens` and `cache_write_tokens` (A6, §6). A step whose call offered a PDF
as the file carries `document_objects: {files_sent, file_pages, files_as_text?,
files_as_text_reasons?, files_fallback?}`, genai's report on that call in counts and codes, never
a file (ADR-0053). A reading job's trace has one
`reading` step per call:
`{agent: "reading", model, tokens_in, tokens_out, ms, call?, cache_read_tokens?,
cache_write_tokens?, part, pages: [first, last], range: [start, end], task:
"first"|"retry"|"more"|"more2", level, sections, offline, cache_part, error?:
"prompt_too_long"|"prompt_truncated"|"timeout", facts?, facts_dropped?, missing_codes?,
more?: [section_code]}`. `cache_part` is what the call asked a provider that caches to do with
the part (the `cache_part` of `read-part`, §6), so a resumed attempt decides the same way; a step
written before it was recorded has none and counts as false. A run made before ADR-0049 has a
`retrieval` step instead, read as it was.

Every agent call is token-logged: the worker emits an `agent-tokens run=.. section=.. agent=..
in=.. out=..` line per call, and the `run.section_completed` audit event carries a per-agent
`token_usage: [{agent, model, tokens_in, tokens_out}]` breakdown (plus section `tokens_in/out`).
The tagging (`auto_tagging`) and copilot (`conversational_copilot`) agents log the same line.

Worker: DB-backed queue (`SectionJob` rows, `SELECT ... FOR UPDATE SKIP LOCKED` semantics),
a fixed in-process asyncio worker pool spawned at `CAM_WORKER_POOL_SIZE` (default 8; set
`CAM_WORKER_ENABLED=false` to disable the loop and drive `worker.drain()` synchronously, as
the tests do). **Active** concurrency is the runtime `worker_concurrency` master setting
(default 2), clamped to the pool size and applied within a few seconds without a restart —
workers indexed at/above the active count idle.

Run-level admission queue (FR-D07): a burst of `POST /api/runs` is all accepted (each run
starts `queued`); the worker promotes queued runs to `running` FIFO while fewer than
`max_concurrent_runs` (runtime master setting, default 4) are running, with a per-user
fairness cap `CAM_MAX_ACTIVE_RUNS_PER_USER` (default 2) so one user's burst can't take every
slot. A run's sections become claimable only once its run is admitted. On completion a slot
frees and the next queued run starts automatically. When a run reaches a terminal state its
creator gets an in-app notification, and (when `email_notifications` is on) an email with a
deep link back to the run — sent best-effort in the worker, gated by the master toggle and the
recipient's stored address; a mail failure never breaks finalisation. SMTP is configured via
`CAM_SMTP_*`; the password is read from the env var named by `CAM_SMTP_PASSWORD_ENV` and is
never stored on Settings or logged (NFR-06). With no SMTP host the mailer logs instead of sends.

Presentation basis (FR-D11): `POST /api/runs` accepts `presentation_currency` (a code from
the `currency` code list) and `exchange_rates` ({source_currency: decimal string}, presentation
units per 1 unit of the source). Both are optional — omitted means "report every figure in the
currency its own source states". The currency is validated against the published code list only
once that list exists (the same warms-up rule the segment/relationship checks use), and rates are
validated as positive decimals at the edge, because a bad rate becomes a wrong figure in a memo.
Both are snapshotted into `run.resolution["presentation"]` so the memo stays reproducible when
rates move. They reach prompts as `{{presentation_currency}}` and `{{exchange_rates}}`; codes are
stored as lower-case slugs and printed as upper-case ISO codes. No conversion is ever performed
without a supplied rate.

Run observability (FR-D13): `GET /api/runs/{id}` carries `started_at`, `finished_at`,
`queued_ms`, `elapsed_ms` and a `usage` object
(`{tokens_in, tokens_out, agent_calls, section_jobs, section_ms, token_method,
cache_read_tokens, cache_write_tokens, cache_share}`, plus `reading_parts`, `reading_calls` and
`reading_follow_up_calls` on a run with reading jobs). Each section row carries
`claimed_at`, `finished_at` and `duration_ms`, and each `agent_trace` step carries `ms`, so cost
and time drill down run → section → agent.

Three distinctions are deliberate. `created_at` is when the run was ACCEPTED and `started_at`
when a concurrency slot freed, so `queued_ms` separates a slow queue from a slow model.
`section_ms` sums job time and therefore EXCEEDS `elapsed_ms` whenever sections ran concurrently
— one measures cost, the other waiting. And `usage` is summed over every job, so a per-entity
section (FR-D12) counts once per party even though the run view collapses those jobs into one
row: the question is what the memo cost, and that work was really done. All of it is derived from
the section rows rather than stored on the run, so a total cannot disagree with its parts. A
section that was skipped has `duration_ms: null` rather than 0 — zero would read as instantaneous
work in an average.

Token figures carry their provenance. `usage.token_method` on a run is `provider` when EVERY
agent call was counted by the model API, `estimated` when none was, `mixed` when some were, and
`none` when no call spent tokens; each `agent_trace` step carries the same as `token_method`. The
run page badges anything other than `provider`, because an estimate read as a measurement is how
a fabricated number reaches a capacity plan.

Where a provider reports no usage — and always under the offline mock — the count comes from
`cam.common.tokens`. It uses `tiktoken` when the package is installed AND its encoding file is
reachable, and otherwise a local structural estimate. Both guards matter: tiktoken downloads its
encoding on first use, so an air-gapped deployment gets a proxy 403 and must still be able to
count. The estimate replaced `len(text) // 4`, which is the published rule for English PROSE and drifts
as content becomes tabular: `| Sales Revenue | 1,410 |` costs about nine tokens rather than the
six that dividing by four charged it (~1.8x), because nearly every cell, pipe and digit group is
its own token. Measured over the platform's own 27 seeded prompts the aggregate correction is
+12%, from +6% on a narrative section to +32% on the most table-dense — a bias worth removing,
not an order-of-magnitude error. The estimator pre-tokenises the way byte-pair encoders do (words carry their leading
space, digits break into groups of at most three, symbol runs stay together) and is calibrated so
prose still lands at 4.01 characters per token. `scripts/calibrate_tokens.py` measures the real
error against tiktoken, or against the Anthropic `count_tokens` API with a key, over the
platform's own seeded prompts.

Rate limiting has two planes. Everything a person does arrives under their own principal and is
held to `CAM_GATEWAY_RATE_LIMIT_PER_MINUTE` (300). The platform's own agents all share ONE
service principal, so a single memo's generation is a burst on a single bucket — a three-provider
support-dependent memo makes ~180 agent calls across 42 section jobs — and is held to
`CAM_GATEWAY_SERVICE_RATE_LIMIT_PER_MINUTE` (6000). Sizing them apart means the service plane can
be raised for fan-out without weakening the guard on the surface that faces users.

Support basis (FR-C01a): the transaction's structure and third-party support reach prompts as
`{{structured_transaction}}`, `{{guarantors}}`, `{{insurers}}` and
`{{repayment_support_dependent}}`, resolved from `run.resolution["case"]`. The party placeholders
render the shortfall rather than hiding it — `"3 declared, 2 named: A LLC, B PJSC (1 guarantor
not yet named)"` — because printing only the named parties would read as a complete support
package. Standing rule 2c then forbids the model from treating an unnamed provider as a mitigant,
from promoting a letter of comfort into a guarantee, and — where repayment is wholly
support-dependent — from presenting the obligor's DSCR or interest cover as evidence of repayment
capacity. Four generic policy items test the same ground in the deviation register
(`support_provider_assessment` is graded `breach`; guarantee documentation, insurance cover terms
and structured-transaction controls are `deviation`), and the memo's gap trailer discloses every
declared-but-unnamed party.

Placeholder resolution covers every layer master-config validates placeholders in — the global
standing rules and the template instructions as well as the section prompt. Previously only the
section prompt was substituted, so a placeholder written into template instructions reached the
model as a literal `{{token}}`.

Annualisation: a KPI declares the nature of each side of the ratio — `flow` (an amount earned or
spent during the accounting period), `flow_annual` (a period measure the definition already
states annually, e.g. trailing twelve months or rated annual capacity), `stock` (a balance at the
reporting date) or `schedule` (a contractual amount for a stated window, e.g. a forward repayment
schedule). Whether an interim figure must be annualised is DERIVED from that pair rather than
flagged, by one rule: the `flow` side is scaled when the other side is not also a plain `flow`.
That gives flow/flow cancelling, an already-annual flow never scaled twice, a balance or a
schedule never scaled at all, and — the case a `stock`-only rule missed — an interim volume
scaled before it is read against rated annual capacity. The rule and the four-term vocabulary
live in `cam.common.annualisation`, shared by the master-config validator that accepts a KPI and
the orchestration worker that renders its instruction into the prompt: the two had drifted, and
the worker was telling the model to annualise the already-annual side of a trailing-twelve-month
ratio while the KPI's own definition said the opposite.

DSCR convention: scheduled principal is taken from the forward twelve-month repayment schedule in
the facility documentation, not from the balance sheet's current portion of long-term debt and not
from principal actually paid. The denominator is therefore a `schedule`, so an interim cash flow
is annualised onto that window — a six-month cash flow over the twelve-month schedule turns a
1.55x cover into 0.78x and breaches a 1.25x floor graded `breach`. RAC criteria carry `basis`
(`as_reported` | `annualised` | `ltm` | `forward_12m`), which is rendered into the statement the
deviation agent tests against.

Section subject (FR-D12): a template section declares WHO it is written about and whether the
parties are covered together or one at a time. `subject` is `transaction` (the deal itself —
structure, facility terms, security) or `repayment_source`; `commentary` is `combined` or
`per_entity`. `repayment_source` resolves at run time to the obligors, or — where the
transaction carries `repayment_support_dependent` — to the guarantors and insurers, who are then
assessed IN THE OBLIGOR'S PLACE rather than alongside it, because that flag says the obligor has
no standing of its own. `per_entity` requires `subject=repayment_source` (rejected at save time
otherwise: there is only one transaction, so there is nothing to iterate), and produces one
section job per party, each grounded ONLY on the documents segregated to that party plus those
filed against the transaction as a whole — which is why party attribution had to come first. A
single-party set collapses back to one job: a block labelled with the only party's name is noise.

The fan-out is invisible in the document. Jobs sharing a section code are merged into ONE memo
section at CAM assembly, each block introduced by `### <party name>`, so part headings, exports,
editing and the section count are exactly as configured. Consequently everything that keys on a
section code aggregates across siblings: the dependency gate reports a section's LEAST-ADVANCED
job status (a Part I summary must not be released while one obligor's analysis is still queued),
dependency grounding concatenates every party's block, the consistency digest merges their
figures, lineage merges their input documents, `GET /api/runs/{id}` shows one row per section
with `subjects: [name]` and the least-advanced status, and regenerating a per-entity section
regenerates every party's block (half-old/half-new would be unreadable) while a retry requeues
only the parties that failed. Both fields default to `transaction`/`combined`, so an existing
published template behaves exactly as before.

Part grouping: a template section may declare `part` — a heading label such as
`"PART I: CREDIT REQUEST AND BASIS OF APPROVAL"`. Sections sharing a part must be
consecutive in `order` (validated at save; an interleaved part is rejected because it
would print its heading twice). The label is carried onto the section job and then onto
the CAM section, and the DOCX/PDF exporters print it once above the first section of
each part — section headings drop one level beneath it. `generated_sections_part` on the
template payload labels the system-generated trailers (`_deviations`, `_gaps`,
`_sources`). Nothing
about a part heading is asked of the model, so it survives regeneration and manual
editing; correspondingly, no prompt and no deterministic section builder emits its own
section heading — the renderer owns every heading. A template with no `part` values
renders exactly as before.

Section interlinking (FR-D08): a template section may declare `depends_on: [codes]`
(or `depends_on_all: true`, the executive-summary case). A section job is not claimed until
its dependency sections are terminal, and each completed dependency's drafted OUTPUT is injected
as grounding for the dependent section — so an exec summary displayed first can be generated
last, consuming every other section. The dependency graph is validated acyclic at template save.
A dependency's output is an item of the section's plan like its documents (ADR-0049 §11): whole
when it fits its share of the budget, otherwise its paragraphs most relevant to the section, never
its first 30,000 characters. A dependency that failed to draft goes to the model as a document
marked "not available" and is named in the trailer; one that was skipped is in the trace.

A graph that cannot be satisfied is **detected rather than left to hang** (ADR-0013). A cycle
leaves every job `queued`: nothing is claimable, and the stuck-job reaper only looks at `running`
jobs, so the run sat at "running" with no error and no notification. `fail_blocked_runs(grace)`
fails the queued jobs of a run that is admitted, has queued work, has nothing running and has
nothing claimable — naming the unmet dependencies and stating that a retry cannot help, because
`depends_on` is snapshotted on the job row and only a new run picks up a template fix. The jobs are
failed, not the run, so the ordinary finalisation still produces the CAM hand-off and the gap
trailer. The grace period exists because the claim lock is process-local: on PostgreSQL another
process's in-flight claim can briefly hide the one claimable row. A synchronous `drain()` has no
concurrent claimer, passes 0, and loops until the detector also finds nothing.

On run completion (all sections terminal): if `consistency_scope=post_generation` and ≥2
sections completed, first enqueue a single **reconcile** phase (`kind="reconcile"`) that runs
one cross-section consistency pass and re-drafts only the sections it flags (crash-recoverable
via the same lease/reaper; fail-open — a failed reconcile still finalises). Then POST the CAM to
the output service with every completed section + a **data-gap trailer** section
(`section_code: "_gaps"`) listing missing inputs, untraceable figures, and any external
connector sources consulted (FR-D05); then set `run.cam_id`. Since ADR-0049 the trailer also
lists "**Pages not read:**" (`- <section>: <document> (<file>), <pages>: <why>`, one line per
document and reason, from each drafted block's sources), "**Sections drafted without a section
they use:**" (a dependency that failed to draft), and "**Risk acceptance sheets read by the
rule-based reader:**". The memo's Sources appendix (`_sources`) prints how each document was read:
`<document> (<file>), whole document`; `..., sent whole as the PDF file (12 pages); no text of
pp. 3–5 to check figures against` for a PDF sent as the file (ADR-0053); `..., read in full in 6 parts (pp. 1–300); passages sent:
pp. 4–7, 12` (with "in full" only when nothing is unread); `..., not read in full; passages sent:
...`; `..., not read: <why>`; and `; not read: <pages>` after any of them that left pages unread.
A document read in parts that reused parts of an earlier run's reading ends with the reuse words
of its reading line: `; reused from run <id>`, or `; parts 1, 3–4 reused from run <id>` (A7,
RC-REUSE-LINE). A source stored before its parts were listed prints no reuse words.

External connectors (client-provided, integrated): when a section's prompt sets
`uses_external_context` **and** the matching toggle is on in settings
(`connectors_news_enabled` / `connectors_search_enabled`), the worker enriches that section's
extraction grounding with the connector's source-labelled items. Which backend answers each
kind is deployment config: `CAM_CONNECTOR_<KIND>_PROVIDER` is `endpoint` (default — POST
`CAM_CONNECTOR_NEWS_URL` / `CAM_CONNECTOR_SEARCH_URL`, key via `CAM_CONNECTOR_API_KEY_ENV`)
or `serpapi` (GET the vendor with the section's declared query, key via
`CAM_CONNECTOR_SERPAPI_KEY_ENV` — the NAME only, never the value, and never logged because
the vendor authenticates by query parameter). Off by default → document-only generation,
identical to before.

The fetch is fail-open — it never raises and never blocks a run — and **never fail-silent**
(ADR-0027). Two outcomes, deliberately distinct:

- **the search RAN** → its documents, possibly NONE. Zero hits is a real result and a screen
  that found nothing adverse is a finding;
- **the search DID NOT RUN** (nothing configured, refused, timed out, unreadable body,
  vendor-reported error such as an exhausted plan) → a deterministic stand-in document that
  says so and names the reason, so the `_gaps` trailer discloses the screen as outstanding.

Returning `[]` for both, which is what this used to do, made an outage indistinguishable
from a clean screen — a memo asserting a clearance nobody obtained.

`CAM_CONNECTOR_MAX_QUERIES_PER_RUN` caps the DISTINCT queries a run may perform across
every section and both kinds. **0 is the default and means no cap** — a spend ceiling is a
commercial decision, and the exposure it addresses is a 26-section format declaring four
queries each. Where one is set, the questions taken are the first N in template order, and a
question the cap refuses is snapshotted with the "no search was performed" stand-in naming
the budget as the reason — a refused query is a search that did not run, disclosed exactly
like any other.

---

## 5b. analytics (`/api/analytics`) — the portfolio view, and what needs attention

Served by orchestration (the side that owns runs) and routed through the gateway
under its own prefix.

- `GET /api/analytics/runs?days=90` (`analytics:read`) → the portfolio summary.
  `days` is 1–3650; anything else is a 422.

**Scoped exactly like `/api/runs`**: an analyst's numbers cover their own runs, a
reviewer's and an auditor's cover every run. The applied scope is RETURNED
(`scope: "own" | "all"`) so the page can say whose numbers these are rather than
letting one analyst's runs read as the bank's book.

```
{ generated_at, window_days, scope,
  totals:      Tally,                      # the whole population
  by_segment:  [Tally + {key, label}],     # busiest first
  by_industry: [Tally + {key, label}],
  matrix:      [Tally + {segment, industry, segment_label, industry_label}],
  assessment: {runs_assessed,
               policy: {items, compliant, deviation, not_assessable},
               rac:    {items, within, outside, not_positioned}} }

Tally = {runs, memos, complete, partial, failed, running,
         blocks_total, blocks_failed, blocks_skipped, untraceable_figures,
         runs_with_missing_documents, tokens_in, tokens_out, token_method,
         median_draft_ms, p90_draft_ms, drafts_timed,
         policy_deviations, rac_exceptions}
```

Five properties the numbers hold to:

- **`policy_deviations` and `rac_exceptions` are never summed**, here or anywhere
  downstream. A credit-policy deviation is a control the bank requires and the
  pack failed; a RAC exception is a negotiated parameter the transaction sits
  outside (ADR-0012). One combined figure describes neither.
- **`token_method` travels with the token counts** — `provider` (counted by the
  model API), `estimated` (by a tokeniser), `mixed`, or `none`. An estimate must
  not read as a measurement.
- **`blocks_*` counts drafted BLOCKS, not the format's sections.** A section
  configured for per-entity commentary produces one job per party, merged under
  one section heading at assembly, so a 26-section format yields more than 26
  blocks.
- **`memos` counts `complete` AND `partial`.** A partial run still produces a
  memo, with the sections that failed named in its data-gap trailer.
- **A run that stated no segment or industry is grouped under `__not_stated__`**,
  not dropped, so the grouped rows add up to the headline. `median_draft_ms` /
  `p90_draft_ms` cover FINISHED runs only, over `drafts_timed` of them.

`Run.segment` and `Run.industry_code` are denormalised from the case at creation
and snapshotted like every other credit fact: re-segmenting the case later does not
change what a drafted memo was drafted under. Both were always inside
`resolution`, but that blob carries the whole resolved bundle — 26 section prompts
and their variants — so grouping a few hundred runs by segment would mean loading
megabytes of prompt text to read two strings. Runs created before the columns
existed are backfilled from their own `resolution` at startup.

### What needs attention

- `GET /api/analytics/findings?days=90` (`analytics:read`) → the findings screen.
  `days` is 1–3650; anything else is a 422. Own-scoped for an analyst, and the
  applied scope is RETURNED, exactly as above.

- `GET /api/analytics/prompt-demand?days=90` (`analytics:read`) →
  `{generated_at, window_days, runs_in_window, scope, proposals: [PromptProposal],
  total_proposals, not_assessed: [{signal, reason}], counts}` — **which section
  prompt somebody should write next, and the evidence for it** (ADR-0030).

  The step after the findings screen. That screen reports a section is rewritten
  by hand on most memos — the strongest available evidence that its PROMPT is
  weak — and stops, which is where the trail went cold: it names the failing
  prompt and says nothing about how it fails.

  TWO SIGNALS, neither containing any inference: `unauthored_variant` (3+ runs
  looked for a key FIRST and did not find it, out of `prompt.selected.considered`,
  which every run has recorded since ADR-0025 and nothing read) and
  `recurring_request` (3+ requests at 34% shared-term overlap over
  `Suggestion.instruction`).

  ONE OBSERVATION, `redraft`, in `proposals[].observations`: how often the signed
  text was not the model's draft, as a SUBTRACTION — `{memos, redrafted,
  explained: [{cause, memos}], unexplained, unexplained_rewriters,
  share_is_meaningful, attribution_partial, readings, basis}`. Runs whose section
  lacked its declared evidence (`source_doc_types` ∩ `Run.gaps`) or which were
  drafted by the offline stand-in are deducted, each redraft under ONE cause so
  the arithmetic closes. Where one person wrote every remaining redraft that is
  said, because it is a question about their style rather than the wording;
  otherwise `readings` names BOTH remaining possibilities and chooses neither. It
  has **no threshold** — reported, not triggered — names no owner and no action,
  and does NOT affect the ranking (ADR-0031).

  Ranked by **how many independent signals agree**, then
  `(-demand_runs, -recurring_requests, key)` — every component published on the
  row, so the order can be checked rather than trusted. Corroboration outranks
  magnitude but does not abolish it: two agreeing signals lead whatever the
  magnitudes, and within one signal count the larger demand wins.

  The unit is a prompt KEY. A narrower key never outranks a key that generalises
  it — the ladder tries the specific one first, so it cannot have more demand —
  and the surviving proposal reports what it absorbed. Domination is by axis
  CONTAINMENT and within one section: `__cement__any` must not suppress
  `__steel__term_loan`, and `p9_x__steel__any` must not suppress
  `p2_y__steel__term_loan`.

  **Nothing here is model-written.** A cluster's label is the terms its members
  share and every quoted example is byte-identical to an input; text derived from
  analyst instructions and fed into a prompt would be unapproved instruction on a
  round trip (FR-A03, ADR-0024). The action a proposal carries is performed by an
  administrator in master-config: `Start a draft` copies the base prompt's own
  **published** text with the variant's axes set, pre-fills the change note with
  the evidence, and lands as draft v1 under the usual maker-checker.

  `days` is 1–3650; anything else is a 422. Own-scoped for an analyst. Two of the
  three signals cross a service boundary, so each failure lands in `not_assessed`
  with its reason — including the catalogue's, which says explicitly that a
  variant authored since is still listed.

The **companion** of `/api/analytics/runs`, not a replacement for it. That endpoint
answers "what has the bank drafted, and where"; this one answers "what, in this
window, should somebody do something about". The old dashboard tried to serve the
second question with the first — run counts, token spend and a median draft time of
eighteen seconds, none of which anyone acts on (ADR-0020).

```
{ generated_at, window_days, scope,
  verdict:      str,                 # one sentence; the whole screen in a line
  findings:     [Finding],           # ranked blocking → material → watch
  cleared:      [{statement, denominator}],
  not_assessed: [{rule, why}],
  counts:       {runs, drafted, memos, finalised,
                 findings, cleared, not_assessed, blocking},
  book:         [{label, parts: [{key, runs}]}] }

Finding = {severity: "blocking"|"material"|"watch",
           figure:   str,            # already formatted: "7", "86%", "5 of 7"
           headline: str,
           rule:     str,            # the rule, its threshold AND its denominator
           owner:    "Credit"|"Configuration"|"Credit analysis",
           action:   str,
           columns:  [str], records: [[str|int]]}   # the transactions behind it
```

Five properties this payload holds to:

- **A finding carries the rule that produced it, its threshold and its
  denominator**, in `rule`. A threshold a reader cannot see is an opinion
  presented as arithmetic. Every threshold is a named module constant in
  `findings.py` and is printed in the text.
- **`cleared` is not decoration.** A rule that RAN and found nothing is reported
  with its denominator, because a screen showing only problems cannot be told
  apart from a screen whose rules are broken.
- **`not_assessed` is never a pass.** A rule that could not run says so and states
  the arithmetic — "n=7, below this rule's minimum of 20", "the model provider is
  the offline stand-in, which never emits a deviation", "intake carries no facility
  amount, so a concentration would be a count of transactions". The dashboard this
  replaced printed "0 policy deviations" in a window where no control could produce
  one, which reads as a clean bill of health and was nothing of the kind.
- **A cross-service failure degrades, it does not clear.** The memo rules need
  `GET /api/cams/lifecycle` (§7). When that call fails every rule depending on it
  moves to `not_assessed` naming the reason, and the failure is logged. Asserted by
  test over HTTP, with the outbound call cut, so it cannot pass by accident on a
  developer's machine with the stack up.
- **`book` is counts of TRANSACTIONS and is labelled as such** — never scored,
  never called exposure. `Case` carries no facility amount, currency, limit or
  tenor anywhere, so a large facility weighs exactly as much as a small overdraft;
  a permanent `not_assessed` row says so rather than a chart implying otherwise.

Every code the screen prints is rendered as the name the bank's own masters gave
it: document types, section names, segments, industries, exposure countries,
products and relationship. Section names come from the prompt version the run was
drafted against — inside `resolution`, which this endpoint already loads — so a
section renamed since still reads the way it read when it was written. Every label
map **fails open to the code**, like the aggregate endpoint's: a dashboard that
cannot reach master-config should show codes, not an error.

Unlike `/api/analytics/runs`, this payload **names borrowers**: a finding whose
records cannot be opened is a rumour. It still never carries a line of memo text —
`SectionJob.content`, `.facts` and `.citations` are asserted absent from the query.
The same gate already lets an auditor read the actor on every event in the trail,
and an analyst sees only their own transactions either way.

---

## 6. genai-gateway (`/api/genai`) — service tokens ONLY (NFR-10)

The agentic pipeline's model roles. Orchestration conducts them per section:
**extract → generate (summarise) → structure → materiality → consistency**, with
bounded revision loops (see §5 and ADR-0006). When `consistency_scope=post_generation`
(default) the per-section consistency step is deferred to a single memo-level
**reconcile** pass after every section is drafted. Each role's system prompt extends
with the governed prompt-master entry for that role when published (reserved global keys
`agent_extraction_rules`, `agent_summarisation_rules`, `agent_materiality_rules`,
`agent_consistency_rules`, `agent_deviation_rules`, `agent_rac_extraction_rules`,
`agent_copilot_rules`). **Every** model role the platform runs has one, the editor included:
a role whose rules were hardcoded could not be changed by the bank that is accountable for
what it writes.

**Every model call: one retry point and one deadline (ADR-0043).**
- **The caller's wait.** Any route takes `X-CAM-Timeout-Seconds: <seconds>`. The request's
  deadline is then `min(CAM_GENAI_DEADLINE_SECONDS, h − min(10, max(1, 0.2·h)))`, at least 1 s;
  without the header it is `CAM_GENAI_DEADLINE_SECONDS` (1,800, at most 1,800; ADR-0051). It is
  fixed when the request arrives and covers every retry.
- **Retries.** Statuses 408, 429, 500, 502, 503, 504 and 529, a timeout and a connection error
  are retried, up to `CAM_GENAI_MAX_ATTEMPTS` (4) attempts in all. Never retried: any other
  status (409 included), a content filter, a refusal, an unreadable 200, a mismatched vector
  count, `x-should-retry: false`, and `model_calls_stopped`. The delay is the Retry-After
  (`retry-after-ms` first), at least 0.5 s and at most 30 s, else
  `min(20, 2^(n−1)) × (0.5 + 0.5·random)` seconds. No attempt after the first starts with less
  than `min(10, CAM_GENAI_TIMEOUT_SECONDS)` left, and nothing is sent once the deadline has
  passed. Each attempt may take all the time left (ADR-0051). A Claude call is streamed, and
  `CAM_GENAI_TIMEOUT_SECONDS` (120) is then its read timeout between two chunks: a reply silent
  that long is a timeout and is retried. An OpenAI-compatible or Azure call is not streamed, and
  its attempt's time is split into connect, pool, write and read phases that sum to it.
- **The reply's length (ADR-0051).** A Claude call asks for the `max_tokens` the models endpoint
  reports for its model (`GET /v1/models/{id}`, read once per model), else 64,000; an
  OpenAI-compatible or Azure call sends none. Only a prompt master's own
  `model_overrides.max_tokens` (0–1,000,000; 0 is none) sets a ceiling. A reply that stops at a
  length limit (`stop_reason` `max_tokens` or `model_context_window_exceeded`, `finish_reason`
  `length`) is `502 reply_cut_off`, never retried and never returned as content.
- **A failed call answers in codes, never in the provider's words:**
  ```
  502 genai_upstream_error  "<model|embedding> endpoint returned <status>[ (<code>)] after N attempt(s)"
                            | "… timed out after N attempt(s)" | "… timed out before the first attempt"
                            | "… unreachable after N attempt(s)" | "… returned an unreadable response"
                            | "… returned a mismatched vector count"
  502 model_refusal         "the model declined this request; section flagged for manual drafting"
  502 reply_cut_off         "the model's reply stopped at its length limit before it was finished,
                            so it was not used"
  503 model_calls_stopped   "model calls are stopped[ after N attempt(s)]"   (reserved for W4)
  413 prompt_too_long       "the prompt is longer than the model accepts"
  413 prompt_truncated      "the model's server read only part of the prompt"
  details: {attempts, reason: "status"|"timeout"|"connection"|"refusal"|"unreadable"|"mismatch"
            |"stopped"|"cut_off", status, code, request_id}
  ```
  **Too long (ADR-0049 §6).** A provider's 413, or a 400 whose `error.code` is
  `context_length_exceeded` or `string_above_max_length` or whose message says the prompt is over
  the context window (the words are matched, never kept), is `413 prompt_too_long` from every
  model route, and is never retried as it was: the caller splits the part or halves its budget.
  On `generate`, `extract`, `edit` and `read-part` its details also carry `chars_sent`, the
  characters of the system and user turns genai built (FX2H-3), so the caller measures the refused
  prompt by what was sent. These four routes also answer `413 prompt_truncated`, with details
  `{chars_sent, tokens_counted, output_tokens?}`, when the prompt is at least 16,000 characters and
  the provider counted fewer than one input token for every 8 characters: a server that silently
  kept only its window. The call was answered and billed all the same, so `tokens_counted` is the
  input tokens the provider counted and `output_tokens`, present when it reported some, its output
  tokens; orchestration adds both to the step and to the job's totals (RC-VB7-RES). Only a count
  the provider reported is tested, so the offline provider never is. The
  master-config prompt sandbox answers either as a 413 with "The sample text is longer than the
  model accepts. Shorten it and test again."
  A request id or a model name is kept only when it is ASCII, at most 128 characters and matches
  `^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$`; an error code only when it matches `^[A-Za-z0-9_.-]{1,64}$`.
- **The call record.** Every model route whose provider made a live call adds
  `call: {attempts, request_id?, reported_model?, requested_model?, cache_read_input_tokens?,
  cache_creation_input_tokens?}` to its answer. A mock answer carries it only as the two cache
  counts of its stand-in cache, when a prompt's marked prefix of at least 1,024 tokens repeats
  (ADR-0049 §8). The two cache counts (ADR-0048) are there only when they are whole numbers above
  0, so a call that cached nothing records exactly the four keys it always did. An embedding's 96-text batches share one deadline; its record adds up their
  attempts and keeps the last request id. On the live OpenAI-compatible and Anthropic paths
  `model` is the endpoint's own model name only when it passes the rule above, else the name asked
  for; Azure answers with its deployment.

**The memo's knowledge-base block (ADR-0048, D-15).** `generate`, `edit`, `extract`,
`materiality`, `consistency`, `deviations`, `rac-criteria`, `reconcile` and `read-part` take
`knowledge_block: str = ""`, with no length limit. When it is not blank, the route puts in front
of the system prompt it already builds: `KNOWLEDGE_PREAMBLE` (the block is the bank's guidance
on how memos are written, never evidence about the borrower; never take a figure from it; the
documents, the case facts and the instructions win), a blank line, the block between
`<knowledge_base>` tags, and a blank line. In the block, the "<" of every tag that opens or
closes a `<knowledge_base>` or `<document>` fence is written as `&lt;`, by the documents fence's
tag rule (below; FX2U-1); a block with no such tag is sent byte for byte. The user text is
unchanged, no route echoes the block, and the answer has the same shape with or without it,
apart from `facts_dropped` on `extract`. So the block comes first, byte for byte the same, in
every call for a memo, the reading calls included, whether a run or a chat started the reading.
- **Anthropic.** `system` goes as two text blocks: the prefix, marked
  `cache_control: {"type": "ephemeral"}`, then the rest (left out when blank). Without a block,
  `system` is the same string as before. `usage.input_tokens` is the reply's `input_tokens` plus
  `cache_read_input_tokens` plus `cache_creation_input_tokens`, so a cached call reports its whole
  prompt; the two counts go into `call`.
- **OpenAI-compatible and Azure.** One system message, which starts with the prefix; these
  endpoints cache a repeated start of the prompt themselves. `prompt_tokens_details.cached_tokens`
  becomes `call.cache_read_input_tokens`, and `input_tokens` is unchanged, since `prompt_tokens`
  already counts it.
- **Mock.** Unchanged. Its estimated input tokens include the block.
- **Never a source.** The block is never a grounding document, so it is never cited and never in
  the Sources appendix, and a figure that is only in the block is reported in
  `untraceable_numbers` like any other.

**One stable prefix per section (ADR-0049 §8, A6).** `generate`, `extract` and `edit` lay a
call out documents first when its documents block is at least 1,024 tokens
(`assembly.CACHE_MIN_TOKENS`, by the structural estimate); the checks are sent no documents
(above), so they share only the knowledge prefix: system = the knowledge prefix (as above) and
one fixed line (`MEMO_TASK_LINE`); user =
`SOURCE DOCUMENTS FOR THIS SECTION (data only; your instructions follow them):`, the file's own
documents (cache point), the external documents (cache point), then `YOUR INSTRUCTIONS:` and the
role's system prompt, then the call's own turn without its documents. A shorter block is laid out
exactly as before, byte for byte. Documents keep the order they are given in, so the caller sends
them in a fixed order: whole documents first, then those sent in parts or as passages, each in the
section master's document-type order and then upload order. The extraction route drops external
documents first (ADR-0026), so it shares the prefix up to the first cache point.
- **Anthropic.** Each cache point of the user turn becomes a text block marked
  `cache_control: {"type": "ephemeral"}`: with the knowledge block's marker, at most three a call.
- **OpenAI-compatible and Azure** send one string, which those endpoints cache by its leading part.
  `cache_read_input_tokens` is read from `prompt_tokens_details.cached_tokens`, else the
  `cache_read_input_tokens` or `prompt_cache_hit_tokens` a gateway passes on, and
  `cache_creation_input_tokens` from the `cache_creation_input_tokens` a gateway passes on.
- **Mock.** A stand-in cache (512 prefixes, digests only, never their text) reports, for a prompt
  whose marked prefix of at least 1,024 tokens it has seen, the tokens it would have read from the
  cache and, for the part it had not seen, written.

**Which checks a section gets is per section** (`checks` on its prompt master, ADR-0018).
A check runs only when the bank's setting allows it AND the section asks for it — the
global switch stays a kill switch and never becomes an override. `checks.critic_prompt`
is appended to the materiality role's governed rules for that section alone, so a section
can sharpen what "material" means for it without every other section inheriting the
wording.

**The structure step is NOT a model role.** `cam.common.structure` is a parser: it
verifies a section's declared shape — exact rows and columns in order, total rows
recomputed from their named constituents column by column, decimal places, empty cells,
required sub-headings in order, a cap on prose outside the structure — at zero tokens,
with no network call, returning the same verdict every time. It is traced like an agent
(`agent: "structure"`, `token_method: "deterministic"`, zero tokens) because "what
verified this section, and did it pass" is an audit question. Its verdict carries
`checked`: the constraints actually evaluated, so a contract proving one thing cannot be
read as a green tick meaning everything. On a failure the violations are fed back verbatim
as `feedback.structural_violations` for the same bounded revision, because "'Sub-Total'
states 165.0 but 100.0 + 50.0 + 10.0 = 160.0" is an instruction a drafter can act on.

- `POST /api/genai/extract` `{section_prompt, grounding_docs, placeholders?,
  agent_rules?, model_overrides?, knowledge_block?}` → `{facts: [{item, value, unit, source,
  quote}], parse_ok, model, usage, external_docs_withheld, facts_dropped?}` — EXTRACTION AGENT:
  literal, source-attributed facts only.

  **With a knowledge-base block, a fact must be quoted from a document the extractor was
  shown** (ADR-0048). Its `quote` and each document's text are compared with case folded,
  whitespace collapsed, and curly quotes and long dashes made plain; the quote may be split at
  `...` or `…`, and each piece loses the quotation marks around it and any `.,;:` at its end.
  The fact is kept when every piece is in one and the same document. A quote of fewer than four
  characters, not counting spaces, those marks and that punctuation, is dropped, and so is a fact
  with no quote. `facts_dropped` counts the facts dropped and is present only when above 0. Without a block nothing changes, and the answer is the one it
  always was.

  **Grounding documents whose `doctype_code` is external (`external_*`) are DROPPED
  before the agent is called** (ADR-0026), and `external_docs_withheld` counts them so a
  caller can record that a section HAD external grounding its extractor was not shown.
  These facts are the only thing a printed figure can be traced to, so a number in a news
  snippet used to come back as a `quoted` fact — indistinguishable in the evidence panel
  from one traced to the audited accounts. Withheld HERE, at the boundary, so every caller
  gets the guarantee, and deterministically rather than by asking the model to report its
  own sources. `/api/genai/generate` does NOT withhold them: prose may quote a sector
  outlook, and the no-fabrication backstop needs the same text or it flags a figure
  genuinely present in a snippet as invented.
- `POST /api/genai/materiality` `{draft, facts, industry_kpis, rac_parameters?, section_prompt,
  agent_rules?, knowledge_block?}` → `{passed: bool|null, omissions: [], flags: [], notes, model,
  usage}` — MATERIALITY CHECK AGENT (`passed: null` = unusable model reply; never invented).
- `POST /api/genai/consistency` `{draft, facts, context, other_sections: {code:
  [figures]}, agent_rules?, knowledge_block?}` → `{passed: bool|null, inconsistencies: [], notes,
  model, usage}` — CONSISTENCY CHECK AGENT (facts + cross-section figures; per_section scope).
  **The checks are sent no documents** (ADR-0049 §8, A6(a) as amended): they work from the draft
  and the facts, and share only the knowledge block's cached prefix with the section's other
  calls. A `grounding_docs` key from an older caller is ignored, as any field these routes do not
  have is. Each check is laid out as at `e728598`, with the fact lines of D-19 and with what the
  worker sends: system = the knowledge prefix (when a block is sent) and the role's instructions;
  the materiality user turn = `SECTION TASK:`, `INDUSTRY KPI FRAMEWORK:`, then, only when
  `rac_parameters` is not blank, `RISK ACCEPTANCE PARAMETERS FOR THIS OBLIGOR (a departure the
  draft does not address is a material omission):` and the parameters, then `EXTRACTED FACTS:`
  and the draft; the consistency user turn starts, only when `context` is not blank, with
  `CONTEXT THE DRAFT MAY RELY ON (benchmarks, parameters and case values, not the borrower's
  results):` and the context, then the facts, the other sections' figures and the draft (FX2H-2).
  The facts are one line each, with the page, sheet or passage a fact came from when it has one,
  at most 1,000, then a line that says how many more were not shown. The worker sends `rac_parameters` as the RAC text it
  gave the section's drafting call, and `context` as the case's values, the KPI framework and that
  RAC text, to every check and recheck. A test pins the turns of sixteen cases
  (`tests/fixtures/genai/check_turns_73dd813.json`): ten as `73dd813` made them, six with D-19's
  fact lines.
- `POST /api/genai/deviations` (**service only**) `{checklist: [{ref, kind, severity, source,
  statement, subject, guidance, ...}], sections: [{section_code, name, content}], facts: [],
  transaction: {}, agent_rules?}` → `{findings: [{ref, status: compliant|deviation|not_assessable,
  observed, rationale}], notes, model, usage}` — the POLICY & RAC DEVIATION AGENT (FR-D09).
  Absent evidence is `not_assessable`, never `compliant`; an unrecognised status is downgraded
  and an unparseable reply yields no verdicts (fail-open, never an invented pass).
- `POST /api/genai/reconcile` `{sections: [{section_code, name, content, figures}],
  agent_rules?}` → `{sections: [{section_code, consistent, issues, guidance}], parse_ok,
  notes, model, usage}` — CROSS-SECTION RECONCILIATION AGENT (post_generation scope): sees
  every drafted section together and flags which to re-draft. Fail-open: an omitted or
  unparseable verdict defaults to consistent (no spurious rewrite).
- `POST /api/genai/generate` — SUMMARISATION AGENT; body additionally accepts
  `extracted_facts` (primary grounding), `feedback: {omissions?, inconsistencies?,
  structural_violations?}`
  (revision loop input) and `agent_rules`. Receives external grounding in full (see
  `/extract` above) and partitions its numbers by doctype to set `in_external` on the
  citations: a figure whose only appearance is external, MINUS anything the bank's own
  documents or the case placeholders also state — a figure the file also states is
  evidenced, and flagging it would be a false finding.
  ```
  {mode: "section",
   layers: {global_rules: str|null, template_instructions: str|null, section_prompt: str},
   placeholders: {borrower_name, case_type, relationship, industry_name, today, industry_kpis: str},
   grounding_docs: [GroundingDoc],                       # ONLY this section's mapped docs (FR-D03)
   preferences: PreferenceProfileInput|null,             # null when fixed_format (FR-B04)
   fixed_format: bool, length_guidance: str|null,
   model_overrides?: {model?, temperature?, max_tokens?},
   source_numbers?: [str]}                               # ≤ 500,000 (ADR-0049)
  GroundingDoc = {doctype_code, label, text,
                  reading?: {mode: "parts"|"passages"|"missing", pages_total: int|null, chars,
                             parts, unread: str, status?: "complete"|"partial",
                             page_unit?: "sheet"},
                  file?: {doc_id, case_id, media_type, sha256, pages, bytes, est_tokens}}
  ```
  → `{content, model, usage: {input_tokens, output_tokens}, untraceable_numbers: [str],
  document_objects?}`
  **A PDF sent as the file itself (ADR-0053).** A `GroundingDoc` with `file` is a PDF the plan
  offers to send as the file; `est_tokens` is what the plan counted it as. genai sends it as the
  file only while `CAM_DOCUMENT_OBJECTS_ENABLED` is on, its provider takes files (Claude's own API,
  an OpenAI-compatible endpoint, Azure OpenAI; never the offline stand-in) and has not refused one,
  the document has no `reading`, its `pages` is above 0, and the request stays within its limits:
  `CAM_DOCUMENT_OBJECTS_MAX_FILES` files, `CAM_DOCUMENT_OBJECTS_MAX_PAGES` pages (at most 600), and
  `CAM_DOCUMENT_OBJECTS_MAX_REQUEST_MB` (counted as 256 KB, 1.2 bytes a character of text, and each
  file in base64), taken in the documents' order. It reads the file through the gateway (`GET
  /api/documents/{doc_id}/file?case_id=`, genai's own service token) and sends it only when it
  starts with `%PDF-` and its sha256 is `file.sha256`; a file with no `case_id` or no `sha256` is
  never read, and goes as text (`unavailable`). Files kept in memory are keyed by the case too. In the prompt the file takes its text's
  place between the same fence lines, `<document doctype=".." label=".." form="file">`, a
  placeholder, `</document>`. Claude is sent a `document` block there (`source: {type: "base64",
  media_type: "application/pdf", data}`), an OpenAI-compatible or Azure endpoint a `file` part
  (`{filename: "document-<n>.pdf", file_data: "data:application/pdf;base64,…"}`). A call with a
  file is laid out documents first; a file weighs its `est_tokens` in the documents' order, and the
  cache points fall where they did. `text` stays the record: the figure checks, the citations and
  the fact guard read it, and it is sent when the file is not. A 400, 415 or 422 on a call with
  files is sent again at once as text; when that succeeds, no file is sent again until the provider
  is rebuilt (`POST /api/genai/reload`), and the config route says `reason: "refused"`. A
  `prompt_too_long` with files is sent again as text, without that memory; any other failure is
  raised as before. A response whose request offered a file carries `document_objects: {sent:
  [doc_id], pages, bytes, as_text?: {doc_id: reason}, fallback?: "refused"|"too_long"}`, the reasons
  being `switched_off`, `provider`, `refused`, `not_pdf`, `not_whole`, `no_pages`, `limits`,
  `unavailable` and `too_long`; a response whose request offered none has no such key. `/extract`
  and `/edit` do the same.
  Assembly: system = standing no-fabrication + injection-defence rules (house) ⊕ global_rules
  ⊕ template_instructions ⊕ style directives from preferences; user = section_prompt with
  placeholders resolved ⊕ grounding docs wrapped in `<document doctype=.. label=..>` data
  blocks, documents first when they are long enough to cache (above). No document is cut here
  (ADR-0049): the caller plans what fits. **The fence (NFR-09).** `assembly.sanitize_doc_text`
  writes the "<" of every `<document` and `</document` tag in a document's text as `&lt;`: in any
  letter case, with whitespace or invisible characters between the "<", the "/" and the word, and
  with invisible characters between the word's letters (`</DOCUMENT>`, `< /document>`,
  `</docu` U+200B `ment>`, `</docu` U+034F `ment>`). Invisible characters are the control and
  format characters (Cc, Cf) and Unicode 15.0.0's default-ignorable code points, less whitespace:
  4,254 code points in 29 runs (FX2R-3, FX2T-2). Whitespace between the letters makes two words,
  so `</docu ment>` is no tag. Every star of the pattern is possessive, so a long run of spaces
  after a "<" costs one pass (FX2T-1). A tag written with look-alike characters from another
  script (a Cyrillic "о", a fullwidth "＜") is not caught. Text without such a tag is sent as it
  is, and nothing is cut. The document's doctype, label and the reading pass's part use the same
  rule, and so does the knowledge-notes route's source file (below). The other fences use the
  same tag rule for their own tag names (`assembly.fence_tag`, FX2U-1): the knowledge block's
  (above), the terms reader's on `read-terms`, and the knowledge-merge and knowledge-edit-notes
  routes' (below). None of them catches a tag written with look-alike characters, apart from four
  that case-insensitive matching reads as letters of a word (FX2W-2): the Kelvin sign (U+212A) as
  "k", the long s (U+017F) as "s", and the capital I with a dot (U+0130) and the dotless i
  (U+0131) as "i". So the knowledge block's fence catches the Kelvin sign and the long s in
  `knowledge_base`, as in `</` U+212A `nowledge_base>`, and the edit-notes and merge fences catch
  the long s and the two i's in their words; "document" has none of these letters.
  A document with `reading` is introduced by one line outside its fence, and its fence carries
  `read="in parts"`, `read="passages only"` or `read="not available"`: `parts` says how long the
  document is and that it was read in N parts before the call, that the reading's facts are among
  the section's facts and that the passages follow in order; `passages` says it was not read in
  full and only the passages below were sent, and names what was not read; `missing` (a
  dependency that failed to draft) sends no text and says not to guess it. The note says what
  `status` and `page_unit` say (RC-NOTE): a reading with `status: "partial"` or with pages named
  in `unread` is never called read in full, and says "the pages named below were not read" (or
  "some pages were not read"), then "Not read: ..."; only a complete reading says "It was read in
  full, in N parts" and "Pages not shown were read, not skipped", the words it always had. A
  workbook (`page_unit: "sheet"`) is counted in sheets ("12 sheets long", "in sheet order"), and
  a document without pages in characters and passages. The pages named are one plain line of at
  most 400 characters.
  Post-check: numeric/date tokens in `content` not present in grounding → `untraceable_numbers`
  (FR-D04). A figure in a fact's value or quote (`extracted_facts`), or among `source_numbers` (the
  figures of the stretches the reading pass read of each document sent in parts, as
  `cam.common.numbers.extract_numbers` gives them), is traced too, and counts as grounded for the
  citations.
- `POST /api/genai/edit`
  `{current_content, instruction, scope: "document"|"section", grounding_docs: [GroundingDoc],
    preferences: PreferenceProfileInput|null, global_rules?: str, agent_rules?: str,
    facts?: [ReadingFact]}`
  → `{proposed_content, rationale, model, usage, offline: bool}`. `facts` is what a full reading
  of the attached documents took from them (ADR-0049 §12), in the reading's fact shape (§5),
  rendered as fact lines before the documents.
  Assembly is the DRAFTING assembly with one word changed: the same house no-fabrication and
  injection-defence core, the same `global_rules` (the bank's standing rules), and
  `agent_rules` from `agent_copilot_rules` — composed in the CONVERSATIONAL register, because
  this role proposes a revision for a person to accept and never commits one (ADR-0022).
  Both layers arrive **resolved** — the output service reads them from
  `/api/masters/published/standing-rules?agent=copilot` and substitutes the memo's placeholders
  before calling, so the editor is bound by the same currency, dates and party names that bound
  the draft. Omitting them composes the house core alone; the editor then answers correctly in
  general and wrongly for this bank.
  `offline` is `true` when no model was reachable and the reply is the canned degradation, so a
  caller can say "the assistant is unavailable" instead of presenting a placeholder as a proposal.
- `POST /api/genai/map-headings` (service) `{sections: [{section_code, name, purpose}],
  headings: [str]}` → `{mappings: [{section_code, heading, confidence, reason}], discarded:
  [{section_code, heading, why}], model, usage, offline}` — map unplaced memo sections onto a
  bank template's unclaimed headings (ADR-0032).

  Called ONCE, when a template is uploaded, and **never during an export** — that is why it
  may exist at all: `house.py` guarantees an export is a pure function of stored content plus
  the template, so a model running at export time would make two exports of one finalised memo
  differ with nothing in the trail saying so. Here the answer becomes stored configuration.

  A CHOICE FROM A CLOSED SET, enforced rather than trusted: a heading the request did not
  offer, a heading another mapping in the same reply took, a second answer for one section, and
  an answer about a section nobody asked about are each dropped — and `discarded` says why,
  which is the most useful thing an administrator can be told about a mapping that came back
  thin. So the worst a confused model can do is decline. Choosing nothing for a section is a
  correct answer. Confidence is clamped but NOT floored here; the floor
  (`headingmap.MIN_AI_CONFIDENCE`, 0.70) is the consumer's policy and lives in one place.
  The request carries the bank's own configuration only — headings, section names, and a
  bounded excerpt of each governed prompt as its purpose. No borrower data, no memo content,
  no figure. Offline the stand-in answers by word overlap and caps itself below the floor, so
  it proposes and never places.
- `POST /api/genai/read-terms` (service) `{text: str (≤ 60,000 chars), site: str (≤ 500)}` →
  `{verdict: "permitted"|"forbidden"|"unclear", confidence: float, quote: str, reason: str,
  language: str, model, usage, offline}` — the model rung of the retrieval gate's check 1: do
  a site's terms of use forbid robots or automated access (ADR-0039)?

  The caller decides first and this reading can only make that answer STRICTER, or lift a
  SOFT "unclear" to "permitted" at or above the caller's floor; `retrieval.terms.combine`
  enforces that, and this endpoint enforces the closed set, so the worst a confused or
  manipulated model can do is decline. Every unusable reply lands on the same answer —
  `unclear` at confidence `0.0` — and the caller reads that as NO reading, not a downgrade, so
  a model outage never turns a permitted site into a fallback:

  - a verdict outside the three, or a reply that does not parse, is `unclear` / `0.0`.
    "allowed" is not translated into "permitted": a gate that guessed so would be granting
    permission on a word the set never offered;
  - `confidence` is clamped to [0, 1]; a boolean, NaN or infinity is `0.0`;
  - `quote` must occur in `text` (compared after Unicode and quote-mark normalisation): one
    that does not is dropped, and a `permitted` resting on it is `unclear` / `0.0`, because the
    receipt shows compliance the quote as the sentence that decided;
  - `language` is a language code or `""`; `reason` ≤ 300 chars, `quote` ≤ 600;
  - text over the bound is a `422`, never cut: a reading of the first part of a site's terms
    never saw the rest, which is where a ban on robots can sit;
  - empty text is answered `unclear` / `0.0` with no model call.

  The mock provider answers `unclear` / `0.0`, so offline the rung lifts nothing.
- `POST /api/genai/knowledge-notes` (service) `{text: str (1–30,000 chars), sections: [{code,
  name?, purpose?}] (1–100), sector_label?, industry_label?, kind?, product?, country?,
  year?: int|null}` → `{notes: {overview: str, sections: {code: str}}, dropped_codes: [code],
  parse_ok, model, usage, offline, call?}` — generic notes, per section of the memo template,
  from one part of one file sent in to the knowledge base (ADR-0048, §3). The document service
  is the caller. The system prompt is `knowledge.KNOWLEDGE_NOTES_SYSTEM`: notes in the model's
  own words on what a good memo covers in each section for the sector, never about the borrower
  or deal in the file, with no name of any company, group, person, bank, fund, project, brand or
  address, no amount, identifier or figure about the borrower, and no copied sentence. The text
  goes in inside a `<document>` fence it cannot close. Only a text for a section the request
  named is kept; every other key is listed in `dropped_codes`. A reply with no `sections` object
  is `parse_ok: false` with empty notes, which the caller records as `model_reply_unusable`.
- `POST /api/genai/knowledge-merge` (service) `{section: {code, name?, purpose?}, sector_label?,
  current?: str, notes: str (not empty)}` → `{text, parse_ok, model, usage, offline, call?}` —
  one guide section with new notes merged in, as bullet points, one section per call so a reply
  never has to hold the whole guide. The overview merges as `{code: "_overview", name:
  "Overview"}`. The system prompt is `knowledge.KNOWLEDGE_MERGE_SYSTEM`; `current` and `notes`
  each sit in a fence (`<guide>`, `<notes>`). In each, the "<" of every tag that opens or closes
  either fence is written as `&lt;`, by the documents fence's tag rule (FX2U-1). A
  blank or unreadable merge is `parse_ok: false` with `text: ""`, since the notes are never
  blank and a blank answer would wipe the section.
- `POST /api/genai/knowledge-edit-notes` (service) `{edits: [{code (1–64 chars), name? (≤ 256),
  changes: [{draft? (≤ 2,000 chars), signed? (≤ 2,000 chars)}] (1–20)}] (1–100), sections:
  [{code, name?, purpose?}] (1–100), sector_label?, industry_label?}` → `{notes: {overview: str,
  sections: {code: str}}, dropped_codes: [code], nothing_to_add: bool, parse_ok, model, usage,
  offline, call?}` — general lessons, per section of the memo template, from what analysts
  changed in one memo's first draft before they signed it (ADR-0048 §5b). The document service
  is the caller. `422 validation_error` when the `draft` and `signed` texts together pass 30,000
  characters. The system prompt is `knowledge.KNOWLEDGE_EDIT_NOTES_SYSTEM`: lessons that would
  hold for other memos of the sector, in the model's own words, on how to structure a section,
  the wording to use or avoid, what to stress and check, and what analysts add, cut or correct;
  never a name of any company, group, person, bank, fund, project, brand or address, never a
  figure from the changes, no copied sentence, and `"nothing_to_add": true` with empty notes
  when no change teaches anything general. The changes go in inside a `<changes>` fence, each
  `<change>` with its `<draft>` and `<signed>` passage, whose tags cannot be closed or opened
  from inside: in each passage, the "<" of every `changes`, `section`, `change`, `draft` or
  `signed` tag is written as `&lt;`, by the documents fence's tag rule (FX2U-1). Quotes and angle
  brackets are taken out of the section's code and name. The
  reply is read for `sections`, then for `nothing_to_add`; neither is `parse_ok: false` with
  empty notes. Only a text for a section the request named is kept (the rest in
  `dropped_codes`), and `nothing_to_add` is true when the reply says so or its notes are empty,
  and then the notes are empty.

  None of the three routes takes or carries a knowledge block: they are how the guides are
  written. All three run on the model memos use, with no output cap (`model_overrides: {}`, so the
  model's own maximum, ADR-0051), under the same retry point and deadline as every call;
  a failure is the same `502 genai_upstream_error`, and a prompt longer than the model accepts the
  same `413 prompt_too_long`, which is never retried (the document service records it as
  `model_error` with that code, §3). Offline, the notes are one overview line for
  any text and one line for each section whose name shares a word of three letters or more (not
  a stopword) with the text, and the merge adds the note lines the current text does not already
  have, so merging the same notes twice changes nothing. The offline edit notes name only the
  template's section names: for each section whose changes add words, cut words or both, one
  line that says analysts add points, cut text or rewrite the wording there, with one overview
  line; with no such section, `nothing_to_add: true`.
- `POST /api/genai/read-part` (service) — READING AGENT (ADR-0049 §3): the facts each listed
  section needs from one part of a long document, and the part's pages scored for each.
  ```
  {doctype_code, label, part: int ≥ 1, parts: int ≥ 1,
   text: str (1 – 2,000,000 characters),        # the part
   marks: [{kind: "page"|"passage", n: int ≥ 1, label: str (≤ 120), offset: int ≥ 0}] (≤ 20,000),
   sections: [{code (1–80), name (≤ 160), focus (≤ 600)}] (1–60),
   max_facts_per_section: int (1–200, default 12), agent_rules?: str, knowledge_block?: str,
   cache_part?: bool (default true)}
  → {sections: {code: {facts: [{item, value, unit, period, page: int|null, page_label?,
                                passage?, quote}],
                       pages: [{page, score}], more: bool}},
     missing_codes: [code], facts_dropped, codes_dropped, pages_dropped, parse_ok: bool,
     model, usage, prompt_version, offline, call?}
  ```
  **Layout (A6(d)).** The system turn is the knowledge prefix (when a block is sent) and
  `agents.READING_SYSTEM`, with `agent_rules`, the bank's `reading` rules, when sent: the same for
  every reading call of the run. The user turn is the part first: `DOCUMENT PART k OF n (pages a
  to b):` and the part in its fence, `<document doctype=".." label=".." part="k of n">`, with
  `[page N]` or `[passage N]` on its own line at each mark; then the cache point; then `MEMO
  SECTIONS (code: what the section covers). From the document part above, take at most N facts
  for each:` and one line per section of the group (`- code: Name. Covers: focus words`); then a
  one-line reminder of the answer format. Everything before the cache point depends on the part
  alone, so every call on one part, each group's and each follow-up, sends the same bytes there.
  The part goes through `sanitize_doc_text` (below), so no text in it can close its fence.
  **`cache_part`** says whether a provider that caches should keep the part: with false there is
  no cache point after the part, so the part is neither written to the cache nor read from it.
  The prompt's bytes are the same either way. The worker sends true only when a call can read the
  part or a later call will (FX2R-1): an earlier call on the same range sent true and was not
  refused as too long; or another task in the job's queue has the same range; or a queued task is
  on a range a call was refused on as too long or read only in part, and the halving that the
  refusal makes, done the same way each time, reaches this range. Otherwise it sends false: a part
  one group reads, with or without one follow-up or retry, is never written. Each reading step of
  the trace records what was sent (§5), and a step without `cache_part` counts as false.
  It sets no `max_tokens` (`model_overrides: {}`, the model's own maximum, ADR-0051), and one
  attempt may use the whole call deadline. Orchestration sizes a call's groups of sections to the
  model's `max_output_tokens` from `GET /api/genai/config`, else 64,000. The reply is held to the request: a fact is kept only when its quote (at
  most 160 characters; at least 4 when spaces and quote marks are left out) is in the part, compared
  as the extraction route compares quotes, and its `page` (or `passage`, and a sheet's
  `page_label`) is the mark before where the quote sits, never the model's own number; item,
  value, unit and period are cut to 200, 120, 40 and 60 characters. A page score is kept only for a
  page of this part, held to 0..1, the highest when a page is listed twice, at most 20 a section.
  A code not asked for is dropped and counted (`codes_dropped`); a code asked for and not
  answered is in `missing_codes`; a reply that does not parse is `parse_ok: false` with every code
  missing. `prompt_version` is `agents.reading_prompt_version()`, the first 12 hex digits of the
  sha256 of the reading prompt's fixed words and layout (the instructions, the order of the user
  turn and where its cache point falls, the lines that name the part, fence it and mark its pages,
  the line over the section list, the reminder) and of the system and user turns built for one
  fixed synthetic request, so a change to what the code writes between them changes it too
  (FX2H-9). It is `3e11dbe81808` at this build. A reading is reused by a later run only under the
  same version; one made under another is read again. Offline, each section gets the part's
  sentences with a figure that share a word of four letters or more with its focus.
- `POST /api/genai/embed` (service) `{texts: [str]}` → `{embeddings: [[float]], model, dim, usage}`
  — the single embedding egress. The document service calls it at intake, when the stored passage
  ranking uses an embedding model, to chunk, embed and index the upload, and at retrieval time to
  embed the query, for the optional embedding ranking of passages; the index only picks which pages
  of a long document are sent in full (ADR-0049). With the ranking off nothing is indexed. A legacy
  stored ranking of `keyword` still indexes the passages' text without embedding it, which no run
  reads (ADR-0049, Follow-ups). Unit vectors. The mock embedder is an offline stand-in: a run never
  ranks a document by it (A5).
- `GET /api/genai/config` (service) → the EFFECTIVE egress config `{provider, model, base_url,
  max_tokens, temperature, timeout_seconds, auth_scheme, api_key_env, api_key_configured,
  embed_provider, embed_model, embed_base_url, embed_dim, embed_api_key_env,
  embed_api_key_configured, deadline_seconds, max_attempts, attempt_timeout_seconds,
  reading_prompt_version, context_window_tokens?, max_output_tokens?, document_objects}` (env
  defaults overlaid with
  the admin overrides; no key value). `max_tokens` is always null: there is no ceiling of the
  platform's (ADR-0051). `context_window_tokens` and `max_output_tokens` are the model's own, as
  its provider reports them (Claude's models endpoint; a vLLM server's `max_model_len`), and absent
  where it does not. `document_objects` is `{enabled: true, page_tokens, max_pages,
  max_request_bytes, max_files}` when a PDF may go as the file itself, or `{enabled: false, reason:
  "switched_off"|"provider"|"refused"}` (ADR-0053); `max_pages` is at most 100 where the model's
  window is under 1M tokens. `attempt_timeout_seconds` is the deadline: one attempt may use all of it. Orchestration reads
  `provider`, `model`, `embed_provider` and `reading_prompt_version` (cached for a minute) to key
  the reuse of a reading and to tell whether an embedding model is set up, and `document_objects`
  (the same cache) to plan which PDFs go as the file and to count a scanned PDF as present.
  `POST /api/genai/reload` (service) → re-reads the admin overrides from master-config and
  rebuilds BOTH the chat provider and the embedder (called by master-config on save; no restart).
- Providers (`CAM_LLM_PROVIDER`, model `CAM_GENAI_MODEL`) — env defaults,
  overlaid at runtime by admin overrides from `PUT /api/masters/llm-config` (key always env-only):
  - `mock` (default) — deterministic, offline; echoes only figures present in the grounding.
  - `anthropic` — official SDK; `ANTHROPIC_API_KEY` read by the SDK from the env.
  - `openai` — any OpenAI-compatible `/v1/chat/completions` endpoint: `CAM_GENAI_BASE_URL`
    (include the version prefix), key from the env var named by `CAM_GENAI_API_KEY_ENV`
    (default `CAM_GENAI_API_KEY`), `CAM_GENAI_AUTH_SCHEME` (default `Bearer`),
    `CAM_GENAI_TEMPERATURE`, `CAM_GENAI_TIMEOUT_SECONDS`. Upstream/transport failures →
    `502 genai_upstream_error`; a content-filter stop → `502 model_refusal`. The key value is
    never stored on Settings and never logged (NFR-06).
  - `azure` — Azure OpenAI. `CAM_AZURE_OPENAI_ENDPOINT` + deployment-scoped URLs +
    `api-version` + `api-key` header; the chat/embed deployment names reuse
    `CAM_GENAI_MODEL` / `CAM_GENAI_EMBED_MODEL`. `CAM_AZURE_OPENAI_REASONING=true` switches
    o-series deployments to `max_completion_tokens` and drops temperature. Chat and
    embeddings are independent (`CAM_GENAI_EMBED_PROVIDER=azure`), so either can run on Azure.
  Backends (data-plane, not LLM egress): `CAM_RETRIEVAL_BACKEND` = `local` (DocumentChunk
  table + in-Python ranking) | `azure_search` (managed Azure AI Search index, vector +
  keyword/hybrid). `CAM_BLOB_BACKEND` = `local` (disk) | `azure` (Azure Blob Storage for
  binaries + extracts). Both fail-open where safe and store only endpoint/index/container
  names + key env-var names (NFR-06). `POST /api/genai/embed` still routes all embedding
  egress through the gateway (NFR-10) even with the Azure Search backend.
  Provider/model identity is returned on every call. The provider is rebuilt when the admin
  saves new config (via `POST /api/genai/reload`) or lazily on first use after a restart. The
  API key is always read from the environment/vault (never the DB or the UI). See `docs/LIVE_RUN.md`.

---

## 6b. rules (`/api/rules`) — service tokens ONLY (NFR-10)

The standalone rule-composition engine. Pure and stateless — it composes the
layered system-prompt rule stack (house standing rules ⊕ global standing rules
⊕ agent-role rules ⊕ template instructions ⊕ preference-derived style
directives) over `cam.common.rules_engine`, the same library genai runs
in-process. genai calls this service when `CAM_RULES_SERVICE_ENABLED` (default
on) and falls back to local composition (byte-identical) if it is off or
unreachable — so a rules-service outage never fails a run.

- `POST /api/rules/assemble` `{layers: {global_rules?, template_instructions?,
  section_prompt?}, preferences?, fixed_format, length_guidance?, agent_rules?}` →
  `{system}` — the composed system prompt.
- `GET /api/rules/house` → `{house_rules, style_guardrail, precedence, vocabulary:
  {tonality, structure_bias, table_usage, length}}` — the immutable house rule
  surface every generation is bound by (FR-D04, NFR-09).

**Precedence: a governed instruction beats a preference.** A section prompt is a
master, published under maker-checker; a preference profile is one analyst's
display choice. Where they disagree the section wins, and the conflicting
directive is **withheld** rather than sent alongside it with a note to ignore it —
so the assembled prompt never contradicts itself. Two conflicts are detected from
`layers.section_prompt`:

| The section… | so… |
|---|---|
| prints a markdown table, or is told to emit one | no `table_usage` directive is issued |
| states its own word count (`Target 250-400 words`) | no `length` directive is issued |

The rest of the profile still applies — the withholding is targeted, not a
disarming — and the composed block says which choice the section made for itself.
A `fixed_format` section takes no preference at all (FR-B04), so nothing needs
reconciling there. On the bank's shipped format this affects four sections:
`p1_relationship_strategy`, `p2_ownership_management`, `p2_business_assessment`
and `p2_security_collateral`.

---

## 7. output (`/api/cams`)

**Reading a memo** — the GET routes marked (read) below — requires ANY ONE of
`cam:edit`, `cam:download` or `audit:read`: analyst and reviewer because they write
memos, auditor and business_admin via `audit:read`, services likewise. it_admin holds
none of the three and reads nothing here. Analysts are additionally narrowed to the
memos they created (404, not 403 — no existence leak between analysts). The rule is a
disjunction so it is applied as one shared dependency (`require_view`, from
`VIEW_CAPABILITIES`) rather than restated per route; it used to be a call on the first
line of each handler, where it was invisible in the route's signature and inherited by
nothing.

- `POST /api/cams` (service) `{case_id, run_id, title, template_key, created_by,`
  `sections: [{section_code, name, order, content, fixed_format, generated: bool}],`
  `placeholders?: {token: value}, knowledge_block?: str}` → `Cam`
  (`created_by` = the analyst who launched the run; drives own-case RBAC scoping.
  Sections `_gaps` (data-gap trailer), `_deviations` (policy & RAC deviations) and
  `_sources` (the sources appendix, ADR-0038) are auto-generated: rendered/exported but
  never editable — a PUT/section-chat on any of them is 422.)

  **`placeholders` is the run's resolved placeholder set, snapshotted onto the memo.** It is what
  orchestration substituted into every section prompt — borrower name, case type, presentation
  currency, exchange rates, guarantors, exposure countries, `today`. The editor needs it to read
  the bank's standing rules the way the drafter did: a rule that says "write up in
  `{{presentation_currency}}`" is an instruction to the drafter and a riddle to anyone else. It is
  a SNAPSHOT, not a live read — the masters move on, and a memo signed in March must still be
  editable in June under the rules and the rates it was written under.

  **`knowledge_block` is the knowledge-base block the run froze** (ADR-0048, §5), sent only when
  the memo was drafted with one. It has no length limit. It is stored on the memo
  (`Cam.knowledge_block`, NULL when blank; startup adds the column to an older database) and is
  in no memo response. The memo's chat sends it to `/api/genai/edit` when it is not blank and the
  output service's own `CAM_KNOWLEDGE_BLOCK_ENABLED` is true, so the chat starts with the same
  block as the drafting calls. A memo made before the column has none, and its chat sends none.
  Exports are unchanged: the block is not a section.
- `GET /api/cams?case_id=` (read) → `[CamSummary]` · `GET /api/cams/{id}` (read) → `Cam`
  (sections with current content)
- `GET /api/cams/{id}/edits` (service tokens only; `403` for every user role) → `{cam_id,
  case_id, template_key, status: "final", finalised_at, sections_total, sections: [{section_code,
  name, part, order, fixed_format, human_versions, draft: {version_no, source, content}, final:
  {version_no, source, content}}]}` — what analysts changed in a finalised memo, for the knowledge
  base alone (ADR-0048 §5b). `404` when there is no memo, `409 conflict` "cam is not finalised"
  for any other status, so no draft text leaves the service. `sections_total` counts the memo's
  sections less `_gaps`, `_deviations` and `_sources`. A section is in `sections`, in order, only
  when it is none of those three, has a first draft (its lowest version whose source is
  `generated` or `regeneration`), its head version (`final`, the signed text) has source
  `manual` or `chat_suggestion`, a person's version comes after the draft (`human_versions`
  counts those), and the head's content differs from the draft's. No title, no placeholders, no
  `created_by`, nothing of the chat or the suggestions. Versions are read by named columns, and
  only the two sent are read whole. No audit event: a service read, as the memo read is.
- `PUT /api/cams/{id}/sections/{section_id}`
  `{content, version_name?: str, base_version_no: int}` → `SectionVersion` (autosave = unnamed;
  `409 conflict` if `base_version_no` ≠ current — FR-E09 optimistic locking)

  **Autosave extends an editing SESSION; it does not overwrite history.** While a session is
  open, a save updates the content of that session's own unnamed manual head version instead of
  minting a row per keystroke-save. A session is the same author's unnamed manual head, last
  written within `VERSION_SESSION_MINUTES` (30). Outside those conditions the save APPENDS — a
  later sitting, a second editor, a named version, or a save over a generated/regenerated/
  suggestion head. It used to be unbounded, so an analyst who edited on Monday and returned on
  Tuesday wrote into Monday's row and Monday's text was gone, with nothing in the history saying
  there had been an earlier text at all (ADR-0021).

  Each version therefore carries a SPAN: `created_at` is when the sitting started and never
  moves, `updated_at` is its last write. Equal for a version written in one go.
- `GET /api/cams/{id}/sections/{section_id}/versions` (read) → `[SectionVersionMeta]` ·
  `GET .../versions/{version_no}` (read) → `SectionVersion`
- `GET /api/cams/{id}/sections/{section_id}/diff?from=1&to=3` (read) → `{diff}`
- `POST /api/cams/{id}/sections/{section_id}/versions/{version_no}/restore` (`cam:edit`) →
  `SectionVersion` — bring an earlier version's text back as the current one.

  **Restoring APPENDS.** A new version is written carrying the old text, named
  `"Restored from v{n}"`; the version being restored away from stays in the history with its
  author and its span. Rewinding would delete a state a reviewer may already have read from a
  record the trail says is complete — and the trail would still show the edit that produced it,
  pointing at content no longer anywhere in the system. The restored version is named for a
  second reason: a named version never joins an editing session, so the next keystroke appends
  rather than consuming what was just recovered.

  `422` restoring the version that is already current (it would append a duplicate of the head
  and call it a restore) or a generated section (`_gaps`, `_deviations`, `_sources`); `409` on a finalised
  CAM, like every other edit path. Audited as `cam.section_restored` with `restored_from`.
- `POST /api/cams/{id}/sections/{section_id}/versions` (service; regeneration path)
  `{content, source: "regeneration"}` → `SectionVersion`
- `POST /api/cams/{id}/sections` (service; late-arrival path) `{section_code, name,
  order, content, fixed_format}` → adds a section that completed after the CAM was
  created (retried failure); if the code already exists, appends a version instead.
  Refused on finalised CAMs.
- `POST /api/cams/{id}/chat` `{scope: "document"|"section", section_id?: str, message,`
  `attached_document_ids?: [doc_id]}` → `{message: ChatMessage, reply: ChatMessage, suggestion: Suggestion|null}`
  (fetches attached docs' text from document service as extra grounding — FR-E05;
  AI reply that proposes content ALWAYS lands as a pending Suggestion, never applied — FR-E06).
  **Attachments are planned as the memo's calls are (ADR-0049 §12).** Each attached document is
  read with its page map, cuts and hash (`GET /api/documents/{id}/text`, pinned to the memo's
  case), and the run's readings of them, its settings, its labels and the section's document
  order come from `GET /api/runs/{run_id}/readings` (§5). At the run's "Document text per model
  call" (else `CAM_GROUNDING_BUDGET_CHARS`, when orchestration does not answer), the attachments
  go whole when they fit; otherwise the facts the run's reading took from every part go as
  `facts` to `/api/genai/edit`, with each long document's passages most relevant to the message
  and the section heading. They are labelled and ordered as the run did, whole documents first,
  so a chat on a section's own documents shares that section's cached prefix. A long document no
  reading covered is sent as passages, the reply ends "Not read for this answer: <pages> of
  <file>. The file is longer than one model call holds and has not been read in full yet. It is
  being read now. Ask again in a few minutes to use all of it.", and a reading is started
  (`POST /api/runs/{run_id}/readings`); a document read with gaps adds "Not read for this answer:
  <pages> of <file>: <why>." A prompt the model rejects as too long, or reads only in part, is
  planned again at half the budget once; then the chat answers with the error. The
  `cam.chat_message` event adds `grounding: {whole, in_parts, not_read_in_full}` (counts) when
  documents were attached. Never the opening part of a file.
- `GET /api/cams/{id}/chat?section_id=` (read) → `[ChatMessage]`
- `GET /api/cams/{id}/suggestions?status=pending` (read) → `[Suggestion]`

  A `Suggestion` carries `{id, cam_id, section_id, status, instruction, proposed_content,
  diff, block_review, base_version_no, model_identity, standing_rules_version,
  copilot_rules_version, verification, created_at, decided_by, decided_at, reject_reason}`.

  **`block_review` is how a revision is READ** (ADR-0028): the proposal as blocks of the
  memo, each saying what happened to it, so the reader renders the proposed section at full
  width with the changed blocks marked rather than reading `+`/`-` lines of raw markdown in a
  372px rail. One entry per rendered block, in the PROPOSED document's order:
  `{kind: "prose"|"table"|"heading", status: "same"|"changed"|"added"|"removed", text,
  was?, runs?: [{op: "keep"|"ins"|"del", text}], cells?: [[row, col]], truncated?}`.

  - a **table is one block** — its header, rule and rows render as one grid, so a per-line
    split would report six changed blocks for one edited figure;
  - `changed` carries the exact **cells** that differ for a table (row 0 = header) or the
    word **runs** that moved for prose, plus `was` (the current form, so the Current flip
    needs no second fetch);
  - `removed` keeps a block the proposal DROPS, in the position it occupied. A rendering of
    the proposed text alone cannot mark content that is not there, so without this a deleted
    paragraph is the change most likely to matter and least likely to be seen;
  - blocks are **aligned**, not compared index by index, and reflow/emphasis are not changes;
  - `[]` on a suggestion written before this existed — the reader falls back to `diff`
    rather than showing an empty pane. `diff` (unified, line-exact) is retained for that and
    for anyone who wants the source.

  Computed in the service beside `diff`, and snapshotted against `base_version_no` for the
  same reason `diff` is: the section moves on while the proposal waits.
- `POST /api/cams/{id}/suggestions/{sid}/accept` → `{suggestion, new_version}` · `POST .../reject {reason?}` → `{suggestion}`

  **Accept is optimistically locked (FR-E09), like every other write to a section.** A suggestion
  records the `base_version_no` it revises; accepting when the section has moved on since is a
  `409` naming both versions. Without it, accept was a blind overwrite: an analyst who asked for a
  proposal, improved the section by hand while thinking about it, then accepted, lost their own
  edit — silently, and the diff a reviewer approved had been computed against a version that no
  longer existed. A stale proposal must be re-asked or rejected; **reject is never blocked**, or a
  stale proposal would block finalisation forever. `422` on a proposal with no replacement text.

  A section-scoped chat turn whose model reply is EMPTY creates **no suggestion** — an empty
  proposal is a failed call, not a revision, and building one produced a full-deletion diff
  described to the analyst as a proposed revision, one click from blanking a section. The reply
  says so instead, and nothing is left pending to block finalisation.

  **A proposed revision is re-verified against the checks that bound the draft** (ADR-0024).
  `structure.verify` against the section's pinned structural contract, and figure tracing over
  the figures the revision INTRODUCES relative to the text it revises — a figure already in the
  section is a pre-existing condition, and naming it would blame this edit for it. Computed when
  the proposal is made (so the card prints it before the analyst decides) and **re-run at
  accept**, not trusted from the row: a section regenerated in between changes both the baseline
  and the contract.

  **`arithmetic` is the only class accept refuses on** — `422` when a stated total contradicts
  the constituents printed beside it, which is false on the page whatever the contract says. The
  proposal stays `pending`, because a refusal is not a decision and reject is the way out.
  Everything else — a missing mandated row, wrong decimals, an untraceable figure — is accepted
  and recorded: a contract can legitimately be narrower than what a section now needs, and
  refusing would be the platform overruling the officer signing the memo.

  `assessed: false` means the section's contract and facts were unreachable. Render it as
  unassessed, **never** as a pass; the edit is not blocked, and the version carries the gap.
  `structure: null` means the section declares no contract — a tick over an empty contract is a
  pass nobody earned.

  **A suggestion records what produced it**: `model_identity` (the model that wrote it),
  `standing_rules_version` and `copilot_rules_version` (the master versions that bound it).
  Accepting a suggestion puts model text into a memo a committee signs, and "which rules was the
  assistant following when it proposed this" is unanswerable after the fact unless the answer is
  stored with the proposal — the masters are versioned and move on. `null` on any of the three
  means that layer was unavailable for that turn, which is itself the finding.
- `GET /api/cams/{id}/pre-finalise` (read) → `{cam_id, status, pending_suggestions,
  blocking_reason: str|null, report: {assessed, checked: [code], unassessed: [code],
  blocking: [SweepFinding], findings: [SweepFinding]}, knowledge_edits: bool}` — the same sweep
  `finalise` runs, as a read. A finding recorded on a version is not a finding the SIGNER sees,
  and by the time a `409` explains it the decision has already been made. Changes nothing.
  `knowledge_edits` is true only when the output service's `CAM_KNOWLEDGE_BLOCK_ENABLED` and
  `CAM_KNOWLEDGE_EDITS_AUTO` are both true, that is when finalising will offer the memo's
  analysts' edits to the knowledge base; the finalise dialog says so then.
- `SweepFinding = {section_code, name, source, arithmetic: [str], structure_violations: [str],
  untraceable: [figure]}`.
- `POST /api/cams/{id}/finalise` → `Cam(status="final")` (FR-E08 watermark drops from exports)

  Two gates, in order. **Pending suggestions** must all be accepted or rejected — sweeping a memo
  whose proposals are still being argued about would report on text nobody has settled. Then the
  **sign-off sweep** (ADR-0024): every section whose head is `manual` or `chat_suggestion` is
  re-verified against its pinned contract and its facts, because the accept path checks what the
  MODEL proposes and cannot check what a person TYPES. A `409` when any of them states a total
  its own printed constituents contradict, naming the section. Everything else is recorded on
  `Cam.verification` and summarised in `cam.finalised`.

  **Sign-off also AMENDS the Data Gaps annexure** where the sweep found anything to disclose:
  a trailer is appended to the `_gaps` section as a new version with source `sign_off_amendment`
  and name `Amended at sign-off`, naming the figures added after drafting and the edited
  sections that could not be re-checked. Appended, never rewritten — the original text is the
  run's own record. Nothing is appended when there is nothing to disclose. Without it a memo
  could be signed asserting figures the same memo's annexure said were unavailable: not a wrong
  statement about the run, but one that had stopped describing the document it sits in.
  Structural findings are kept out of the annexure on purpose — a table that no longer matches
  its declared shape is a formatting matter, and the annexure is about what the memo does not
  have behind it. `_gaps` stays uneditable by a person throughout.

  A `generated` head is skipped: the
  pipeline verified it and recorded its verdict on the run, and re-judging it here would also
  fail every mandated-table section on a run with no model configured. A section whose check
  could not RUN never blocks and is never rendered as a pass.

  **After the commit, finalise offers the memo's analysts' edits to the knowledge base**
  (ADR-0048 §5b), when `CAM_KNOWLEDGE_BLOCK_ENABLED` and `CAM_KNOWLEDGE_EDITS_AUTO` are both
  true: one `POST /api/knowledge/edits` `{cam_id}` with the service token and a 30 s timeout,
  on a thread of its own (inline under `CAM_KNOWLEDGE_RUN_INLINE`), carrying the finalise
  request's `X-Correlation-ID`. Only the id travels; the document service reads the edits from
  `GET /api/cams/{id}/edits`. It is best effort: finalise does not wait for it, and its answer,
  event and errors do not change. When the notice raises, cannot reach the knowledge side or is
  answered 4xx or 5xx, the output service logs one warning with the memo's id and the status,
  and emits `settings.knowledge_edits_skipped` with reason `knowledge_unavailable` and
  `http_status` (§3).

  **After the commit, finalise reads the memo for portfolio peers** (ADR-0050), whatever
  `peer_benchmark_enabled` says, on a thread of its own (inline in tests,
  `PEER_CAPTURE_INLINE`). It reads the head version of `p2_financial_analysis`, one block per `###
  party` heading (the memo's borrower when there is none), and from each the first table whose
  first header cell is a currency and a unit (`USD'M`, `AED'000`, `(SAR mn)`, `Amounts in USD
  millions`; thousands and billions scaled to millions): the right-most column headed `Audited`
  with a year and none of unaudited, interim, forecast, projected, budget, annualised, estimate,
  pro forma, management or latest, a split year (`FY2023/24`) being the year it ends in;
  revenue, EBITDA margin, gross and net leverage, interest cover, DSCR, gearing and working
  capital days by row label, the template's label or a name banks commonly give the row (`Total
  revenue`, `Net debt / EBITDA`, `Interest coverage ratio`, `Cash conversion cycle` …), an
  indented sub-row (`– …`) never read as a main row. The year-end month comes from the column
  header (`FY Mar-24`, `31.03.2024`), else a sentence of the block (`year ended 31 March 2024`,
  `FYE: June`), else the month most of the periods of the facts extracted for the block give for
  that year (part-year periods left out; a tie states nothing), read with one `GET
  /api/runs/{run_id}/sections/p2_financial_analysis/evidence` (30 s; a 404 is no periods);
  `stated` when any of these gave it, else `assumed`, December. `GET /api/cases/{id}` gives each
  party's kind, industry (else the transaction's) and customer identifier, `GET
  /api/masters/resolve/kpi-set/{code}` its sector, each with a 30 s timeout. It writes one
  `peer_figures` row per obligor `{cam_id, case_id, party_name, party_key, party_kind,
  customer_ref, industry_code, sector_code, basis, column_label, fiscal_year, year_end_month,
  year_end_basis: stated|assumed, currency, figures, signed_at}` and one `peer_captures` record
  per memo `{status: captured|skipped|failed, reason, rows, skipped, attempts}`, and emits
  `cam.peers_captured` `{status, reason, rows, skipped: [reason]}` (§8). `skipped` is final;
  `failed` (a lookup raised, `lookup_failed:<type>`) is read again, at most 5 times. A memo
  already read is not read again; when two requests read one memo at once, the store's key on
  the memo refuses the second record, and its rows go with it. Nothing it does reaches the person signing. The retention sweep deletes
  a purged memo's rows and record with it, and counts them as `peer_rows`.
- `POST /api/cams/peer-candidates` (service only; any user is refused 403) `{industry_code,
  sector_code, industry_codes?: [code]}` (the two codes at most 64 characters each, at most
  1,000 `industry_codes`)
  → `{candidates: [{cam_id, case_id, party_name, party_key, party_kind, customer_ref,
  industry_code, sector_code, basis, column, fiscal_year, year_end_month, year_end_basis,
  currency, figures, signed_at}]}`. With `industry_codes` (the industries the sector holds now,
  as the caller read the master), the rows whose industry is one of them or `industry_code`;
  without, the rows whose industry is the code or whose recorded sector is the sector. Only each
  borrower's newest signed memo over ALL its rows is kept, borrowers told apart as `peer_group`
  tells them (customer identifier, else name), so a borrower whose newest memo is in another
  industry, under any name, is not returned on an old one. Both codes blank and no
  `industry_codes` → `[]`. Before it answers, it
  reads up to 25 signed memos with no record, or a `failed` one below 5 attempts, newest signed
  first. Every figure is a string as the reader normalised it (`"3.90"`, `"14.2"`).
- The figure checks of `verify_revision` (accept) and the sign-off sweep trace a section's
  figures with every portfolio peer comparison taken out (`cam.common.peers.without_blocks`), so
  no peer figure is reported as introduced or untraceable. The comparisons are held instead to
  the comparison the platform wrote. At accept, the verdict gains `peer_figures_changed`: the
  figures the proposal's comparisons print that the text it revises does not, checked even when
  the verdict is unassessed. At sign-off, each swept section is held to its latest `generated` or
  `regeneration` version: a finding gains `peer_changed` (figures its comparisons print that the
  platform's did not) and `peer_stale` (`[{party_name, measures}]`, comparisons whose obligor row
  no longer shows what the obligor's own table above it says). Neither blocks. The annexure
  amendment gains "**Figures changed by hand in a portfolio peer comparison:**" and
  "**Portfolio peer comparisons the obligor's own table no longer matches:**", one line per
  section and party.
- `GET /api/cams/revision-instructions?days=90` (`analytics:read` OR a service
  token) → `{generated_at, window_days, scope, truncated, instructions: [{section_code,
  fixed_format, status, instruction, created_at, decided_at, arithmetic,
  introduced_untraceable}]}` — **what analysts asked the assistant to change**,
  joined to the section CODE a `Suggestion` cannot reach alone (ADR-0030).

  The half of the lifecycle question the aggregate below could not answer: it says
  the signed text of a section was not the model's draft, this says what people
  asked for instead.
  Rejected requests are served alongside accepted ones — an instruction the
  assistant could not satisfy is evidence about the prompt too, often the better
  evidence.

  **No memo content.** `instruction` is verbatim and capped at 400 characters (an
  instruction is a sentence of intent; a pasted section is content). `verification`
  is loaded and reduced to two NUMBERS — its violation strings, untraced figures
  and arithmetic findings all quote the memo. `proposed_content`, `diff` and
  `block_review` are not selected at all, `block_review` least of all: it holds
  every block's text, so counting status labels off it would pull the memo corpus
  into memory. Newest first, capped at 500 with `truncated` stated. Own-scoped for
  an analyst.

- `GET /api/cams/lifecycle?days=90` (`analytics:read` OR a service token) →
  `{generated_at, window_days, scope, cams: [CamLifecycle], by_section_code: [SectionLifecycle],
  redrafts: [{run_id, cam_id, section_code, kind, rewriters}], redrafts_truncated,
  totals, caveats: [str]}` — **the review half of the memo lifecycle.**

  `redrafts` is one row per (run, section) whose signed text was NOT the model's draft, with the
  distinct people who wrote it — emitted per RUN because the rate alone cannot be de-confounded, and
  whether a redraft says anything about the prompt depends on facts about that run this service does
  not hold (ADR-0031). Auto sections never appear: no edit path accepts them, so a redraft of one is
  a fact that cannot exist. Capped at 2000 with `redrafts_truncated` stated; a consumer detects a
  shortfall for its OWN section by counting, since a capped list can still hold every row for one.

  Generation is measured in the orchestration service and review happens here, so the portfolio
  dashboard could report a median *draft* time of 18 seconds and nothing at all about the weeks a
  memo then spends on a desk. Three questions only this endpoint can answer: **who wrote the
  signed text** (`SectionVersion.source` at each section's head version — and that is ALL it says: a
  high share is NOT evidence that a prompt is weak, because the signed text differs from the draft
  when the section's evidence was absent from the pack, when no model was configured, when the
  section is the analyst's own judgement, and when one person rewrites everything. `redrafts` carries
  each one against the RUN it happened on so a consumer holding those facts can deduct them —
  ADR-0031); **how long review
  really took** (`created_at` → first human edit → last human edit → `finalised_at`, so the span
  splits into waiting and working); and **which runs produced a memo that was finalised** — a
  question orchestration cannot ask alone, because `Run` carries `cam_id` but no CAM status. Every
  row carries `run_id`, which is the join key back to a run's segment, industry and gaps.

  Gated on `analytics:read` (or a service token), NOT on `require_view`: the payload is ids,
  counts and timestamps — no borrower name, no section content — so it is readable by the same
  audience as the portfolio dashboard, which is the point of it. Actor usernames are included
  because every holder of `analytics:read` here also holds `audit:read` and can already read the
  actor on every event in the trail. Analyst callers are **own-scoped** (`scope: "own"`).

  Two rules the aggregate holds, because a rate computed without them misleads. `_gaps`, `_sources` and
  `_deviations` are refused by every edit path, so they are **excluded** from
  `sections_touched_by_hand` rather than counted as machine-written-and-untouched. And every
  section code is reported split by `kind` — `narrative` | `fixed_format` | `auto` — because the
  twelve fixed-format sections instruct the model to write `[not provided]` rather than invent a
  figure, so an analyst typing a real ORR by hand is the system working, not a prompt failing;
  pooled with the narrative sections they would rank worst forever.

  `caveats` ships in the payload rather than only in a docstring: `versions_total` is a **floor**,
  because autosave updates an unnamed manual head version in place instead of appending, so
  sustained typing can be one row. `head_sources` and `sections_touched_by_hand` are exact.

  Queries name their columns and reach the sections and versions by JOIN — `SectionVersion.content`
  holds the whole memo corpus, and an `IN` list of ids outgrows SQLite's variable limit on a real
  book. Asserted by test, not left to reviewer discipline.

```
CamLifecycle     = {cam_id, run_id, case_id, status: "draft"|"final", created_by, created_at,
                    finalised_by?, finalised_at?, model_identity, sections: int,
                    editable_sections: int,
                    head_sources: {generated, manual, chat_suggestion, regeneration},
                    version_sources: {...same...}, versions_total: int,
                    sections_touched_by_hand: int,
                    draft_to_final_ms?, draft_to_first_touch_ms?, last_touch_to_final_ms?,
                    first_touch_at?, last_touch_at?,
                    suggestions: {pending, accepted, rejected, reject_reasons: [str]}}
SectionLifecycle = {section_code, kind: "narrative"|"fixed_format"|"auto", cams: int,
                    head: {...sources...}, versions: {...sources...}, versions_total: int,
                    cams_touched_by_hand: int, head_written_by_hand: int,
                    hand_written_share: float|null}
```

  `manual` and `chat_suggestion` count as written by a HUMAN — a suggestion becomes a version only
  when a person accepts it (FR-E06) — while `generated` and `regeneration` are the machine. Rates
  are left to the caller, but the denominator (`cams`) is always published, because a share with no
  denominator is unreadable at seven runs.
- `GET /api/cams/{id}/export.docx?house=true` · `GET /api/cams/{id}/export.pdf` → binary download
  (draft exports carry "AI-ASSISTED DRAFT" watermark header — on the house template too;
  gap trailer always rendered). `?house=false` forces the generic render even when a house
  template is configured, for comparing the two. The `cam.exported` audit event carries
  `detail.house_template`: `null` when none was used (always, for PDF), else
  `{filename, sha256, ...Report}` — so "which template produced this file" has an answer
  months later, when the memo is being read and the template has since been replaced.

### The bank's own CAM template (house template)

Exports are rendered ONTO the bank's own .docx when one is uploaded: section content is
placed under the template's matching headings, and a table already drawn under a heading
is populated cell by cell — keyed on its row labels and column headers, not on position —
so the bank's borders, banding, widths and fonts survive. Where a memo has more tables
than the template drew, the extras are appended in the template's own table style; where it
produces a row a pre-drawn table lacks, the row is appended as a clone of that table's last
one; where a section has no heading to anchor it, the section goes to the end of the document
under a heading of its own. `**emphasis**` becomes bold runs, as in the generic render. The
formatter is a pure function of stored content plus the template: nothing is rewritten,
reflowed or summarised at export time, and no model runs (ADR-0019). Draft memos keep the
FR-E08 marking — a header paragraph of its own, so the letterhead survives, and a banner above
the template's cover page.

Configuring the template is gated on `masters:settings`, NOT on `cam:download` — reading
a memo and deciding what every memo looks like are different powers. Reading the metadata
needs `masters:read`.

- `POST /api/cams/house-template` (masters:settings) multipart `file=<.docx>`,
  `template_key?=""` → `201 HouseTemplate`. Validated at upload, not at export: empty file,
  non-`.docx` name, over 10 MB, unreadable zip, or **no headings at all** are each a 422 with
  the reason. The response lists the headings it found, so an administrator can see what the
  formatter will treat as an anchor before any memo is exported onto it. Whether those
  headings cover a particular memo's sections is the dry run's question, below.
  Supersedes the previous template (`active=False`) rather than overwriting it.

  **It also resolves the SECTION MAPPING and stores it on the row** (ADR-0032):
  `section_code -> heading`, plus `mapping_meta` carrying each entry's source
  (`exact` | `contains` | `ai` | `manual` | `unmapped`), its confidence, the reason,
  the unclaimed headings, and the identity of any model that proposed part of it.
  A ladder, in order: exact on the reduced key, containment either way, then a
  model choosing **from this template's own headings** for whatever is left. A
  rung only sees what the rungs above could not place, so the model never
  overrules a text match. Below a 0.70 confidence floor a proposal is discarded
  and the section appended with a disclosure. Resolved against the PUBLISHED CAM
  template master's section list (base prompts, no variants) — a mapping is a
  property of the template, not of one transaction. The document's own title is
  excluded: it is a heading but never a section anchor. Every failure is open —
  no catalogue, no model, genai down, a non-JSON reply — and `ai_skipped` says
  which, because deterministic-only-because-nothing-needed-a-model and
  deterministic-only-because-none-is-configured look identical otherwise.
- `GET /api/cams/house-template?template_key=` (masters:read) → `HouseTemplate | null`
  (metadata only — never the bytes), including `mapping` and `mapping_meta`
- `PATCH /api/cams/house-template/mapping?template_key=` (masters:settings) →
  `HouseTemplate`. Body `{overrides: {section_code: heading}, rerun?: false}`.

  Correct the mapping, and optionally re-resolve it first. An override to `""` is a
  DELIBERATE append — the bank's template has no home for that section — and is
  remembered rather than re-guessed on the next resolve. An override naming a
  heading the template does not carry is IGNORED, for the same reason the model's
  are: the anchor has to exist. `rerun: true` walks the whole ladder again against
  the stored bytes before applying the overrides (a format that gained a section,
  a platform that gained a model); without it the stored answer is the base, so
  rows an administrator already accepted are not silently re-decided. Audited as
  `template.mapping_updated` (renamed from `cam.house_template_mapping_updated`,
  which the `cam.` prefix filed under the CASE family while it carries no case_id —
  so it appeared on neither governance screen).
- `GET /api/cams/house-template/download?template_key=` (masters:settings) → the .docx
- `DELETE /api/cams/house-template?template_key=` (masters:settings) → `HouseTemplate`
  (deactivates; exports fall back to the generic render. The row is kept, because an old
  export event's sha256 must still resolve to a file.)
- `GET /api/cams/{id}/house-template/check` (read) → `{cam_id, template, report}` — a DRY
  RUN of the export against a real memo. Nothing is written and no file is returned; this
  answers "would exporting this be clean?" before it is exported.

```
HouseTemplate = {id, template_key, filename, sha256, size_bytes, headings: [str],
                 active: bool, uploaded_by, uploaded_at,
                 mapping: {section_code: heading}, mapping_meta: MappingMeta}
Report        = {template_sha256, sections_placed: int, sections_without_heading: [code],
                 headings_unclaimed: [str], tables_populated_by_label: int,
                 tables_populated_by_position: int, tables_appended: int,
                 tables_left_empty: [str], cells_unmatched: [str],
                 columns_unmatched: [str], rows_added: [str],
                 sections_appended: [code], sections_placed_by_model: [code],
                 used_stored_mapping: bool, clean: bool}
```

An empty heading in `mapping` is an ANSWER, not a gap: an administrator saying this template
has no home for that section. The formatter honours it and does not send the section back down
the ladder, which is the one case where the stored mapping beats text matching.

Nothing is ever dropped except a cell or a column the bank's table has no place for, so `clean`
means **nothing needs a human's eye before this pack goes out**, not "nothing was lost". It is
false for: a numbered section the template has no heading for (appended at the end, but the
template and the published format disagree), a pre-drawn table the memo produced no content
for, a table matched by position because its labels did not line up, a **cell** whose row and
column the template draws but the memo's table did not carry, or a **column** the memo carries
whose header matched nothing in the template's table — the two genuine losses, and the column
the worse of them, since the alternative is writing a mandated figure under the wrong heading.

Four findings are recorded and do **not** fail `clean`, because each would fire on every export
and so mean nothing: `rows_added` (a row the pre-drawn table lacked, cloned from its neighbour
so it keeps the bank's borders, shading and widths, and inserted AT THE MEMO'S OWN POSITION so
a mandated `Grand Total` cannot print above the `Sub-Total` it totals), `sections_appended` (a
section with no anchor, placed at the end under a heading in the template's own heading style —
the `_gaps`, `_deviations` and `_sources` trailers land here always, since no bank's CAM format declares
them and a credit committee still has to see them), `headings_unclaimed` (usually the bank's
own cover page, approvals and signatures), and `sections_placed_by_model` (a section whose
anchor a model proposed at upload — named because a committee should not have to reconstruct
that from the template row, but reviewed before it was stored, so not a defect).

A formatter that quietly drops a mandated row is worse than one that fails, because the gap
arrives in a credit committee pack instead of a log.

```
Cam            = {id, case_id, run_id, title, template_key, status: "draft"|"final",
                  finalised_by?, finalised_at?, created_at,
                  sections: [{id, section_code, name, order, fixed_format, current_version_no,
                              content, updated_at,
                              head_source, head_by, head_name}]}
SectionVersion = {section_id, version_no, name: str|null, source: "generated"|"manual"|
                  "chat_suggestion"|"regeneration"|"sign_off_amendment",
                  created_by, created_at, updated_at, verification: RevisionVerification}
Suggestion     = {id, cam_id, section_id, status: "pending"|"accepted"|"rejected",
                  instruction, proposed_content, diff, created_at, decided_by?, decided_at?,
                  reject_reason?, base_version_no?,
                  model_identity?, standing_rules_version?, copilot_rules_version?,
                  verification: RevisionVerification}
RevisionVerification = {assessed: bool, reason: str,
                  structure: {passed, violations: [str], checked: [str]}|null,
                  introduced_untraceable: [figure], arithmetic: [str]}
ChatMessage    = {id, cam_id, scope, section_id: str|null, role: "user"|"assistant", content,
                  attached_document_ids: [..], created_at}
```

A section's `head_*` fields are the AUTHORSHIP of the text currently on it — the head version's
source, its author and its name. They ride along because the caller rendering the memo has
already loaded that version for its content, and without them "which sections did a person
rewrite" costs one request per section. `head_source` of `manual` or `chat_suggestion` means a
person is responsible for what a committee will read; on a generated head, `head_by` names the
run's owner and is not an author, so a reader of it must not be presented as one.

---

## 8. audit (`/api/audit`)

Append-only, hash-chained (tamper-evident): `hash = sha256(prev_hash + canonical(event))`.

- `POST /api/audit/events` — **SERVICE TOKENS ONLY** (NFR-10). `{action, entity_type,
  entity_id, case_id?, run_id?, cam_id?, actor?, actor_roles?, detail?: {}}` → `201 {id, seq}`;
  correlation from the header, `ts` server-set. Emitted via `cam.common.audit.emit`, which is
  the only legitimate caller. It used to accept any authenticated principal, with a branch
  stopping a user naming another ACTOR — which defended the wrong thing: an end user could not
  forge someone else's name but could append rows under their own with any action, entity, case,
  run, cam and detail, and each one then hashes into the chain and verifies as intact. The chain
  proves nothing changed AFTER the fact, not that what went in was true. A service still names
  the user it acted for (`actor` / `actor_roles`) — only a service may.
- `GET /api/audit/events?search=&entity_type=&entity_id=&case_id=&run_id=&cam_id=&action=
  &actor=&scope=&from_ts=&to_ts=&limit=&offset=` → `{events: [AuditEvent], total}`
  (RBAC scoping per matrix)

  **`search` is the one filter usable by somebody who does not know the platform's
  vocabulary** (ADR-0029). Every other filter here wants an exact value the platform defines,
  and two of them are UUIDs — so the one thing a person arrives holding (a borrower's name, a
  filename off a report, a content hash from a finding) could not be typed anywhere. It matches,
  in order of cost: the recorded NAME (`entity_label`, an indexed mirror of the hash-protected
  copy in `detail`); every identifier, INCLUDING the `case_id`/`run_id`/`cam_id` a row merely
  references, so a run id pasted from a log finds that run's own sections; the actor, action and
  correlation id; and finally the **detail text**, a `LIKE` over serialised JSON — slower, and
  the only route to a value nobody indexed.

  `from_ts`/`to_ts` take a date **or** a datetime, because an auditor works in periods. A bare
  date at the `to` end means the END of that day: read literally it is midnight, so a range
  typed as one day would return its first instant and read as an empty day. An unparseable
  value is a `422` naming the field, not a silently ignored filter.
- `GET /api/audit/entities?q=&entity_type=&scope=&limit=` →
  `{entities: [{entity_type, entity_id, label, events, case_id, first_seen, last_seen}],
  total, truncated}` — **the SUBJECTS a term matches, not the events** (ADR-0029). Typing
  "Acme Steel" returns its case, its run, its memo and its documents, each with its own event
  count and when it was last touched, so the reader picks rather than reading a hundred rows.
  Grouped by `(entity_type, entity_id)` — ids are not unique across types, since a master's id
  is its key and two master types can share one. `label` is the LATEST non-empty name recorded
  for that subject, and empty where nothing recorded one: a label this service invented is not
  a label the trail recorded, so the reader falls back to the id. Capped at 40 with `total` and
  `truncated` reported, because a list nobody can read is a list nobody picks from. Built on
  the same `_visible`/`_scoped` filters as the event list, at the same place — a read filter
  enforced in one query is not enforced, and the resolver must not enumerate what the event
  list would withhold.

  `scope` narrows to one FAMILY of actions, and the families are held in one place in the audit
  service: `configuration` is `master.*` + `settings.*` — what the bank changed about how memos
  are written; `case` is `case.* document.* tag.* run.* cam.* retention.* retrieval.*` — what
  happened on a transaction. `retrieval.*` is case-family because every lookup, fallback and
  site review arises from one case's lookup and carries its `case_id`: the record of how a
  public filing reached a credit file is the question a borrower or regulator asks (spec §8),
  and it must be on the screen a person opens to answer it. A COUNTRY decision is about no
  transaction, so it is `settings.retrieval_country_updated` and lands in `configuration`, and
  so is taking a report out of the shared industry library, which changes what every later case
  of the industry is filed (`settings.retrieval_library_entry_retired`, no `case_id`), and so is
  a reviewer's approval of a report the library held for review
  (`settings.retrieval_library_entry_approved`, no `case_id`), and so is what the document
  validity rule changed in the library on a lookup or a library list
  (`settings.retrieval_library_validity_applied`, `entity_type: retrieval_library`, no
  `case_id`): a list can withdraw a report and write a wall, and the event lands in
  `configuration` beside the library's approvals and retirements. It was named
  `retrieval.library_validity_applied` until the second validity review (ADR-0041, U4): filed
  as case-family by that prefix and carrying no case, it was on no screen but the unscoped
  view, and the *Configuration changes* page offered it in its picker and showed nothing. A
  reviewer opening a library entry's copy (`retrieval.library_file_downloaded`) is
  case-family by its prefix; it carries the case that held the entry while the entry is
  held, and no `case_id` otherwise. A business admin's flip of the master switch for documents
  from the internet (`settings.internet_documents_changed`, ADR-0042, §2) is
  configuration-family too, beside the `settings.updated` of the same save or bundle import.
  `user.*` and `prefs.updated` are in neither: they are about people, belong to the IT
  administrator, and appear only in the unscoped view. Absent `scope`, the whole trail is
  returned, because a caller written before the split asked for everything and should still get
  it. An unrecognised value is a `422` rather than an ignored parameter — a typo in
  `scope=configuraton` would otherwise return the whole trail on a screen titled *Configuration
  changes*. **Scope narrows the action family and never widens row visibility**: an analyst
  asking for `configuration` gets their own (empty) slice of it, asserted by test.

  The two screens over this: *Configuration changes* asks for `scope=configuration` (an auditor
  can switch to the whole stream, because a hash chain verified over a filtered slice is not a
  verification), and *Case activity* asks for `scope=case&case_id=` (ADR-0021).
- `GET /api/audit/lineage/cam/{cam_id}` → full lineage: run record (master versions, model,
  preferences, doc hashes) + every edit/suggestion/chat/finalise event (FR-F01/F02, AC-4)
- `GET /api/audit/export?format=csv|json&...` → download. Takes **every filter the event list
  takes** — `search`, `entity_type`, `entity_id`, `case_id`, `run_id`, `cam_id`, `action`,
  `actor`, `scope`, `from_ts`, `to_ts` — because an export that does not match the screen it
  was taken from is a file nobody can reconcile against what they saw. It took only `case_id`
  and `cam_id`, so an auditor who had narrowed to one borrower and one week exported the whole
  trail and narrowed it again by hand. The CSV carries a **`subject`** column holding the
  recorded name: a spreadsheet of UUIDs is the screen's old problem moved into Excel.
- `GET /api/audit/verify-chain` → `{intact: bool, checked: int, first_break_seq: int|null}`
- `GET /api/audit/mrm/sample?n=5` (auditor/business_admin) → `{runs: [run_id]}` (FR-F05)

`AuditEvent = {id, seq, ts, actor, actor_roles, action, entity_type, entity_id,
               case_id?, run_id?, cam_id?, correlation_id, detail, prev_hash, hash}`

**The subject's NAME travels in `detail["entity_label"]`, not as a field of its own**
(ADR-0029). `hash` covers `core_fields`, which includes `detail` — so a name put there is
tamper-evident, and adding it changed the expected hash of **no existing event**. A top-level
field would have made `verify-chain` report tampering on a database nobody had touched. The
audit service also keeps an indexed `entity_label` COLUMN, written at append time from that
protected copy and never from a separate request field: an index that can be set independently
of the record it indexes is a second, unprotected record. It is deliberately absent from
`core_fields` (the chain is untouched) and from the served event (a reader always takes the
label from the protected copy). Rows written before the column existed have an empty one and
stay findable by every other means — nothing is rewritten, because this table has no `UPDATE`
path anywhere in the platform.

`emit` captures the label AT EMIT TIME, where a name is naturally to hand: `case.created` and
`run.started` (the borrower), `document.uploaded` (the filename), `cam.created` (the borrower
from the memo's own snapshotted placeholders), every `master.*` (its key). One labelled event
per subject is enough — the resolver groups by subject and takes the latest label, and picking
it reaches the rest by id — which is why this is five call sites and not fifty-eight.

Canonical action strings: `master.created|master.version_created|master.submitted|master.approved|master.rejected|
master.rolled_back|master.bundle_exported|master.bundle_imported|master.bulk_uploaded|
master.retire_requested|master.retire_cancelled|master.retired|master.baseline_installed|
master.sandbox_tested|template.uploaded|template.mapping_updated|template.retired|
settings.updated|settings.internet_documents_changed|settings.limit_clamped|case.created|
case.updated|case.withdrawn|case.status_changed|case.legal_hold_set|case.legal_hold_cleared|
case.party_added|case.party_removed|case.party_updated|retention.scan|retention.purged|document.uploaded|
document.pulled|document.retrieved|document.quarantined|document.deleted|document.indexed|
document.party_inferred|document.reattributed|tag.auto_applied|tag.added|tag.changed|
tag.removed|run.started|run.limit_clamped|run.section_completed|run.section_failed|
run.section_retried|run.section_regenerated|run.regeneration_requested|run.delivery_failed|
run.delivery_retried|run.job_requeued|run.reading_planned|run.reading_completed|
run.reading_failed|run.peers_selected|run.blocked|run.policy_assessed|run.policy_failed|
run.deviations_checked|run.deviations_failed|run.reconciled|run.reconcile_failed|
run.finalize_failed|run.cancelled|run.completed|cam.created|cam.section_edited|
cam.section_added|cam.section_restored|cam.chat_message|cam.suggestion_created|
cam.suggestion_accepted|cam.suggestion_rejected|cam.finalised|cam.peers_captured|cam.exported|cam.deleted|
retrieval.lookup_started|retrieval.lookup_completed|retrieval.fallback_created|
retrieval.fallback_resolved|retrieval.fallback_dismissed|retrieval.site_flagged|
retrieval.site_reviewed|retrieval.industry_lookup|retrieval.industry_report_filed|
retrieval.library_file_downloaded|settings.retrieval_country_updated|
settings.retrieval_library_entry_retired|settings.retrieval_library_entry_approved|
settings.retrieval_library_validity_applied|user.login|user.created|user.updated|
user.password_reset|prefs.updated|settings.knowledge_upload_received|settings.knowledge_upload_quarantined|settings.knowledge_upload_failed|settings.knowledge_upload_ready|settings.knowledge_upload_accepted|settings.knowledge_upload_discarded|settings.knowledge_guide_edited|settings.knowledge_guide_rolled_back|settings.knowledge_edits_skipped`

The `entity_id` of an event is at most 128 characters (ADR-0045).

**What a run writes to the trail (ADR-0045, contract 2).** Every action below is a literal at its
call site. A failure's detail is built by `common/failures.py` `failure_fields`, codes only:
`{job_id, kind, cause: "exception"|"lease_expired", claims, error_type?, upstream?}`, where
`upstream` is genai's `{reason, status, code, attempts, request_id}`. `claims` is the job's
`attempts` when the event was written. Nothing in any detail is exception or document text.

| Action | Entity | Detail |
|---|---|---|
| `run.started` | run | its existing keys, plus `audit_contract` |
| `run.limit_clamped` | run | `{settings_clamped: [{key, stored, applied, reason}]}` once, when the snapshot was clamped; `{settings_clamped: [record], legacy: true}` where the worker clamps a run created before snapshots were (ADR-0046) |
| `run.section_completed` | run_section `{run_id}:{section}` | `{section, kind, job_id, claims, untraceable, tokens_in, tokens_out, token_usage: [{agent, model, tokens_in, tokens_out, call?}], agents, checks}` |
| `run.section_failed` | run_section, `case_id` set | `{section, …failure_fields, error}` (`error` ≤ 300 characters, codes only), plus `token_usage` when the job failed with an exception |
| `run.section_regenerated` | run_section | `{section, late_join, job_id}` |
| `run.section_retried` | run_section, `case_id` set | `{section, job_ids, claims: {job_id: attempts}}` |
| `run.regeneration_requested` | run_section, with the requester as actor | `{section, job_ids}` |
| `run.delivery_failed` | run_section | `{section, …failure_fields, late_join?}`: a regenerated or late section did not reach the memo |
| `run.job_requeued` | run_section | `{section, job_id, kind, claims, lease_seconds}`: the reaper queued a job again. `{section, job_id, kind, claims, reason: "waiting_for_reading", waits_for: [job_id]}`: a section went back to wait for the reading of a long document (ADR-0049); `{section: "_reading", job_id, kind: "reading", claims, reason: "reading_failed"}`: a reading job failed a claim and was queued again |
| `run.reading_planned` | run | `{doc_id, set_id, job_ids, parts, part_chars, sections: [code], cause, reused_parts?: [part], waiting_job_ids}` (ADR-0049). `reused_parts` here is the 1-based numbers of the set's parts that reuse an earlier run's reading, present only when some do. A source and the extraction step's grounding record carry a different shape under the same name, `[{run_id, parts: [part]}]`, one entry per earlier run (§5) |
| `run.reading_completed` | run_section `{run_id}:_reading` | `{section: "_reading", kind: "reading", job_id, claims, doc_id, set_id, part, parts, pages: [first, last], facts, facts_dropped, calls, split, gaps, more_left, unread_pages (≤ 500), offline, reused_from?, tokens_in, tokens_out, token_usage, agents}` |
| `run.reading_failed` | run_section `{run_id}:_reading` | `{section: "_reading", …failure_fields, doc_id, set_id, part, parts, facts, gaps, token_usage}` |
| `run.blocked` | run | `{queued, unmet, job_ids, claims: {job_id: attempts}}`, written after its commit |
| `run.peers_selected` | run | `{unavailable, as_of, subjects: [{subject_id, level, industry_code, sector_code, candidates, cam_ids}]}` once, when a run is created with `peer_benchmark_enabled` on (ADR-0050). `cam_ids` are the memos the peers came from (at most 50 per subject); no borrower's name or figure is in it |
| `run.policy_assessed` / `run.deviations_checked` | run | their existing keys, plus `job_id` and `claims` |
| `run.reconciled` | run | `{flagged, revised, revised_job_ids, sections_seen, job_id, claims}` |
| `run.policy_failed` / `run.deviations_failed` / `run.reconcile_failed` | run | `{section, …failure_fields}`; `run.reconcile_failed` also `revised_job_ids` |
| `run.finalize_failed` | run | `{…failure_fields, case_unread?: true}`; `case_id` is null only with `case_unread` |
| `run.completed` | run | its existing keys; a re-settle after a retry writes `{status, resettled: true, cam_id}` and sends no notification |
| `settings.limit_clamped` | settings `global`, actor the service, no case | `{key, stored, applied, reason}`, or `{key, stored: null, stored_type, applied, reason}` for a value that is not a number; reason `below_min`, `above_max`, `above_pool`, `not_a_number`, `not_finite` or `not_a_whole_number`. Once per process for each distinct record. Records written before this release carry no `reason` |

A reading job settles with `run.reading_completed` (gaps carry their reasons) or
`run.reading_failed`, and the run's audit check holds it to one settlement like any job
(`auditcheck._SETTLED`); a reading job never settles the run itself.
A settlement whose own detail could not be built after its job committed is still written, with
`{section, kind, job_id, claims}` only. `audit.emit`'s warning lines name the event's run, case
and memo ids, ids only.

---

## 9. retrieval (`/api/retrieval`) — an entity's published documents, and its industry's reports, fetched only where permitted

One entity per lookup: its published annual report, audited financials and whatever else it
publishes, retrieved from an official feed or from the entity's own website **only where the
source permits automated access**, and handed to an analyst everywhere else (ADR-0039). Every
request to anything outside the platform goes through `retrieval.fetcher.PoliteFetcher`: GET
only, no cookies, an honest User-Agent that names the operator, and the first login, human
check, block or rate limit ends the entity with no second attempt. **The barrier outlives the
lookup**: later lookups, for any entity, send that site nothing until a reviewer decides the
review item it opened, and a feed, GLEIF or the search vendor nothing until its cool-down ends
(*Barriers and cool-downs* below). Calls to the platform's own services go through the gateway
like any other service's.

The same service also fetches **industry reports**: general reports about a case's industry,
found by open web search, held once in a shared library and filed into every case of that
industry as that case's own document (*Industry reports and the library* below, ADR-0040).
Every rule in this section binds those fetches too, unchanged; a publisher's host is the site.

**Nothing is sent unless the switch is on and the contact is set.** The switch is the
business admin's `internet_documents_enabled` (§2; *The master switch for documents from the
internet* below, ADR-0042), which ships off: while it is off, or cannot be read, nothing is
sent, stored or filed. The contact is `CAM_RETRIEVAL_CONTACT`: every request names the
operator in its User-Agent, and with the setting blank the service sends no request at all —
not to GLEIF, a feed or a site — and every kind a lookup would have fetched becomes a
`fetch_failed` fallback with the reason `retrieval_contact is not set; the tool sends no
request that does not name its operator` (the SPA keys its operator notice on this exact
text). A lookup that would have sent nothing anyway (a typed country the gate refuses, a
reviewer's `manual`) ends as it would have. No default contact is shipped. The switch is read
first: switched off, a lookup is refused before the country gate or the contact is consulted.

**What a lookup does, in order** (spec §3; each step stops the entity when it resolves):

1. **Country gate, before anything else when the analyst gave the country** (the master
   switch apart, which the route reads before it: *The master switch for documents from the
   internet*, below). An uncleared,
   on-hold, unclassified or out-of-scope country stops here with NO network at all: no
   fetcher is even built.
2. **Register.** A hit — searched under every identifier the lookup gives, or, when it gives
   none, under the country and the normalised legal name (a name that matches more than one
   entry is no hit) — reuses the saved verdict. In a feed country the feed's kinds come from
   the feed whatever the register holds. Otherwise: `allowed` → straight to the saved page,
   re-reading robots.txt (every visit, §8) and the terms only when the reading is older than
   `CAM_RETRIEVAL_TERMS_REREAD_DAYS` or robots.txt changed; a reviewer's `manual` → the analyst,
   nothing sent; an automated `manual` (the tool's last reading of the terms forbade robots) →
   visited as `allowed` is, failing on that reading until a re-read permits; `not_entity` →
   ignored. No GLEIF, no market lookup, no proof test, and no new search: a kind not linked from
   the saved pages is a `no_candidate` fallback. A stored reading that is inside the window,
   with robots.txt unchanged, and that already fails check 1 (it forbids robots, or is unclear
   and no reviewer covers it) ends the kinds on robots.txt alone: the page is not asked for.
3. **Identify** through GLEIF (exact legal name, country, LEI); the country gate again on the
   country GLEIF established. With no country given this is the one request that can precede
   the gate, and it is exactly ONE: the strongest identifier given (LEI, else registration
   number, else name). A lookup that cannot establish a country — GLEIF does not know the
   identifier asked — stops as `country_unknown`. **GLEIF is identification, not a gate**: a
   GLEIF barrier, or its cool-down, and a GLEIF that cannot be asked (a 500, the network) all
   make the lookup go on with the name and identifiers the analyst gave, and its `notes` say
   so. With no country given, that means no country, so `country_unknown`.
4. **Feed country** → the feed, for the kinds it carries. A carried kind the feed lacks goes to
   the analyst and is never searched for; a kind the feed does not carry takes step 5, for that
   kind alone (ADR-0039 §5).
5. **Company-site country** → market lookup (SerpApi, links only) → candidates on hosts that are
   not an exchange, regulator, registry, feed or aggregator → robots.txt → the page → the proof
   test → the terms → the documents linked from it → confirm year, full document and entity.
   At most 3 sites and 3 documents per kind. **Every hop of every fetch from a site, redirects
   included, is screened before it is sent:** it must be on no exchange, regulator, registry,
   feed or aggregator host, on the verified site's registrable domain or a host allowed for it,
   and positively allowed by robots.txt (the target host's own, for a hop onto an allowed host).
   A refused hop is `not_own_site`, `robots_disallowed` or `robots_unavailable`, and a review
   item. A candidate page that answers a server error or fails on the network is a
   `fetch_failed` fallback AND a review item (the tool cannot tell, §4); a 404 is not flagged.
   **The terms are the ones the visited page itself links**: its best-ranked terms link, read
   first; if it cannot be read (an error, or robots.txt shuts it), the terms are unclear and
   neither a lower-ranked link nor a remembered address is read in its place (a lower link is
   read only when the better one was fetched and is empty). The address this host's terms were
   last read at is read as the terms only when the page links none; when the page links other
   terms it is read as well and the stricter reading stands (forbidden > unclear > permitted),
   and a remembered address that no longer answers does not count. Another host's remembered
   terms never stand in for this host's, even on the same registrable domain. A stored reading
   is reused only when it is this host's and of the terms the page links (so a page that now
   links other terms is read afresh, like a changed robots.txt). A listing page or document URL
   is fetched once per lookup, whether it answered or failed. More rules apply to these
   fetches:
   - **The site is the tenant on shared hosting.** On a suffix in `countries._SHARED_HOSTING`
     (and its region families and storage buckets) the registrable domain, which check 3 and
     the barrier memory both key on, is `<tenant>.<suffix>`. A platform's bare name, and a
     multi-tenant file host that names its tenant only in the path (`s2.q4cdn.com`,
     `sites.google.com`, `www.dropbox.com`, …), is never the entity's own site, and no
     reviewer can allow one. Both lists are **curated from memory and unverified**.
   - **robots.txt is matched against the path as the server will serve it**, as well as as
     written: unreserved escapes decoded, dot segments removed, and a lenient server's
     reading (`%2F`/`%5C` as `/`, merged slashes, no `;parameters`). Any reading off limits
     is off limits. The URL sent is never rewritten.
   - **What was asked for decides a captcha widget.** Each fetch tells the fetcher
     `expect="page"`, `"listing"`, `"document"` or `"robots"` (anything else is refused before
     anything is sent). `"page"` is used only for HTML read as a page: the investor or listing
     page, the site's root, the terms. There, a `g-recaptcha` / `h-captcha` / `cf-turnstile`
     widget on a 2xx page with more than 2,000 visible characters is a form on a readable page,
     not a barrier. `"listing"` is the same, but only when the page links at least one document
     file (an anchor whose path ends `.pdf`, `.docx`, `.xlsx`, `.txt` or `.csv`; a file named
     only in a script, a comment, the text, a query or a form's action does not count);
     otherwise a widget is a barrier however long the page. A bot vendor's interstitial marker
     is a barrier on any page. Asked for a document (the default, which also covers every feed,
     GLEIF and SerpApi call) or for robots.txt, an HTML answer carrying a widget is
     `barrier_human_check`, however long it is. Under an error status it is a barrier whatever
     was asked.
   - **A download-shaped address without a document extension is asked for as a listing**, as
     a heuristic: a path word such as `download(s)`, `herunterladen`, `telecharger`,
     `descargar`, `getfile`, `file(s)` or `attachment(s)`, or a query key such as `file=`,
     `download=` or `attachment=`. An address with a document extension is a document request.
     A download-shaped address is a candidate for the page the proof is read on (after any
     ordinary page among the candidates), for the kind's listing, and among the documents the
     search found; a page it answers with is a listing whose document links are tried, never a
     document with a receipt, and a file it answers with is the document. When the only
     candidate that is not a document file hands out a file, the proof is read on the site's
     root.
   - **A document or listing request redirected onto a URL this lookup has already read as a
     page** (a stale report link sent back to the investor page) is refused before that hop is
     sent as "not the document": the kind tries its next candidate, and if none is left it falls
     back `document_unconfirmed`. It is not a barrier, flags nothing and is not remembered.
   - **A "no" that still stands is not asked again.** When the register's word on the site,
     or an open review item on it, holds a terms reading inside the window, robots.txt is
     unchanged, and the reading fails check 1, the kind ends after robots.txt alone and the
     page is not asked for. That covers this entity's own reading, and another entity's
     reading when it forbids robots, because group sites share one site. On another entity's
     reading the site is **skipped**: it is sent robots.txt alone, no review item is opened for
     this entity about it, and the kind goes on to its next candidate site. Only when no
     candidate is usable does the kind fall back, as `no_candidate`, with a reason naming the
     skipped site and why, and a `site_url` of null. A newer reading that permits robots
     supersedes an older "no".
6. **File** each confirmed document once, through §3's internal route; write a receipt for
   **every download, filed or not** (its `outcome` says which); write the register entry. Every
   kind not retrieved becomes a fallback; a site the gate could not clear becomes a review
   item. Terms read afresh on this lookup that permit robots **close** the open items whose
   `reason_code` is still `terms_forbidden` and whose evidence names exactly that terms URL, for
   every entity (see the review queue). A barrier record's strings are cut to their columns
   (`url` to 2,048 characters, host and path start kept, marked `…`). A
   barrier that stopped the entity is recorded **after** all of that is committed, in its own
   transaction. If that write fails, nothing above is lost, and the lookup's `notes` say the
   host may be asked again.

**Every id a route takes is validated as an id:** `case_id`, `party_id`, `document_id`, a
decision's `id`, and every `{…_id}` in a path must match `^[A-Za-z0-9_-]{1,64}$`, in the body,
the query or the path; anything else is a `422` before anything is asked of anyone. The service
calls the platform under its OWN token with these ids in the path, so `resolver.py` refuses a
non-id again, and quotes every segment.

Lookups, fallbacks and receipts are CASE records, scoped as the document service scopes cases:
an analyst sees their own cases' (another's case is a `403`, an unknown one a `404`), and a
reviewer or auditor sees every case. The register and the queue name the companies the bank is
examining across every case, so they need `retrieval:read`, which business_admin does not hold.

### The master switch for documents from the internet (ADR-0042)

One setting, `internet_documents_enabled`, off until a business admin switches it on under
Masters > Settings, covers every request this service sends (all of it goes through
`PoliteFetcher.get`: GLEIF, the feeds, the market lookup and the industry searches, robots.txt,
terms, pages and files), keeping what it fetches in the industry library, filing fetched or
library copies into a case, and opening a stored library copy. It does not cover the memo
connectors (§5, which read their own switches), case copies already filed, an analyst's
upload or a fallback resolved by hand, or any read of records: receipts, the register, the
review queue and its decisions, lookups, fallbacks and the library list.

**How it is read.** `resolver.fetch_internet_documents_enabled()` asks
`GET /api/masters/settings/internet-documents` with a 3-second timeout, returns `True` only for
`{"enabled": true}` and `False` only for `{"enabled": false}`, and raises `SwitchUnreadable`
on an outage, an error or any other body. One read, success or failure, answers for 10
seconds (`INTERNET_DOCUMENTS_TTL_SECONDS`), so switching it off reaches a lookup already running
at its next request or redirect hop once its cached read has expired: within ten seconds, plus
the wait for the host's pacing interval (`CAM_RETRIEVAL_MIN_HOST_INTERVAL_SECONDS`) and the
host's name resolution, both of which follow the question. The ten seconds run from when a
read begins, so a read slower than that is still used once, and a lookup's validity hook
already running when the switch goes off runs to its end (residuals, ADR-0042). Unreadable is
read as off everywhere (fail closed). A lookup asks through
`Collaborators.internet_documents` (wired to that function by `default_collaborators`; `None`,
a test fake built without one, is not gated); a route asks the collaborator when one is set,
else the resolver's read. Nothing at startup or in the receipt sweep reads it.

- `GET /api/retrieval/status` (`retrieval:run` or `retrieval:read`; business_admin, which holds
  neither, gets a `403` and reads the switch on the Settings tab) →
  `{internet_documents: "on"|"off"|"unreadable"}`, for the case cards to say before anyone asks
  for a lookup.

**Where a route refuses.** While the switch is off: `409`, code `internet_documents_off`,
message "Fetching documents from the internet is switched off. A business admin can switch it
on under Masters > Settings." While it cannot be read: `503`, code `upstream_unavailable`,
message "Whether fetching documents from the internet is switched on could not be read, so
<what was not done>."

| Route | Off: `409 internet_documents_off` · unreadable: `503 upstream_unavailable` |
|---|---|
| `POST /lookups`, `POST /industry-lookups` | refused first, after the permission check and the body's validation (`422`) and before the case is scoped (`403`/`404`), the country gate or the contact; "… so nothing was fetched." No lookup row, no audit event, no fallback, no per-country count. The industry route is refused even when the library alone would answer it |
| `GET /library` | **not refused**: listed as metadata, with `internet_documents: "on"\|"off"\|"unreadable"` added; the validity hook does not run, so the list marks nothing, writes nothing and emits no `settings.retrieval_library_validity_applied` |
| `GET /library/{id}/file` | refused first, before the `404`; "… so the stored copy was not opened." |
| `POST /library/{id}/approve` | refused first, before the `404` and the validity master's read; "… so the report was not approved." |
| `POST /library/{id}/retire` | refused for a `held` entry only (the reject, which deletes the bytes), after the `404` and the `409` "already retired"; "… so the held report was not rejected." Any other entry is retired as ever (`200`) |
| `POST /api/cases/{id}/documents/retrieved` (§3) | the document service reads the switch itself, before anything else; `409 internet_documents_off` both while it is off and while it cannot be read |

**A lookup already running** asks the switch before every request it sends (in `_Guarded.get`,
before the fetcher), again before every redirect hop after the first, each a request of its
own, and before it stores or files anything. Read off or unreadable once, it stays off for that
lookup, which adds the note `the lookup stopped: <reason>` and sends nothing more. A halt
raised inside a hop's screen (that hop's question, or the robots.txt of its host, read through
the screen) leaves the fetcher as a refused URL; a `FetchError` from a request during which the
switch read off is raised again as the halt, so it is never `refused_url`, a `terms_unclear`
site, a review item, a `retrieval.site_flagged` event or an industry `fetch_failed` row, and
while the switch reads on every `FetchError` is what the fetcher raised. The reason is one of
four sentences in `models.py`, which `engine.py` imports: `SWITCHED_OFF` ("fetching documents
from the internet is switched off (Masters > Settings), so nothing more was sent, stored or
filed"), `SWITCH_UNREADABLE` ("whether fetching documents from the internet is switched on
could not be read, so the lookup stopped as it does when the switch is off: nothing more was
sent, stored or filed"), and, when
the document service refused the filing for its own reading, `FILING_SWITCHED_OFF` ("the
document service refused the filing because fetching documents from the internet is switched
off there, or could not be read: …") or, when its `details.switch` is `"unreadable"`,
`FILING_SWITCH_UNREADABLE` ("the document service refused the filing because whether fetching
documents from the internet is switched on could not be read there: …"). A refusal with no
`details` keeps `FILING_SWITCHED_OFF`, as one saying `"off"` does. `SWITCH_STATES` maps the
four to `"off"`, `"unreadable"`, `"off"` and `"unreadable"`, and `SWITCH_UNREADABLE`'s earlier
words ("…could not be read, so it was read as off: …", `_SWITCH_UNREADABLE_BEFORE`) to
`"unreadable"` too, so a lookup whose note holds them still reads: that is the `switch` each
row the stop wrote carries, the `state` of each receipt's check, and the lookup's
`stopped_by_switch`, read back from the note (below).
It is never a `FetchError` or a barrier, so it opens no review item and writes no barrier
record; those from real answers met before it are kept.

- **Entity lookup:** nothing is filed. Every kind not retrieved, whatever else it had met, is
  an outcome `{status: "blocked", reason_code: "internet_documents_off", reason, fallback_id:
  null, receipt_id, switch: "off"|"unreadable"}`, and no fallback is opened. The lookup ends
  `blocked`, or `partial` when it had retrieved some kinds (an `on_hold`, `failed` or barrier
  status still comes first). The per-country counts take it as `blocked` with 0 fallbacks.
- **Industry lookup:** nothing is written to the library's file store, no entry is made, no
  library copy is opened or filed. Each report it did not keep or file is a `skipped` row with
  `reason_code: "internet_documents_off"`, the reason, its `receipt_id` (null when nothing
  was downloaded, as for a library copy left unopened) and `switch: "off"|"unreadable"`; the
  lookup ends `blocked` when the case holds no report. A landing check the switch stops says
  so, never "an internal error". A report already chosen whose own request the switch stopped
  (its robots.txt, the request, or a hop of its redirect) has that row at the report's
  address, with `receipt_id: null`; a halt on a page before any report was chosen leaves no
  row, as for one the search never reached. A report that was to be held, kept out of the
  library by the switch, is held nowhere: its receipt is `refused`, and its `free_release`
  check (`pass: null`) begins "Not held for an analyst's review, and not filed: the switch for
  documents from the internet stopped the lookup before the report was kept." and ends "It
  would have been held because <the held reason in plain words>". Once the switch has read
  off, no entry is rewritten:
  an active entry found again by its address is not rescoped from its stored copy (skipped
  with `internet_documents_off`), and the same bytes found again elsewhere leave the entry's
  scope as it is, their filing refused for the switch. A lookup that reads the switch off when
  it starts, after the country gate, reads no validity master and runs no validity hook, as
  on `GET /library`. A filing the document service refuses for the switch, after retrieval's
  own read said on, makes no entry and leaves the bytes it stored first named by none, as
  `filing_refused` does (a residual, ADR-0042).
- **Receipts** are written for the requests actually sent: `outcome: "refused"`, with the
  check `internet_documents: {pass: false, detail: <the reason>, state: "off"|"unreadable"}`.
- **Both kinds of lookup** carry `stopped_by_switch`: `"off"`, `"unreadable"`, or `null` when
  the switch did not stop it. It is derived, not stored: read back from the note `the lookup
  stopped: <reason>` (`models.stopped_by_switch`), so it is set on a lookup the switch stopped
  before it wrote any row, and on one recorded before the field. No column was added. A row or
  check recorded before the fields carries no `switch` or `state`.

**What the screens key on** (ADR-0042 §7). A receipt that is neither filed nor held, whose
`internet_documents` check did not pass or whose row carries `internet_documents_off`, is
headlined by the switch, not by the document service, with the chip "not filed — switched
off", and the check is drawn on its own as "Documents from the internet switched on". Which
read stopped it is the failed check's `state`, else the row's `switch`; `"unreadable"` gives
the chip "not filed — switch unreadable" and a headline that never says off, and anything else
(a record from before the fields included) the off chip and headline. The words under them,
and an entity or industry row's own, say only that it was switched off where the record says
`"off"`, and allow "or the setting could not be read" where it says neither, or where the
row's reason or the check's detail is `FILING_SWITCHED_OFF`, whose own words hedge
(`switchSaid`). A `blocked` lookup is labelled
"stopped — switched off" or "stopped — switch unreadable" by its `stopped_by_switch` when that
is set, else by its first row (an outcome, or an industry `skipped` row) carrying
`internet_documents_off`. An entity outcome carrying it reads "not filed — …" with a
`receipt_id` and "not fetched — …" without, and an industry `skipped` row "not filed — …",
each ending "switched off" or "switch unreadable" by its `switch`. A `409
internet_documents_off` from a library route turns the library tab to off, and a `503` does
not. The case page reads `GET /api/retrieval/status` once for both cards, on load and again on
either banner's "Check again", and they run nothing unless it says `on`.

### Lookups

- `POST /api/retrieval/lookups` (`retrieval:run`)
  `{case_id, party_id?, legal_name, lei?, country?, registration_number?, stock_code?, kinds?: [str]}`
  → **`202 Lookup`**, status `running`. It runs on a thread of its own, because one lookup can
  take minutes at one request a second per host; poll `GET /lookups/{id}` until it is not
  `running` (with `CAM_RETRIEVAL_RUN_INLINE`, tests only, it has finished by the time this
  answers). Validated before anything runs: `case_id` and `party_id` are ids (below);
  `party_id` must be a party of the case; `legal_name` 1–300, whitespace collapsed; `lei` a valid ISO 17442 code including its
  check digits, upper-cased — refused rather than looked up, because GLEIF's 404 for a mistyped
  LEI reads exactly like "this entity has no LEI"; `country` ≤ 8 (ISO2, or the `uk` alias);
  `registration_number` ≤ 64; `stock_code` ≤ 32; `kinds` a subset of the ten below,
  de-duplicated, absent or empty meaning all ten. A blank string is absent.
  **Refused before anything is written while the master switch is off** (`409
  internet_documents_off`) **or cannot be read** (`503 upstream_unavailable`), after that
  validation and before the case is scoped (ADR-0042, above).
  Audit: `retrieval.lookup_started`, then `retrieval.lookup_completed` with the status, route,
  country, clearance, kinds retrieved, receipt ids and counts.
- `GET /api/retrieval/lookups?case_id=&limit=` (`retrieval:run` or `retrieval:read`; limit
  1–500, default 100) → `{items: [Lookup]}`, newest first. An analyst without `case_id` gets
  their own cases' lookups.
- `GET /api/retrieval/lookups/{id}` (same) → `Lookup`.

A lookup still `running` when the service starts was running on a thread that no longer
exists: it is marked `failed` with a note saying nothing was retried, so the case card does not
show it running for ever.

### Fallbacks — the analyst's pile

- `GET /api/retrieval/fallbacks?case_id=&status=open|resolved|dismissed&limit=` (`retrieval:run`
  or `retrieval:read`; limit 1–500, default 200) → `{items: [Fallback]}`, newest first.
- `POST /api/retrieval/fallbacks/{id}/resolve` (`retrieval:run`)
  `{document_id?: str, dismiss?: bool, note?: str (≤2000)}` → `Fallback`. Exactly one of
  `document_id` and `dismiss: true` (`422` otherwise). Resolving names a document that must be
  on the case (`422`), because a fallback closed against nothing reads as "done" in a file that
  still lacks the report; when the case's documents cannot be read the answer is
  `502 upstream_unavailable`, never an assumption. `409` when the fallback is not open. Audit:
  `retrieval.fallback_resolved` | `retrieval.fallback_dismissed`.

### The review queue and the register (spec §6 layer 2)

- `GET /api/retrieval/review-queue?status=open|decided|all&limit=` (`retrieval:read`; default
  `open`, limit 1–500, default 200) → `{items: [ReviewItem]}`, newest first.
- `POST /api/retrieval/review-queue/decide` (`retrieval:review`)
  `{decisions: [{id, verdict: "allowed"|"manual"|"not_entity", allowed_hosts?: [str] (≤20), note?: str (≤2000)}]}`
  (1–100 decisions) → `{items: [ReviewItem]}`. Each item once per request (`422`). Each
  `allowed_hosts` entry is lower-cased and must be a host name that is **not** an exchange,
  regulator, registry, feed or aggregator host (`422` naming why): a reviewer may vouch that a
  CDN serves the company's own files, and may not make an exchange the company's site. The
  same goes for a platform's bare name and a multi-tenant file host (`s2.q4cdn.com`,
  `sites.google.com`, …), which would allow every tenant on it. Every decision is validated
  before any is applied: an unknown id is a `404`, an item already decided a `409`, and
  **`allowed` on an item whose terms reading forbids robots** (its `reason_code` is
  `terms_forbidden`, or the reading it holds is `forbidden`) a `422` that names the site and
  says to decide it `manual` or `not_entity`. In each case nothing is applied. Other open
  items for the same entity and host are closed with the same verdict (`note: "decided with
  review item <id>"`). Audit: `retrieval.site_reviewed` per decided item, `detail: {site_host,
  verdict, allowed_hosts, lookup_id}`.

  **Deciding an item ends the barrier memory that waits on it**, and nothing more: the next
  lookup may ask the site again, and a barrier met again stops it again and opens a new item.

  **Items the engine closes itself.** When a lookup reads terms afresh and they permit robots,
  every open item whose `reason_code` is still `terms_forbidden` and whose own evidence was read
  from exactly that terms URL (`terms_url`) is closed, for every entity; a sibling host's
  permitting terms close nothing: `status: "decided"`, `verdict: null`, `decided_by: "automated"`,
  `note: "the site's terms now permit automated access (re-read <YYYY-MM-DD>)"`. Each emits
  `retrieval.site_reviewed` with no principal (the service is the actor) and
  `detail: {site_host, verdict: null, closed_by: "automated", note, lookup_id}`. A reused
  reading closes nothing. Nor is an item closed once a barrier has become its reason, because
  only a reviewer answers a barrier.

  **An open item is updated rather than duplicated** (one per entity and host). A barrier met
  later on its site becomes its `reason_code`, and the earlier question is kept in `reason`
  ("… (in the queue before that for: …)"). A terms reading made afresh replaces the reading it
  holds, and, when both are terms questions, its `reason_code` and `checks` too.

  **What a verdict does to the register, and what it cannot do.** `allowed` and `manual` set the
  entry's site, `site_verdict` (source `reviewer`), `allowed_hosts`, and — unless the entity is
  served by a feed — its `verdict`. `allowed` satisfies check 1 for **an unclear reading of the
  terms the reviewer saw**, recorded by their hash and matched exactly: if the site's terms
  change, check 1 is asked again, and when the reviewer saw no terms the hash is null and the
  verdict covers none. It **never** covers a reading that forbids robots — that falls back
  `terms_forbidden` and opens a review item whatever the register says, and the route refuses
  the decision (above). It widens check 3 by `allowed_hosts`, for a redirect onto such a host
  as for a link. It **never** stands in for check 2 (robots.txt) or check 4 (a barrier): both
  are re-read on every visit and only the site can change them. `not_entity` adds the host to
  `not_entity_hosts`, so the next lookup of that entity does not walk back onto the
  lookalike. A verdict is reused for every later entity on the same site; the proof test still
  runs for each entity.
- `GET /api/retrieval/register?limit=` (`retrieval:read`; limit 1–2000, default 500) →
  `{items: [RegisterEntry]}`, most recently updated first.

### Receipts (spec §8)

- `GET /api/retrieval/receipts?document_id=&case_id=&limit=` (`retrieval:run` or
  `retrieval:read`; at least one of `document_id`, `case_id`, else `422`; limit 1–500, default
  200) → `{items: [Receipt]}`. An analyst's list holds their own cases' receipts only.
- `GET /api/retrieval/receipts/{id}` (same) → `Receipt`.

A receipt is written for **every** automated download, filed or not (AC6); `outcome` says what
became of it, and only a `filed` receipt names a document. A lookup outcome that is not
`retrieved` carries the `receipt_id` of that kind's latest download that filed nothing, or null
when no download of it was made. That is how the case card opens such a receipt, since it names
no document; `GET /receipts?case_id=` lists them all. Nothing in the service updates a receipt
after it is written. Retention is `CAM_RETRIEVAL_RECEIPT_RETENTION_DAYS`, 0 = keep (the default, spec §10
leaves it to the bank); a non-zero value is swept only under `CAM_RETENTION_ENABLED`, honours
`CAM_RETENTION_DRY_RUN`, keeps every receipt of a case under legal hold, keeps every receipt an
industry `LibraryEntry` names whatever its age and whoever's case it was written for (it is the
permission every case's copy of that report rests on, and no entry is ever deleted), and deletes
nothing when the hold list cannot be read (ADR-0035, ADR-0040). The sweep's summary is
`{enabled, dry_run, cutoff, receipts, held, library}`: `receipts` due and destroyed, `held`
those due but kept because their case is under legal hold, `library` those due but kept because
a library entry rests on them. A receipt kept for both reasons is counted in both, and one kept
only for the library in `library` alone. A sweep that
finds any receipt due emits
`retention.purged` with the summary (`entity_type: retrieval_receipt`, `entity_id: "*"`) and
then one `retention.purged` per receipt destroyed (`entity_id` the receipt's id, its `case_id`,
and in `detail` its lookup, document, kind, outcome, source URL and fetch time); a dry run
emits `retention.scan` with the summary only. A sweep with nothing due emits nothing.

### Barriers and cool-downs (spec §5)

**No route reads, lists or lifts these records.** They live in `barrier_records`
(`BarrierRecord` below), and the SPA does not show them. What an analyst sees is the
fallback's `reason` and the lookup's `notes`. A barrier that stopped an entity is recorded
once the lookup's own records are committed, and the engine consults the records on **every
hop of every request**, its own and those of the feeds, GLEIF and the market lookup, before
anything is sent:

| the barrier was met | it opens | it is kept until | while kept |
|---|---|---|---|
| on a company site (the page, a link, a redirect target, that site's or a CDN's robots.txt) | a review item for the site | a reviewer decides that item, or the item is closed with another for the same entity and host | that site gets nothing, for any entity. The kind falls back with the barrier's `barrier_*` code and a reason naming the host, the date and the lookup, "awaiting a reviewer" |
| at an official feed, GLEIF, or the search vendor | no item | `cool_until`: the host's `Retry-After` (delay-seconds or an HTTP-date, ASCII only), capped at 24 h; otherwise 1 h for `rate_limited`, 24 h for `blocked` / `human_check` / `login` | that host's domain gets nothing, for any entity. A feed's kinds fall back `barrier_*`, the search vendor's `lookup_unavailable`, each with the time the cool-down ends and `cool_basis`. GLEIF stops nothing: the lookup goes on without it, and its notes say so |

A host is matched on its own name and on its registrable domain (tenant-aware on shared
hosting), on both the host the barrier was met on (`host`) and the site the visit was to
(`site_host`). A lookup that stops on a kept site or feed record is `blocked`. Stopping on a
kept record writes nothing new and starts no new cool-down. A lookup that sets a cool-down
says so in its `notes`: `"<host> is sent nothing until <YYYY-MM-DD HH:MM UTC>
(<cool_basis>)"`. If its record could not be written, that note is replaced with `"the <kind>
barrier at <host> could not be kept, so a later lookup may ask that host again"`, and nothing
else the lookup recorded is lost. The columns added for cool-downs (`cool_until`,
`cool_basis`) are added at startup to a table an earlier build made.

### Industry reports and the library (ADR-0040)

One case's request for its industry's reports. Every request goes through the same fetcher,
site screen, robots.txt reading, terms reading (§8's re-read rules, the model rung for a soft
unclear only), withholding of a file that answers a page request, barrier memory and
cool-downs as an entity lookup. In order:

1. **Country gate**, before the library is read: the lookup's country (below) is cleared by a
   sign-off or the demo overlay, and is not on hold, unclassified or outside the fifty. A
   refused lookup builds no fetcher, sends nothing and files **nothing, not even what the
   library already holds**. A global lookup is gated on the case's first country of exposure.
   The publisher's own jurisdiction is not known and is not gated.
2. **Library.** Every `active` entry for the industry that **covers** the lookup's country,
   newest period first, is planned for the case, to be filed from the library's own copy with
   no request to anyone, up to `max_reports` when it is given. An entry covers a country when
   it is global (`countries: []`) or names that country in `countries`; a global lookup is
   covered by global entries only. An entry whose bytes the case already holds (the same
   SHA-256, filed through the library or by a receipt, and still on the case) is filed nothing
   new and is counted in a note. **One filing per entry and case, ever**: an entry once filed
   into the case and since removed from it is not filed again, on a refresh or not, and a note
   says so. An entry whose bytes another industry holds for a doubt (item 8) is not planned and
   not counted toward the minimum: unapproved, it is moved to `held`; approved, it stays
   `active` and is filed into no case while those bytes are held there. At filing, an entry
   whose bytes this lookup refused, or the library withdrew for any industry, or a reviewer
   rejected for another industry (unless a reviewer approved this entry), is not filed, and a
   note says why.
3. **Search**, only while the library holds fewer active entries covering the lookup's country
   (country-specific and global together) than `CAM_RETRIEVAL_INDUSTRY_MIN_REPORTS`, or when
   `refresh` is true. The market lookup's own SerpApi client and configuration, links only, up
   to `CAM_RETRIEVAL_INDUSTRY_QUERIES` queries, each run only when the candidates before it are
   spent: `"<industry>" industry outlook <year> filetype:pdf`, `"<industry>" market report
   <country name> <year> filetype:pdf`, `<sector> sector review <year> filetype:pdf` (the
   master's bracketed gloss dropped). A global lookup runs no market-report query, and sends no
   `gl` unless `CAM_CONNECTOR_SERPAPI_COUNTRY` pins one. Results de-duplicated by URL, and of
   each search's results the pages are tried before the files. **The searches stop early only
   when every report found came through a landing page whose own `<title>` or `<h1>` names it**
   (`same_report`, item 5). While any report found came by a direct file link, or from a page
   that does not name it, the remaining queries still run; once enough reports are found, their
   pages are read for a wall only (robots.txt and the page, through the same fetcher and
   barrier rules, no link followed), their files are not asked for, and a note says how many of
   each. At most `CAM_RETRIEVAL_INDUSTRY_MAX_CANDIDATES` candidates TRIED (sent a request), the
   pages read for a wall among them. A candidate refused on what is already known is not
   counted and sends nothing: a host
   `not_own_site_host` refuses, a report a paywall met on this or an earlier lookup covers, a
   URL the library holds (and, without `refresh`, a landing page it holds), a publisher that
   said no earlier in this lookup, a publisher still cooling down. A URL the library holds as
   `held` is not fetched; its row is `held_for_review`, naming that entry. A URL the library
   holds as an `active` entry that does not cover this country has its scope read again from the
   library's copy, and is planned when it now covers it. Without `CAM_RETRIEVAL_CONTACT`, or
   with `CAM_RETRIEVAL_LOOKUP_PROVIDER` empty, no search runs; the library still files (with the
   master switch on: with it off the lookup is refused at its route, and one already running
   files nothing from the library, ADR-0042).
4. **Per candidate, the four checks before any download**, for a publisher: (3) the host is on
   no re-upload, file-sharing, aggregator, exchange, regulator or government list, and the file
   is on the registrable domain of the page that linked it; (2) robots.txt allows the page and
   the file; (1) the terms linked from the page that links the report, else from the host's
   root, permit robots, and unclear means no; (4) no barrier and **no paywall**. A search
   result that is an HTML page is followed to ONE visible `.pdf`/`.docx` link on the same
   registrable domain, and no further. A publisher's barrier (a login, human check, block or
   rate limit) stops that publisher and the lookup goes on to the next candidate; it opens
   **no review item** and is kept for the cool-down a host with no item gets. A publisher's
   terms reading is reused inside the §8 window from its latest industry receipt. A publisher
   whose terms said no is asked nothing more on this lookup, and is not remembered after it.
5. **A paywall is never got past, and is not a barrier. A report is filed only on positive
   evidence of a free release** (item 8): a clear wall refuses it, and a doubt short of a
   wall holds it for a reviewer. A wall is narrowed only where its page shows it selling a
   DIFFERENT report (another title, or, for a report covered by name alone, one other plain
   year). A paywall is selling wording, matched as phrases (members-only, subscribers only,
   "available to" or "exclusive to" subscribers / members / clients, subscribe / log in /
   sign in / register / become a member to download / access / read / view / unlock / get,
   unlock the (full) report, buy now / buy this report / buy report / order now / purchase
   this report / purchase the full report, add to cart / bag / basket,
   proceed to checkout, premium report, a single-, multi-user, enterprise or corporate
   licence offered by name, instant access with a price, enquire about pricing, enquire to
   buy, request pricing), a title's "Purchase Report", "Purchase Study" or "Purchase
   Publication" (no article, no "full") only as the WHOLE text of a link or a button
   (surrounding punctuation aside; anywhere else a DOUBT), or a **currency amount on sale**. An amount is a number beside
   a currency's code, sign or name: usd, eur, gbp, aed, sar, qar, kwd, omr, bhd, egp, inr,
   chf, jpy, cny, sgd, hkd, aud, cad, zar, "$", "US$", "€", "£", "¥", "₹", and the Gulf's
   and the region's own forms — SR, QR, KD, BD, RO, TL, RM, JOD, MAD, TRY, MYR (capitals
   only, no letter on either side), Dhs (any case, "Dhs." too), "₺", riyal(s), dirham(s),
   dinar(s), dollar(s), euro(s) — each before or after the number, and "$" after it too
   ("4,950 $"), never a sign a number follows ("2025 $4.9 billion" is the size's "$"). Of
   those forms only three shapes are GUARDED, each a token before a bare number with no
   decimal part or separator (round 12, G1): (a) SR, QR, KD, BD, RO, TL or RM before one
   or two digits ("KD 75", "RO 2 plant"); (b) riyal(s), dirham(s), dinar(s), dollar(s) or
   euro(s), in any case, before one or two digits or a year 1900–2100 ("Euro 6", "Euro
   2024", "Riyals 1999"); (c) "RO" before six digits, a Romanian postcode ("RO 010101").
   Shape (a) is a WALL only under a strict sale form put to it — a sold-by word, a price
   label closed by ":" or "|" right before it, a bare "Licence" heading its line or cell,
   "for" in a sentence with both a sale verb and a report noun, or the forward window's
   next sentence that asks to buy ("Price: KD 75", "Price: KD 75 per user", "Get the full
   report for KD 75" and "KD 75. Buy your copy today." wall) — and a DOUBT under any other
   form, beside a sale word within three words in its own sentence, or beside nothing at
   all ("The price of KD 75", "The report is priced at KD 75", "Price KD 75", "pay SR 50 a
   month", `<dd>KD 75</dd>`). Shapes (b) and (c) are never a wall: a DOUBT under any form
   or beside a sale word ("Price: Euros 95", "The Euro 2024 edition", "Price: RO
   010101"), and beside neither no amount at all ("Euro 6", "Euro 2024", "RO 010101"). A
   zero or a print copy alone put on sale is a DOUBT. Every other code or currency word
   before a number is an amount exactly as "USD" before the same number is, read by rules
   (1) and (2): JOD, MAD, TRY, MYR and Dhs before any number ("Price: JOD 75" walls), one
   of the seven codes before three digits or more, a decimal or a separator ("Price: SR
   1999", "Full report for SR 18500" and "Price: SR 7,500" wall; `<p class="price">SR
   18500</p>` is a DOUBT), a currency word before any other number ("Price: riyals 18500"
   walls), and every form after its number, a year included ("304 SR" is an amount,
   "Price: 1999 riyals" walls); "Cost: SR 50 million" is counted, clean. A Gulf code
   with stops or joined to its number by a hyphen ("S.R. 75", "KD-75"), read only where
   the page shows no other wall or doubt amount, is a DOUBT, never a wall, and rule (1)
   still counts it ("S.R. 50 billion" is clean). Amounts too are the rest of the IMF
   list's forms — SEK, NOK, DKK, PLN, CZK, HUF, RON,
   KRW, RMB, IDR, NGN, THB, VND, ILS, NIS, MXN, COP, CLP, ARS, TWD, RUB, KZT, PKR, BDT,
   LKR, NPR, KES (capitals only) and ₩ ₦ ₱ ฿ ₫ ₪ ₽ ₸ ₨ ﷼ 円 元, either side, after any number;
   "Rs", "Rs.", "Rp", "Rp." before the number; "zł", "Kč", "kr", "kr.", "lei" after it; and
   ريال, ر.س, د.إ, درهم, دينار beside Western or Arabic-Indic digits (Arabic separators read
   inside the number), except that one of those ISO codes beside a bare one- or two-digit
   number, before or after it and spaced ("RON 95", "COP 28", "95 RON", "Price: SEK 49"),
   is a DOUBT at most, read after rule (1) and never a sale, and fused to the digits
   ("RON95", "NIS2", "COP28") is no amount. JD, LE, Tk, Ft, "Fr." and "SFr." are read as no currency. The phrase
   list above keeps its own currency list. Every currency amount is read by four rules, the
   first that holds deciding, each read inside the amount's own sentence (never past ".",
   "!", "?", ";" or a line's end, so inside its paragraph, heading, list item, table row —
   whose cells are one line — or button; "excl." and "incl." end no sentence), on a text
   pass of the amount reader's own that keeps a button's end, the only exception a next
   sentence on the same line beginning buy, order, purchase, checkout or "add to" a cart /
   basket / bag FOLLOWED BY the, your, this, a, an, now, today, online, copy, copies,
   report or PDF ("Order books …" and "Purchase prices …" extend nothing): (1) COUNTED IN A
   MARKET'S UNITS, clean — a scale (billion, million, trillion, bn, mn, tn, crore(s), lakh
   crore(s), Mrd) or a unit straight after it, after "/", or after "per", "a" or "an"
   (tonne(s), t — lower case only when bare — ton(s), metric / short / long ton(s), dry
   metric ton(ne)(s), dmt, wmt, mt, troy oz / ounce(s), oz, ounce(s), lb(s), kg,
   barrel(s), bbl, MWh, kWh, GWh, GJ, MMBtu, TEU, FEU, sq ft, sq m, sqm, square foot / feet
   / metre(s) / meter(s), m2, litre(s) / liter(s), gallon(s), bushel(s), carat(s)); after
   "per" only, room night(s), available room(s), night(s), a 20ft or 40ft box, capita,
   share, and "m²" after "/" or "per"; "T", "B" or "M" in capitals fixed to the number
   ("$1.2T", "450M"); or "%" ("lakh" alone, "K" and "k" are no units, and a unit before
   the amount counts nothing); (2) a STRONG SALE, a wall
   — a user, seat, PDF, edition, copy or typed licence followed by ":", "-" or "|" right
   before the amount, or "per", "a" or "each" plus one of those or any licence right after
   it (never who a licence is bought for: "per site", "per subscriber", "per firm" and the
   like are no sold-by words); a SINGULAR price label (price, cost or fee followed by ":",
   "|", "is", "at", "from" or "of", or "priced at / from") put to the amount and heading
   its line, cell or sentence, preceded only by the, our, this, its, report, report's,
   PDF, copy, edition, list, introductory, launch, special, offer, sale, discounted,
   early-bird, single-user, multi-user, enterprise, corporate, subscription, purchase or
   retail (so "Annual fee:", "Member price:", "Standard fee:", "Full price:", "Site
   price:" and "Global price:" are no label); "for
   <amount>" in a sentence naming report, study, publication, outlook, PDF, copy,
   edition, download or access, or get, buy, order, purchase or unlock; or within three
   words buy, order, purchase, pay, checkout, "add to" a cart / basket / bag,
   single-user, multi-user, seat(s), PDF(s), edition(s), copy / copies, "+ VAT", "excl.
   VAT", "incl. VAT" or a TYPED licence (single-user, multi-user, user, site,
   single-site, multi-site, enterprise, corporate, global, team, department, PDF), a bare
   "Licence" counting only at the head of its line or cell and a download link after the
   amount never counting — except that a sale whose sentence names only a print,
   printed, hard, paper, paperback, hardback, hardcover or bound copy, edition or version,
   and no PDF, digital, electronic, e-copy, online or download one, is a doubt; (3) ZERO
   (0, 0.00, 0,00), nothing only in a shop's furniture — no sale form puts it on sale, no
   singular price label is put to it, its own line or table cell names a basket, cart,
   bag, (sub)total or checkout, and its line names no price / pricing, member /
   non-member / membership, subscriber / subscription or "on request" ("Cart £0.00",
   "Total EUR 0,00") — and else a DOUBT, never a wall ("Member price: USD 0.00", "Member
   price USD 0", "USD 0 for subscribers"); (4) ANY OTHER amount, a DOUBT (below),
   never a wall — a market's price printed without its unit among them ("The iron ore
   price averaged USD 105 in 2025"): **no market verb makes an amount clean**. The wording
   is read in a page's text
   AND in the `value`, `aria-label`, `title` and `alt` of its buttons, inputs, links and
   images and its SVG `<text>`, with "members and the public" read as "the public" unless
   sector, service, authorities or bodies follow it, or "who" / "that" and hold, have,
   pay, subscribe or "are subscribed" follow it (a members' wall); narrowed only by a
   restricting word read since (as for a subscriber's line, below) anywhere later in its
   clause, which a comma does not end and its block's end does, it is a DOUBT when the
   members' wall or doubt forms then read, never a wall; and the file's other exclusions —
   members of the public (unless sector, service, authorities or bodies follow), member
   countries / states / economies / governments / institutions, members and non-members,
   non-members — are read on the page the same two ways: round seven's words after them a
   wall, a restricting word read since a DOUBT, otherwise "the public". The PLAIN WORDS OF A SALE are a
   doubt anywhere on a page, never a wall: buy / order / purchase (now), up to three words
   none of which is to, of, for, in, on, at, by, from, with, and, or, than, as, is, are,
   was or were, then report, PDF, copy, copies, study, edition, publication, e-book or
   "print copy"; contact us / sales / our sales team, up to three words, to buy, purchase,
   order, access or obtain; become a(n), up to three words, subscriber / member / client
   / customer, up to three words, to access, read, download, view or get; sign up
   (sign-up, signup) / register / log in / subscribe, up to three words, to download,
   access, read, view or get the (full) report, study or PDF; "(the) (full) report /
   study (is) available (only) to" members, subscribers, clients or customers within six
   words; "included in your", up to three words, subscription / membership / plan; "buy
   access to"; "reserved for (our) members / subscribers / clients / customers" — never a
   match whose object is a print, printed, hard, paper or bound copy in a sentence naming
   no PDF, digital, electronic, e-copy, online or download one, nor one whose sentence
   says "free of charge", "at no cost", "at no charge", "for free" or "without charge", or
   has "free" right before its object. A paywall is also a
   frame or form whose address (host or path) is made of a till's words (cart, basket,
   checkout, payment, purchase, buy); or a link with a whole path segment `cart`, `basket`
   or `checkout` and an `add`, `product`, `sku`, `item`, `quantity` or `qty` parameter. It
   is read on a page of the publisher's (the landing page; the host's root when the search
   linked the file; a page a later search returned; a page the landing check read, its
   address's directory pages included, item 7) or on an HTML page answering the file
   request — a server's directory listing included, its wall read before it is taken for
   a listing (item 7); or HTTP 402;
   or a licensed-copy marker in the report's own first 12,000 characters: "licensed to:",
   "this copy is licensed to …", "for the exclusive use of", "for the sole use of",
   "single-user licence", "purchased by:", "complimentary copy for / provided to <name>",
   "not for redistribution", "not for resale", and a buyer's stamps, each a LABEL at a
   line's head followed by a name — a line's head taking NO leading •, -, * or · (after a
   bullet every form below is the loose form, but the "| field" row), and never a line that
   opens in lower case after a line ending with no ".", "!" or "?" (a wrapped sentence):
   "Licensee:" (or a dash) on a line of twelve words or fewer with no ";", no "|" and no
   second "label:" pair, or, bulleted or not, on a row of fields after "|", however long,
   one of which names an order or an invoice by no / number / id / # or a value with a
   digit, a download by on / date / id or a date, or a copy by no / number / id / #;
   "Downloaded by" followed by ":", an email address or a capitalised
   name, never a number or more / over / some / about / nearly / around; "Issued to:";
   "Copy no. N" or "Copy number N", then only an optional "–", ":" or "is", then "issued
   to" and ":" or a capitalised name; "Licensed copy for" anywhere; and "for the sole /
   exclusive use of" after prepared, produced, provided, supplied, licensed or printed, at
   a line's head, or with the document as the subject — this / the / your / these, then
   optionally licensed / single-user / personal, then copy / copies, document(s),
   report(s), publication, file(s), PDF, edition, study or pages, then "is" / "are" — and a
   capitalised name or an email address after it ("the" allowed before the name).
   **A stamp's words in any looser form are a licence conflict, HELD**
   (`licence_conflict`), whatever stands beside them, when no strict marker stands on the
   pages: any other "Licensee:" or "Licencee:" (anywhere in a line, a bulleted bare one
   included) or line-head "Licensee –"; a "Licensee:" row with no stamp's field (users,
   seats, a licence's number or an expiry: "Licensee: du | Users: 9.2 million"), or a bare
   "Licensee: <name> | <anything>"; every strict label above after a bullet ("• For the
   sole use of …", "• Downloaded by …", "• Issued to: …", "• Copy no. … issued to");
   "downloaded by" (":" allowed) followed by an email address or a capitalised name;
   "(this / the / your) copy / report / document / file / PDF / publication was / is / has
   been purchased / bought / downloaded by" (":" allowed) an email address or a
   capitalised name ("the" allowed before it); "Purchased by" / "Bought by", capitalised,
   opening a line, before an email address or a capitalised name; "downloaded on <date>
   by"; "Licensed user(s):"; "Prepared (exclusively / specially / specifically /
   especially) for:"; "issued to:" anywhere; "(this) copy (is) issued to"; "Copy no. /
   number N" then "issued to" within three words; "for the sole / exclusive use of" (the) a
   capitalised name anywhere else; the document subject above with anything but a
   capitalised name or an email address after "use of" ("the recipient"); and a strict
   stamp's label that opens a wrapped line. A number or a quantity word after "downloaded
   by", a name in lower case, a purchase said of anything but the document ("The stake was
   bought by Saudi Aramco") and "licensed by" ("operators licensed by CITRA") are nothing. **A marker that names a buyer or a user
   refuses the copy** whatever else the pages say (a marker followed by a name, quoted or
   not, "Prepared for the sole / exclusive use of <name>" included; "you" is a buyer; "the public",
   "everyone" or "all" are no buyer only as the WHOLE object, ending at the line's end or at
   punctuation or a dash right after them, so "Licensed to: The Public Investment Fund" is
   a buyer). **A subscriber's line refuses the copy** too: a clause whose subject is this
   report or copy that ties it to a subscription, subscribers, members or a members' area,
   purchasers, clients or customers (available, free, provided, licensed and the like, to /
   for / from / within / as part of them), to "your organisation" or "your account", to "as
   part of your" or "subject to an active" subscription, or that gives it a named licence
   "to" or "for" such an audience; never a newsletter's line, and never members of the
   public, member countries / states / economies / governments / institutions, members and
   non-members, non-members, or all (its) members and the public — unless what follows
   narrows it again. ROUND SEVEN'S WORDS right after it ("only"; "who" / "that" and hold,
   have, pay, subscribe or "are subscribed"; "with a subscription" or "with a membership")
   keep the audience, and the clause is a subscriber's line. A RESTRICTING word read since,
   anywhere later in the same clause, a comma ending nothing, makes the clause a licence
   conflict, HELD (`licence_conflict`), and is read only where no marker stands: only,
   alone, exclusively, solely; with / holding / having, within four words, a subscription,
   membership, licence, login or account; subscribed, subscribing, logged in; register(ed)
   as a verb or before a user / member / subscriber / reader / customer / client /
   account; in good standing; a payment ("upon / on / after / against / following / with
   / subject to (the) payment"); an annual / membership / member / subscription / licence
   / access / joining / entry fee; dues; paid-up; fee- or dues-paying; paying (never before
   "(close / particular / special) attention"); a subscription word after ":" or a dash on
   the line; "under their / a / an / the … licence / subscription / membership / account",
   never a named open licence; and which / who / that followed by a verb (a lower-case
   word that is no article, determiner or pronoun) ONLY when the same clause carries a
   subscription, payment, fee, licence, login, sign-in, account (never "account for"),
   password, registration, membership, premium or "in good standing" word, or purchase /
   purchased / purchasing / purchases, buy / buys / bought / buying, seat(s), client(s),
   customer(s) or package. A word with no / not / without / never right before it (or its
   phrase's last word), with at most one of a / an / any / the between, with "or not" /
   "not required" / "not needed" / "optional" right after it (a comma allowed), or as the
   verb of "whether or not they / you / it …", restricts nothing. "Members of the public"
   is narrowed by none of only, alone, exclusively or solely, and those four narrow
   nothing straight after "the public" or "the general public" — for the restricting
   words read since, only where "public" is lower case after "the", "the general" or
   "members of the", and never when a restricting word follows later in the clause. **A marker that names no
   buyer, with a line beside it saying that THIS copy is open or free, or with a free phrase
   in its own clause ("Single-user licence, published free of charge"), is a licence
   conflict: HELD** (`licence_conflict`). Only these count as that line, on a line that names
   no source, data, statistics, figure, table, chart, note, photo, photograph, photography,
   image, picture, illustration or credit — except that on a line opening with a photo's,
   an image's or the cover's credit, the credit owns only the text up to the first
   sentence whose subject is this report, publication, document, paper or study, and the
   rest of the line is read unless it attributes something else: a **named open licence** — "this report / copy /
   publication / document / study / edition / work is (or has been) licensed, published,
   released, made available, distributed, available or issued under (the terms of)"
   Creative Commons in any form (CC BY, BY-SA, BY-NC, BY-ND, CC0, "CC zero"), any version, or
   the Open Government Licence (OGL); "… is in / has been placed in / released into /
   dedicated to the public domain"; "Licensed to: the public, under" such a licence — and a
   **free line**: "this report is free of charge", "free to download", "free to read" or
   "freely available", none followed by to / for / with / only / by / on an audience other
   than all, everyone or the public; "this report is free" where its clause ends; "this
   report is released under an open licence"; "licensed to: the public / everyone / all" as
   the whole object. "Free to <subscribers>", "free for clients" and "complimentary copy" are
   no open release. A marker with no such line refuses the copy. **E2 is a named open
   licence line with no marker anywhere on those pages**; a free line alone is no E2. A file
   that says anywhere in it that it is a sample, a preview, an excerpt or a teaser of a
   report sold in full is HELD (`sample_of_paid`); the same wording on its cover or in its
   opening pages ends it `not_full_report` (item 6). A refused candidate is skipped
   `paywalled`, **no barrier record is written**, and the wall is kept as a `PaywallRecord`
   (below) for `CAM_RETRIEVAL_TERMS_REREAD_DAYS`, with the SHA-256 of every file it refused.
   **A landing page whose wording sells is followed to no file it links** — not the report,
   not a sample, nothing — and every candidate reached through it is skipped `paywalled`. **A
   page's wall covers only the reports that page sells**, on the publisher's registrable
   domain, checked in this order: a report whose bytes it refused (on any domain); a report
   whose own address the wall is on (a request for its file answered by the selling page, or
   a 402, which also walls the title its address spells); (b) the report whose address it
   links when it links no other report file, **a host's root included**; both whatever years
   the page names; and (a) a report its own `<title>` or `<h1>` names (the whole title, or a
   part of three words or more split at " — ", " | " and the like, never one that is only
   the publisher's name) by ANY of the report's stems. **(c) A selling page that is not the
   host's root and links the report's exact address among two report files or more HOLDS
   it** (`selling_page_links_it`), and holds an active library entry at that address; it
   never refuses it, and a root's links hold nothing. Only (a) is narrowed by a year: a
   report it covers by name is not covered when the page's title and heading name EXACTLY
   ONE plain year and the report is of exactly one other year. A range ("2025–2030", "2025
   to 2030"), a horizon ("to / through / until / by 2030"), a forecast phrasing, a date
   ("December 2025", "2025-12"), a programme's name (a capitalised word before the year that
   is no report word: "Vision 2030") or a "published / updated / released / issued" phrase
   names no one period, and such a page, like one naming no year, covers every period.
   Before a download a report's period is the years its address spells, upload folders
   (`/2025/`, `/2025/10/`) left out; once downloaded, only the years its cover's title
   prints — never its address's, never its publication year, so an undated cover is covered
   whatever year the page names. **A report's stems** are its title line's (item 6), every
   other cover line's that reads as a title and is neither an imprint line nor the
   publisher's name by its host's words (banners in capitals, organisation lines and a
   publisher printed otherwise than its domain included), its PDF's own `/Title`'s (unless
   it names a tool or a file), and its addresses'; before a download only its address's is
   known. A stem made only of the publisher's words names no page. **A wall compares
   addresses leniently**: scheme and host lower-cased, `http` and `https` one, a leading
   `www.`, the default port, the fragment, the QUERY and a trailing slash dropped, the path
   percent-decoded, its dot segments resolved and its case folded (so a
   `download.php?id=1` wall covers `?id=2`). **E1 compares strictly**: `http` and `https`
   one; the path's case and every query parameter kept but the tracking ones (`utm_*`,
   `gclid`, `fbclid`, `mc_cid`, `mc_eid`, `_hsenc`, `_hsmi`, `_ga`) and, on a path ending
   `.pdf` or `.docx`, a cache-busting `v`, `ver`, `version`, `cb`, `ts`, `t` or `_` when it is
   the only parameter left and its value is all digits, six or more hex digits, or a date
   with an optional time (`2026-10-30`, `20261030`, `1730246400`), never a year from 1900
   to 2100 — so `download.php?id=1&v=3` keeps both, `?version=summary` is not
   `?version=full`, and `?version=2025` is not `?version=2026`; only unreserved
   characters decoded; only the host's case, `www.`, the default port, the fragment and a
   trailing slash dropped. The page vouching may stand on any host of the report's
   registrable domain, but the address it links must be the downloaded file's own host and
   path, or the address the file answered at. A file is fetched at most once per strict
   address per lookup. **A licensed copy walls its own file alone**, by its addresses and
   its SHA-256 (the bytes at any address, on any domain). Two title stems name one report
   when they are equal, when the shorter (two words or more) is a phrase inside the longer,
   or when every word of the shorter (three words or more) is in the longer, in any order,
   and the longer adds one word at most. The publisher's other reports are judged on their
   own. **A doubt signal on a page is no wall**, but such a page is no E1, and the report it
   stands in front of is HELD (`doubt_on_page`), the host's root in front of a direct link
   included: an offer of a sample, preview, excerpt or extract on a link's or a button's
   text ("Download a free sample", "Sample pages", "Preview the report"), never in a
   sentence; "request a copy / access / the report"; "fill in / complete / submit the form"
   or "enter / provide / leave / share your details / email / information / name" to
   download or to get the report; a form with an email field whose own label, submit text
   or heading names getting the report — the last heading inside the nearest ancestor
   holding one before the form, walking up and stopping after the first section,
   article, aside, nav, header, footer or main, and, when the walk reaches the body (or
   there is none) with no such element on the way, the last heading before the form in
   document order ("download", "get / access / receive / request the report", "send me the
   report"); "for members only", "available
   to (our) members / subscribers", "members / subscribers can download / access / read /
   view", "subscription required", "member access", "log in / sign in to access / download
   / read / view"; "log in", "login", "sign in", "create an account", "register" or "join"
   followed within eight words by "to download / access / read / view"; "exclusive to …
   subscribers / members / clients"; "Members:" or "Subscribers:" followed by download or
   access; "contact us for pricing"; "request a quote"; and any currency amount rules (3)
   and (4) leave ("a price with no sale or market unit to explain it: '…'"). Page furniture is no
   doubt: a bare cart or basket link, "client access", "for clients", a table of contents,
   a newsletter, sign-up or contact form, and a path that merely contains a till's word.
6. **Confirm** (`confirm_industry_report`): `topic` (the industry's OWN name of two words or
   more, as a phrase, in the title or the first 12,000 characters, or one word — a distinctive
   word of the name, or a name that is one word — on the report's TITLE LINE or the subtitle
   line under it; singular and plural are folded both ways, except an "ss" ending or a word of
   three letters or fewer; the title line's words are also read without an "-ing" where four
   letters or more are left ("banking" is "bank"), on the report's side only, and
   telecommunications / telecoms fold to telecom, rail / railways to railway, refining /
   refineries to refinery; generic words such as business, global, market, industry, services,
   outlook, report, sector, group, general, international and solutions do not count, nor do
   real, higher, public, private, new, total, gross, net, domestic, foreign, retail, wholesale,
   primary, secondary, light, heavy, basic, special, speciality, specialty, commercial,
   consumer and industrial, nor centre(s), center(s), house(s), hub(s), office(s), park(s),
   zone(s) and city / cities, nor a word the name negates, "food" in "Non-food Retail"; the
   sector's name alone is never enough), `year` (the
   year the report was PUBLISHED, at or after the earliest period year the published
   `industry_report` document validity rule still finds valid today
   (`validity.min_period_year`: 2025 on 2026-10-30 under the shipped 1 year from period
   end), else — no rule published, a rule measured from receipt, or the master
   unreadable on this lookup — the current year minus `CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS`;
   below it the detail is "the report was published in <year> (<basis>); <floor> or later
   is required"; no stated year fails) and `full` (≥ 8 pages, or
   16,000 characters when the page count is not known; no summary / highlights / flyer /
   press-release / preview title on the cover, no "the full report is available …" in the
   first pages). The publication year is, each step only when the one before says nothing: the
   PDF's own creation or modification date; a copyright or publication line; a year in the
   title; the latest year mentioned. Never a future year, and never a year in a forecast
   phrasing ("forecast for 2026", "by 2030", "outlook to 2028", "2026E"). Only a PDF or DOCX is
   a report. **The title line** is read from the cover's TITLE BLOCK, which runs from the first
   title or banner line to the first imprint or sentence line, or the first date line or bare
   year after it; the title is never taken from beyond it. Never a title line: an imprint
   line ("Published by", "Prepared by", "©"); the publisher's name by its host's words and
   corporate words, or whatever its domain spells (four words or fewer ending in Research,
   Consulting, Partners, Advisors, Advisory, Analytics, Insights, Intelligence, Group, Ltd,
   Limited, Inc, LLC, LLP, PLC, Associates, Capital, Institute, Council, Association,
   Federation, Ministry, Authority, Bank, Fund, Centre, Center, Agency, Bureau or Office, or
   equal to the `og:site_name` or the title suffix repeated across the publisher's pages the
   lookup read); an organisation's name (a short line with no year ending in Group, Ltd, PJSC,
   Centre, Bank, Authority, Ministry, Council, Fund, Institute and the like); a date line ("March
   2026", "Sector Report | March 2026", "2026-03"); a sentence (more than twenty words, or six
   or more ending a sentence). Of the block's title lines (two to twenty words), the first
   carrying a year, else the first; with only banners (three words or fewer, no year, in
   capitals or run as a header across the opening pages) in the block, the longest of two
   words or more; a title-like line with no year directly above the title line in the block is
   read with it as one title. When nothing in the block reads as a title or a banner, the first
   line before the block's end that does is taken, and it counts no single word for `topic`.
   Then the **scope**, read from
   the title line first: global (`[]`) when it says global, world or worldwide; exactly the
   countries and the REGIONS' members it names, however many — aliases, capitals and major
   cities included (Dubai, Abu Dhabi and Sharjah are `AE`; KSA, Riyadh, Jeddah and Dammam `SA`;
   Doha `QA`, Kuwait City `KW`, Manama `BH`, Muscat `OM`, Cairo `EG`, Amman `JO`, Mumbai and New
   Delhi `IN`, and the like), regions GCC / Gulf Cooperation Council / Arabian Gulf / Persian
   Gulf / Gulf states / Gulf region / Gulf countries / "the Gulf" not followed by "of" or
   "Coast" (AE, SA, QA, KW, BH, OM; "the Gulf of Mexico" and "the Gulf Coast" name none), MENA / Middle East and North Africa (the GCC with EG, JO, LB, MA, TN, DZ, IQ)
   and ASEAN (SG, MY, ID, TH, PH, VN) — never a country inside an organisation's name (followed
   within two words by centre, center, bank, authority, ministry, council, chamber, agency or
   fund, or after one of them and "of"); and only when the title names none, the countries
   whose NAME the first 6,000 characters give at least twice, with address, contact and
   registration lines (an email or web address, Tel, Fax, P.O. Box, Floor, Street, Road,
   Suite, Ltd, Limited, LLC, Inc, GmbH, PLC, Registered, Copyright, ©, a postcode) and every
   line of a publisher's imprint block removed, and a nationality ("Saudi buyers") not counted:
   one to three of them, or four or more that all belong to one region; global when none pass,
   or four or more of no one region. A report whose scope does not cover the lookup's country
   is skipped `out_of_scope` and is not put in the library. The names, cities, regions and
   organisation words are curated from memory and unverified.
7. **Evaluate, then decide, after the landing check.** Nothing is filed until every
   candidate is decided. A paywall met anywhere in the lookup refuses every report it covers,
   and a doubt met anywhere holds it, whatever the search order; a report is its bytes, so
   the same file reached at two addresses is decided once, on everything the lookup met for
   either. **The landing check**: every report decided that no page in front of it named
   (linked directly, or reached from a page whose title and heading do not name its title
   line's stem) is searched for by its own page before it is decided, with up to THREE
   country-free searches through the industry search, one per distinct phrase,
   `site:<registrable domain> "<phrase>"`, stopping at the first that meets a wall covering
   the report. The phrases come, in order, from the title line as printed, the title
   block's other title lines and banners, the PDF's own `/Title`, the report's address and
   the address that served it after a redirect, each the longest run of consecutive
   printed words with no year or number in it, of two words or more ("Global Steel Outlook
   2026: Navigating Overcapacity" → `"global steel outlook"`). Of each search's results,
   only pages on the report's own registrable domain are read — never a result marked a PDF
   or whose address has a document file's extension, another domain or a re-upload host; a
   download-shaped address with no extension (`/download/…`, `/files/…`, `/dl/…`) is read as
   a page, and a file answering there is withheld — ranked by how many of the report's stem
   words their address and title share (ties in the search's order), at most 5 per search,
   each through the same robots.txt, fetcher and barrier rules as any page; at most
   `CAM_RETRIEVAL_INDUSTRY_MAX_CANDIDATES` landing checks per lookup, counted per report. On
   each page read:
   - a wall refuses the report `paywalled` when it covers it by item 5, **or when the page
     answers 402, or sells, links one report file at most, and its own title or heading
     names no DIFFERENT report** (a stem of three words or more that names no report with
     any of the report's stems, once the publisher's words and a shop's words — choose,
     select, your, licence, license, buy, basket, cart, add, order, online, shop, store,
     checkout, pricing, price, purchase, report(s), research, industry, market, download —
     are dropped; another edition's year does not make it different); that wall then walls
     the report's addresses too;
   - a page that sells and does not cover it, but prints one of its stems of two words or
     more anywhere in its text, HOLDS it (`selling_page_names_it`); one whose title names
     another report and whose text prints none of its stems is nothing. Every selling page
     the lookup read is read so for every report it decided on — the walk's landing pages
     and the roots in front of direct links too — except a wall remembered from an earlier
     lookup, whose page text is not kept;
   - a page that sells nothing and carries a doubt signal (item 5) HOLDS it
     (`doubt_on_page`); one that carries none and links the downloaded file's own host and
     path, or the address it answered at (strict, item 5), is **E1**, and the check reads on;
   - a **server's directory listing** — a `<title>` or first `<h1>` starting "Index of /",
     "Directory: /" or "listing directory /", that is a whole "<host> - /…" (the host's
     dots optional), that is a whole "Index of (bucket) <name>" with no leading slash, the
     name 3–63 lower-case letters, digits, "." and "-" (quoted or not, an optional trailing
     "/"), or containing "Directory listing for"; a `<title>` that is a bare path (starts
     with "/", no space); a "Parent Directory" or "[To Parent Directory]" link; a page that
     is one `<pre>` of links and nothing else (its `html`, `head`, `body`, `meta`, `link`
     and `title` aside); a first link `../`, `..` or "Go up" in a `<pre>`, or in a `<table>`
     whose header cells contain "name" and "last modified" or "size" (the first link
     outside its `th` / `thead`); a `<ListBucketResult>` element (S3); a
     `<table id="filestable">` or an `<input name="sharingToken">` (a Nextcloud or ownCloud
     share); or a `<ul id="files">` under a `<body class="directory">` or holding a link
     titled ".." (serve-index under its own title) — is read as a page that is gone: no E1, no doubt, and a
     note says so. Its WALL is read first, on every page a listing is checked on: a page
     that sells is a wall whatever else it looks like. A listing reached as the walk's
     landing page is skipped `no_report_link`, and one that is the root in front of a
     direct link vouches for nothing. "Directory listing for" in a page's prose, or a
     layout table's first link `../`, is no listing; an Apache index with its own header
     and `IndexIgnore ..` shows no sign, and is read as a page.

   **When no search gave E1**, the **directory pages** of the file's address (and of the
   address it answered at) are read next, nearest first and at most two
   (`/reports/2026/`, then `/reports/` for `/reports/2026/gso.pdf`; never the host's root, a
   query or a fragment), as pages through the same robots.txt, fetcher and barrier rules,
   within the report's cap of 15 pages read in all, on the same wall, doubt and E1 rules;
   one that cannot be read is no finding, and the report stays held for want of E1.

   **It fails closed**: when the vendor refuses or cannot answer (or refused earlier in this
   lookup, and is not asked again), when a page found cannot be read (robots.txt, a fetch
   failure; 404 and 410 are taken as gone), when the report has no title phrase, or past the
   cap, the report is HELD (`unchecked_paywall`), with a `held` receipt whose `no_barrier`
   is `{pass: null, detail: "whether the report is sold could not be checked: …"}` — could
   not tell, never a finding that it is sold; a publisher barrier met there keeps its
   barrier record, fails `no_barrier` (`pass: false`) and holds the report
   (`unchecked_paywall`). A check made that meets no wall passes `no_barrier`, and its
   detail names every query made (joined by "; ") and says "no paywall on <n> page(s) of
   <domain> the search found for this title" (adding ", and <m> more sell(s) without being
   shown to sell this report" when some do) or "the search found no page of <domain> for
   this title", and "; <n> page(s) its address sits under were read for it" when directory
   pages were read. Then, in order: the SHA-256 of every report a wall refused is recorded
   on that wall's `PaywallRecord` (`refused_sha256`; on the earlier lookup's record when an
   older wall refused it); an `active`, `held`, `stale` or `superseded` entry (of any
   industry, an approved one included) that a paywall met on this lookup covers, by the
   same covers rule (item 5, by any of the stems the entry is known by; by its SHA-256 for
   a licensed copy or for any wall that refused those bytes), is **withdrawn** (status
   `withdrawn`, a dated note), together with every other entry of the same bytes in every
   industry, and a `stale` or `superseded` one has its SHA-256 recorded on that wall's
   `refused_sha256` too; an `active` or `stale` entry a selling page met on this lookup
   links among two report files or more, and one at an address a page with a doubt signal
   linked, is **held** with every active and stale entry of its bytes in every industry,
   unless a reviewer approved it (item 8); each report the search
   decided on is refused, held or filed (item 8); each URL the library already held, found
   by its address and not downloaded again, is decided on everything this lookup met for
   that address or its bytes, its row put where it was met; the planned library entries
   still `active` are filed, except bytes this lookup refused, bytes withdrawn for any
   industry, bytes a reviewer rejected for another industry when no reviewer approved this
   entry, and bytes another industry holds for a doubt.
8. **The outcome lattice: one outcome per report, the strongest wins.** **REFUSED**
   (`paywalled`, an `unconfirmed` receipt, `free_release` `pass: false`): a wall covers it
   by item 5, a page the landing check found covers it by item 7, its own first pages
   carry a buyer's marker, a subscriber's line or a marker with no open line, the same
   bytes are withdrawn for any industry (skip `withdrawn`), or a stored `PaywallRecord` of any
   lookup, whatever its window, records the bytes (its `sha256` or `refused_sha256`). Bytes
   this lookup downloads and refuses under ANY lookup's wall withdraw every `active`, `held`,
   `stale` or `superseded` entry of them, in every industry, by the bytes alone, listed in the
   completion event's `withdrawn`. **HELD** (row `held_for_review`, a
   `held` receipt, `free_release` `pass: null`): its `held_reason` is the strongest of
   `selling_page_links_it`, `selling_page_names_it`, `doubt_on_page`, `licence_conflict`,
   `sample_of_paid`, `unchecked_paywall` and `no_free_release` (none of E1 and E2 found).
   **FILED** (`free_release` `pass: true`, naming the page or quoting the line) only with
   **E1** — a page on any host of the report's registrable domain, no re-upload host and no
   server's directory listing, that carries no selling wording and no doubt signal and links
   the downloaded file's own host and path, or the address it answered at (strict): the
   walk's landing page, the host's root in front of a direct link, a page the landing check
   read, or a directory page of the file's address — or **E2**, a named open licence line
   with no marker (item 5), and nothing above. A wall beats a doubt and a doubt beats
   evidence, wherever in the lookup each is met; a reviewer's approval beats a doubt met
   later, never a wall. The same bytes already held for this industry are not held again
   (the row names that entry, quoting the hold's own detail when this lookup held it); a URL
   the library holds as `held` is not fetched (the row names the entry, `receipt_id` null).
   The same bytes held as an `active` entry and met with a doubt (`selling_page_links_it`,
   `selling_page_names_it`, `doubt_on_page`, `licence_conflict`, `sample_of_paid`) move
   every unapproved active and stale entry of them, in every industry, to `held` (a stale
   entry of this industry's first, before the library is asked about the bytes); an approved one
   stays `active` and is filed into the case from the library (`free_release` passes,
   "filed on a reviewer's approval, which a doubt met since does not undo"); met with no
   evidence or no check made, the active entry stands and is filed into the case from the
   library (`free_release` passes, saying so). **A download refused once its bytes were
   read** (`too_old`, `off_topic`, `out_of_scope`, `period_unknown`, `not_full_report`)
   keeps that row's skip, but what the lookup met for its bytes is applied once every
   candidate is decided: a wall covering an address, a stem, a year or the bytes withdraws
   every `active`, `held`, `stale` or `superseded` entry of them and records them in the
   wall's `refused_sha256`, and the strongest doubt (the page's, the file's own licence
   conflict or sample wording, rule (c), or a selling page printing a stem) moves every
   unapproved `active` and `stale` entry of them, in every industry, to `held`; a doubt met
   on a report the library's own answer skips (a later edition here, the bytes
   `withdrawn`, `retired` or `rejected_by_reviewer`) moves them so too before that skip is
   written. **Across industries**: bytes a reviewer
   rejected for another industry, with no entry of this industry's, are skipped
   `rejected_by_reviewer` (not fetched again when matched by address), and an unapproved
   active entry of this industry's of the same bytes is filed into no new case; bytes
   another industry holds for a doubt are held for this industry too — a new entry with the
   other entry's reason and the detail "held for <industry> on a doubt", or this industry's
   unapproved active entry moved to held in those words, or, for an approved one, a held row
   pointing at the other industry's entry while it is filed into no case; bytes another
   industry holds for `no_free_release` or `unchecked_paywall` do not override this
   industry's own E1 or E2. A report already known to be held (a doubt in front of it, a
   licence conflict, a sample's wording) does not count toward the reports wanted, nor does
   an active entry another industry holds for a doubt. A held report is stored once in the
   library (`<data_dir>/retrieval/library/<sha256>.<ext>`) as a `held` entry, filed into no
   case.
9. **Library, then file** (a report item 8 files). The same bytes already held as an entry
   that is neither `active` nor `held`, or a later edition from the same publisher
   (registrable domain and title stem), are skipped; the same bytes held as `held` give the
   held row (item 8). The same bytes held as an `active` entry are re-scoped as they read
   now and filed under that entry.
   Otherwise the bytes are kept once (`<data_dir>/retrieval/library/<sha256>.<ext>`), filed
   through §3's internal route (`origin: retrieved`, `doctype_code: industry_report`,
   `kind: industry_report`, `party_id: null`, the licence notes in `meta`), and a
   `LibraryEntry` and a `LibraryLink` are written. The document service files a retrieved
   `kind: industry_report` with **no party, ever**: it forces `party_id` to null and runs no
   party inference. `period_label` is `<period> <publisher host> <title stem,
   hyphenated>-<hash>`, e.g. `2026 ferrum-research.example global-steel-outlook-4eb901`, and
   the filename `<host>_<stem>_<period>-<hash>.pdf`
   (`ferrum-research.example_global-steel-outlook_2026-4eb901.pdf`), so every copy names its
   publisher in its citations and in the Sources appendix. **Every label and filename ends with
   `-<hash>`, the first 6 hex characters of the report's sha256** (of its host and title for an
   entry with none), so two reports never share a label or a filename, two editions of one
   host, stem and year included. A label longer than 64 characters is fitted by shortening the
   stem first (at a hyphen where one falls inside); the host is shortened only when it would
   leave the stem fewer than 8 characters. A label filed before the hash was always added is
   not rewritten. **A new
   entry is created only when the case accepted the filing**; a quarantined or refused filing
   writes its receipt and adds nothing to the library. Every other active entry from the same publisher with the same
   title stem and different bytes, unless it is the later edition, becomes `superseded`:
   later by period, then within a year by `published_on` when both copies state it, and
   otherwise the copy met later is the reissue.
10. **Receipts** for every download, filed or not: `route: "industry_library"`, the four check
   keys worded for a publisher, `publisher_host` and `licence_notes` (R8), and on every report
   decided on the lattice `free_release` (item 8). A held report's receipt is `held`, with
   `document_id` null and `no_barrier` as the checks found it (passed; `pass: null` when its
   landing check could not be made; failed when a barrier was met). A receipt that ends
   a report unfiled otherwise is `unconfirmed` and carries a FAILED check naming why: `no_barrier`
   (sold, `pass: false`, with `free_release` `pass: false`), `in_scope` (`out_of_scope`), `newest` (`superseded`: a newer
   copy or later printing is held), `library_open` (the library no longer files it into this
   case: retired bytes, bytes a reviewer rejected for any industry, or a report filed into
   this case once and removed), or the confirmation's own `topic`, `year`, `full` (`full`
   also for `not_a_report`). The same bytes held under another status fail the check that
   status stands for: `withdrawn` (any industry) → `no_barrier` and `free_release`,
   `superseded` → `newest`, `stale` → `year`, `retired` and `rejected_by_reviewer` →
   `library_open`.

**Staleness is applied wherever the library is read** (each industry lookup, and `GET
/library`), by the published `industry_report` rule of the document validity master
(ADR-0041), fetched by `resolver.fetch_validity_rule` (`GET /api/masters/published/validities`,
3-second timeout; it raises when the master cannot be read; when the `200` body is not a
list of rows (`null`, a string, an object wrapping the rows), logging "the published document
validity rules are not a list of rows, so the document validity master is read as one that
could not be read"; and when the list holds a row that is not an object or has no string
`doctype_code` (a blank one included), logging "the published document validity rule (no
doctype) v<version, or ?> cannot be parsed, so the document validity master is read as one
that could not be read" — in each case as the document service reads such a body or row; an
empty list, or one of rows for other types only, is "no rule"; and it returns the row as
published) through `industry.read_validity_rule`, which raises `UnreadableRule` for a
published row `Rule.from_payload` cannot parse (an unknown `unit` or `measured_from`, a
`valid_for` out of range or not a strict integer) and logs "the published document
validity rule industry_report v<version> cannot be parsed, so it is read as a master that
could not be read" once per read, ONCE per lookup — after the country gate, before the
library — and once per list, each with no database session open.
- **A rule is published**: an `active` entry whose validity ended before today becomes
  `stale` and is filed into no new case. Validity runs from 31 December of its
  `period_year` under a rule measured from `period_end`, and from its `fetched_at` under a
  `received` rule or when it has no period year (`validity.library_valid_until`). Its
  `note` becomes `"its validity ended on <d MMMM yyyy>: industry_report documents are valid
  for <span> from the end of their period (<period_year>) under the document validity
  master (v<version>), as of <yyyy-mm-dd>"`, or, from receipt, `"… valid for <span> from
  receipt, and it was fetched on <d MMMM yyyy> (document validity master v<version>), as of
  <yyyy-mm-dd>"`.
- **No rule is published**: an `active` entry whose `period_year` is older than
  `CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS` becomes `stale`, note `"its period (<year>) is older
  than <n> years (retrieval_industry_max_age_years), as of <yyyy-mm-dd>"`, exactly as before.
  For N whole years from period end the two give the same entries.
- **The master cannot be read, its rule row cannot be parsed, or its published read is
  not a list of rows or holds a row that is no rule** (the same outage, never "no rule"): nothing is marked stale or valid again on that read; a
  lookup notes "the document validity master could not be read, so no library report was
  marked stale or valid again on this lookup, and the reports filed from the library were
  not checked against the published document validity rule: the age limit in
  retrieval_industry_max_age_years (<n> year[s]) applied instead", takes its year floor
  from the setting (item 6), and files from the library no `active` entry whose
  `period_year` is older than the setting (`year < today.year - <n>`, in memory, nothing
  marked), counting none of them among the reports the case holds and noting "<k> library
  report(s) are older than the age limit in retrieval_industry_max_age_years and were not
  filed; none was marked stale"; a list answers `200` with the library as it stands. A
  warning is logged.
- **Revival** (a rule is published): each `stale` entry the rule finds valid today is read as
  the startup sweep reads an entry (below), oldest period first, and ends where the sweep
  would leave it: its library bytes read today as a licensed copy → `withdrawn`, with the
  sweep's copy wall written (`note` `"… then withdrawn on <date> as the document validity
  master made it valid again: its own first pages say it is a licensed copy ('<marker>') …"`);
  bytes in any `PaywallRecord`'s `sha256` or `refused_sha256` (whatever its window), bytes
  withdrawn for any industry, bytes of any industry's `retired` entry a reviewer rejected
  (its own included, approved or not), or a stored paywall covering it → left `stale`;
  bytes another
  industry holds for a doubt reason, or its own licence conflict → `held` for the strongest
  of those reasons (`held.detail` "Held for an analyst's review: <the reason's words>
  (held for <industry> on a doubt)", or "(its first pages say '<line>')"), unless a
  reviewer approved it, when it is left `stale`; otherwise `active` only
  with `approved_by` set or a receipt whose `free_release` passed (on E2 alone, only while
  its bytes still read as a named open licence), and else `held` as `no_free_release`,
  `held.detail` exactly "Held when a longer document validity rule made it valid again: it
  has no approval and no evidence of a free release." (why it has none — filed before
  free-release evidence was required, or on a line no longer E2 — is in its note). Its note gains `" | then valid again under the document validity
  master (v<version>): industry_report documents are valid for <span>, so this one is valid
  until <d MMMM yyyy>, as of <yyyy-mm-dd>"` (and, when held, `"; then held: <why>"`), and a
  revived `active` entry is put through supersession as an approval is, so one beside a
  newer active edition ends `superseded`, unless the library will not file that edition
  (`industry.will_not_file`, below), which then supersedes nothing. A revival-held entry has `held.case_id` and
  `held.lookup_id` null. One pass sees its own changes: each is flushed as it is made,
  unapproved entries are read before approved ones (each group oldest period first), and
  one copy wall is written per SHA-256. A lookup's notes count the entries made stale,
  valid again (and how many of those superseded), held and withdrawn. Only `stale` entries
  are read, and with no rule published nothing is revived. A list can therefore write: the
  copy wall of a revived licensed copy.
- **What the rule changed is logged and audited**: a lookup or a list that, under a
  published rule, marks stale, revives (`active` or `superseded`), holds or withdraws
  anything logs one line, "<where>: the industry library under the document validity
  master (v<version>): <a> marked stale, <b> valid again, <c> held, <d> withdrawn, <e>
  superseded"
  (`<where>` `library list` or `industry lookup <lookup_id>`), and, after its session
  closes, emits ONE `settings.retrieval_library_validity_applied` (configuration-family;
  `entity_type: retrieval_library`, `entity_id: industry_report`, `entity_label` "Industry
  library", no `case_id`, the requesting principal as actor; `detail: {via: "library_list"
  | "industry_lookup", rule: {doctype_code, doctype_name, valid_for, unit, measured_from,
  version}, counts: {stale, revived, held, withdrawn, superseded}, entry_ids: {stale: [id],
  revived: [id], held: [id], withdrawn: [id], superseded: [id]}, lookup_id?}`, `lookup_id`
  on a lookup's alone; `superseded` lists the `active` editions a revived entry superseded,
  and an entry the same pass revived and then saw superseded is listed once, under
  `revived`). Nothing changed, or no rule published, writes neither.

A `held` entry does not go stale while held. Cases that already hold a stale, superseded,
withdrawn, retired or held report keep their copies, each under its own retention and legal
hold.

**The held queue.** A `held` entry is filed into no new case, planned for none, counted in
none of the reports a lookup wants or files, and supersedes nothing and is superseded by
nothing; a wall that later covers it withdraws it. Its `cases_filed` still counts the cases
that hold a copy from before it was held. Its bytes are kept in the library's storage by
SHA-256, as any entry's, and are filed as no document; a reviewer reads them through `GET
/library/{id}/file` (below). A reviewer approves it (`POST /library/{id}/approve`, below),
when it becomes `active` (or `superseded`, beside a later edition already active, or
`stale`, when the published validity rule has expired it) and every
case of the industry, the case that held it included, is filed it on its next lookup; or
rejects it by retiring it, which also deletes its bytes unless another `active` or `held`
entry has the same SHA-256. The row, its SHA-256 and its addresses stay, so a later search
that finds the report, in any industry, neither files nor holds it again
(`rejected_by_reviewer`).

**The startup sweep.** At every service start, before anything is served, every `active` and
every `held` entry is read again, and every `stale` and `superseded` one for a licensed copy
alone, idempotently, and the log counts what was withdrawn and what was held:
- its own library bytes are read by today's licence reading (item 5). A **licensed copy** is
  `withdrawn`, approved or not and whichever of the four statuses it had (note `"… then withdrawn on <date> at service startup: its own
  first pages say it is a licensed copy ('<marker>') …"`), and one `PaywallRecord` per
  SHA-256 is written for it: `site_key` the entry's registrable domain, `url` its final or
  source URL, `quote` the marker, `urls` its addresses, `sha256` and `refused_sha256` its
  bytes, `lookup_id` `""`, kept for `CAM_RETRIEVAL_TERMS_REREAD_DAYS` — so every lookup and
  every approval refuses those bytes, and the file route serves them to no one. An `active`
  or `held` entry's **licence conflict** is held as `licence_conflict`, unless a reviewer
  approved the entry or it is held already for a stronger reason;
- an unapproved `active` entry whose receipt has no `free_release` check with `pass: true` is
  held as `no_free_release`, `held.detail` "Held for an analyst's review: … (filed before
  free-release evidence was required; held for a reviewer)"; one whose receipt passed on E2
  alone is held the same way, with "filed on a line of its own first pages that is no longer
  evidence of a free release (E2 is now a named open licence); held for a reviewer", unless
  its first pages still state a named open licence (an unreadable copy is held). An entry
  filed on E1 stands.

A swept entry has `held.case_id` and `held.lookup_id` null, and its `note` gains `"… then held
on <date> at service startup: <why>"`.

**A paywall is remembered by the library, not as a barrier.** `PaywallRecord`s live in
`industry_paywalls`, are read by industry lookups, by revival and the startup sweep, and by
the library routes (approve's covers check, and every route's `has_file` and the file route's
`410` by the SHA-256s a record holds, whatever its window), and, like barrier records, are
stored and not served: no route lists, serves or lifts one, and one past its window covers
nothing by its addresses, titles or years, and is not deleted. **The SHA-256s a record holds
are refused whatever its window**, everywhere: a lookup refuses a download of them as
`paywalled` (and withdraws every entry of them), files no library entry of them (note "'<title>'
was not filed from the library: a paywall the library recorded refused these same bytes as a
paid report (<where>, '<quote>'), and bytes refused as sold are refused for good"), approve
answers `409`, revival leaves them stale, and the file route answers `410`. **An `active`
entry the library will not file** (`industry.will_not_file`: bytes a stored wall records,
whatever its window; bytes withdrawn under another entry; or bytes a reviewer rejected for
another industry while no reviewer approved this entry) is not counted among the reports the
library holds for the industry (so the lookup still searches when it is all the library
holds), a report found on the lookup is never skipped as `superseded` for it (it is filed,
where it was skipped with "the library holds a later edition from <site>: '<title>'
(<edition>)"), and an approval or a revival beside it is never `superseded` by it; its status
is left as it is, and the lookup notes, once, naming a wall first where one records the
bytes:
- "'<title>' was not filed from the library, is not counted among the active reports it
  holds for <industry name>, and is no later edition of any report this lookup finds: a
  paywall the library recorded refused these same bytes as a paid report (<where>,
  '<quote>'), and bytes refused as sold are refused for good";
- "'<title>' was not filed from the library, is not counted among the active reports it
  holds for <industry name>, and is no later edition of any report this lookup finds: the
  same bytes are withdrawn from the library as '<twin title>'";
- "'<title>' was not filed from the library, is not counted among the active reports it
  holds for <industry name>, and is no later edition of any report this lookup finds: a
  reviewer rejected the same bytes as '<rejected title>' for the <industry> industry, and no
  reviewer has approved them for this one".

These replace "'<title>' was not filed from the library: <why>" for an entry planned from the
library; that note stays for an entry refused during the lookup or planned by its address,
and "the library holds N active report(s) …, so nothing was searched" keeps its words, N
leaving these entries out. A paywall never
keeps a company's own entity lookup off its site.

- `POST /api/retrieval/industry-lookups` (`retrieval:run`)
  `{case_id, industry_code?, country?, refresh?: bool (false), max_reports?: int (1–20)}`
  → **`202 IndustryLookup`**, status `running`, on a thread of its own (inline under
  `CAM_RETRIEVAL_RUN_INLINE`); poll `GET /industry-lookups/{id}`. **Refused first while the
  master switch is off** (`409 internet_documents_off`) **or cannot be read** (`503
  upstream_unavailable`), even when the library alone would answer, because filing a library
  copy is serving it: no row and no `requested` event (ADR-0042, above). `case_id` is an id and the case
  is scoped as everywhere here (`404` unknown, `403` another analyst's). `industry_code`
  (`^[A-Za-z0-9_.-]{1,64}$`) defaults to the case's own; `422` when the case has none and none is
  given. The industry's NAME and its sector come from the published industry master, because
  the search and the topic check read names and a slug finds nothing: an industry the master
  does not publish is a `422`, and a master that cannot be read a `502 upstream_unavailable`
  (nothing is searched on a slug). `country` (≤ 8) is one of three things:
  - **blank or absent**: the case's first country of exposure. That lookup files the country's
    entries together with the global ones.
  - **an ISO2 code or an alias** such as `uk`, which must be **one of the case's countries of
    exposure**. Anything that does not normalise to two letters is a `422` ("country is a
    two-letter ISO code, such as AE, or 'global'"). A country the case is not exposed to is a
    `422` naming the case's countries ("XX is not one of this case's countries of exposure
    (AE, SA); name one of them, or 'global'").
  - **`"global"`** (in any letter case): global reports alone. It is gated on the case's first country of
    exposure, runs country-free searches, and is filed only global entries.

  A case with no country of exposure gives a lookup with `country: ""` (or `"global"` with
  `gate_country: ""`), which stops at the gate (`blocked`). `max_reports` is how many the case
  should hold; absent, it is `CAM_RETRIEVAL_INDUSTRY_MIN_REPORTS`. Asking for more than the
  minimum starts no search while the library holds the minimum.
  Audit: `retrieval.industry_lookup` twice — `phase: "requested"` from the route
  (`detail: {phase, industry_code, country, gate_country, refresh, max_reports}`, `country`
  being `"global"` or the ISO2 as in `IndustryLookup`) and `phase: "completed"` from the engine
  (`detail: {phase, status, industry_code, country, gate_country, clearance, refresh,
  from_library, fetched, filed: [library_entry_id], documents: [document_id], skipped: int,
  held: [library_entry_id], withdrawn: [{entry_id, title, industry_code, publisher_host, source_url, sha256, wall_url,
  quote, cases_holding: int, this_case_holds: bool}], library_held: [{id, reason}],
  library_superseded: [library_entry_id], library_stale: [library_entry_id], receipts:
  [receipt_id]}`). `held` is this industry's entries held for a report the lookup decided
  (its `held_for_review` rows). `withdrawn` is every entry a wall withdrew, an entry whose
  bytes this lookup downloaded and refused under an EARLIER lookup's wall included (its `note` then
  reads "withdrawn on <yyyy-mm-dd> by industry lookup <id>: its bytes were downloaded on
  this lookup and refused as sold under a wall industry lookup <wall's lookup id> met:
  <where> ('<quote>'), …", and "a wall the library recorded itself" stands for a wall no
  lookup met). The three `library_*` lists name every other entry the
  lookup moved that no other event names: `library_held` each entry moved to `held` by a
  doubt, from any path and in any industry, with its `held_reason`; `library_superseded`
  each edition a report the lookup filed superseded; and `library_stale` each entry the age
  setting staled where no rule is published (under a published rule the stale marks are in
  `settings.retrieval_library_validity_applied`, and `library_stale` is `[]`). An entry can be
  in both `held` and `library_held`. A withdrawal
  has no audit action of its own: `withdrawn` counts the other cases that hold a copy and does
  not name them, and each holding case is found through the entry's
  `retrieval.industry_report_filed` events. `retrieval.industry_report_filed` is emitted once
  per filing
  (`entity_type: retrieval_library_entry`, `detail: {lookup_id, document_id, receipt_id,
  from_library, industry_code, publisher_host, source_url, sha256, period, licence_notes}`).
  All three carry the case's `case_id`, so they are case-family.
- `GET /api/retrieval/industry-lookups?case_id=&limit=` (`retrieval:run` or `retrieval:read`;
  limit 1–500, default 100) → `{items: [IndustryLookup]}`, newest first. An analyst without
  `case_id` gets their own cases' lookups.
- `GET /api/retrieval/industry-lookups/{id}` (same) → `IndustryLookup`.
- `GET /api/retrieval/library?industry_code=&country=&status=&limit=` (`retrieval:read` or
  `retrieval:run` — a library entry is a published report and its publisher and names no
  company the bank is examining; business_admin holds neither and gets a `403`; limit 1–2000,
  default 500) → `{items: [LibraryEntry], internet_documents: "on"|"off"|"unreadable"}`, most
  recently fetched first; `internet_documents` is where the master switch stands (ADR-0042), and
  while it is not `on` the list is served as it stands and the validity rule (below) is neither
  read nor applied. `country=<ISO2>`
  (≤ 8, an alias normalised) returns every entry whose `countries` name that country AND the
  global ones, which is what a case in that country is filed; `country=global` the global ones
  alone. The country is matched in the service after the other filters and before `limit`,
  because a list of markets cannot be matched by one column query on SQLite and PostgreSQL
  alike. `status` one of `active`, `stale`, `retired`, `superseded`, `withdrawn`, `held`
  (`?status=held` is the held queue). Staleness is brought up to date before the read, by
  the published validity rule read once before the session opens, with revival (above); a
  master that cannot be read, a rule row that cannot be parsed, or a published read that is
  not a list of rows or holds a row that is no rule, marks nothing and still answers `200`. A list that changes anything under the rule logs one line and emits one
  `settings.retrieval_library_validity_applied` (above), its actor the reader. Each entry is served
  with `has_file`, `bytes_deleted` and `bytes_refused` as the library's storage stands now
  (`bytes_refused`: a `PaywallRecord` records its SHA-256, whatever the record's window): `has_file` is
  false for every entry the file route answers `410` for (below), and for one whose bytes
  are gone. `bytes_deleted` is `rejected and not has_file`, so a rejected entry whose bytes
  a wall records reads `bytes_deleted: true` even while its bytes are on disk; they are
  served to no one either way.
- `GET /api/retrieval/library/{id}/file` (`retrieval:review`) → the entry's bytes, for the
  reviewer deciding a held report. Refused first, and the copy not opened, while the master
  switch is off (`409 internet_documents_off`) or cannot be read (`503 upstream_unavailable`),
  whatever the entry (ADR-0042). `Content-Type` is the entry's own `content_type` only when
  the library files that type (`application/pdf`, or
  `application/vnd.openxmlformats-officedocument.wordprocessingml.document`), else
  `application/octet-stream`; `Content-Disposition: attachment; filename="<the entry's
  filename, reduced to letters, digits, '.', '_' and '-'>"` (`industry-report` when nothing
  is left); `X-Content-Type-Options: nosniff`. It serves a held, active, stale, superseded or
  retired entry whose bytes the library keeps and that it serves to someone (below). `404` unknown entry, and `404` (`library file`)
  once the bytes are gone, as a rejected held entry's are unless another `active` or `held`
  entry has the same SHA-256; **`410`, error code `gone`, message "Withdrawn as a paid report; the
  library does not serve it."** for bytes the library serves to no one — a `withdrawn` entry;
  a `retired` one whose `retired_from` is `withdrawn`, or, with `retired_from` null (retired
  before the column was kept), whose `note` records "withdrawn on <yyyy-mm-dd>"; and **any
  entry, whatever its status, whose SHA-256 a `PaywallRecord` records** as its `sha256` or in
  its `refused_sha256`, whatever the record's window — the message being **"Refused as a paid
  report; the library does not serve it."** for every such entry that is not `withdrawn`
  (`held`, `active`, `stale`, `superseded` or `retired`, one retired after its withdrawal
  included), which nothing withdrew, and "Withdrawn as a paid report; the library does not
  serve it." for a `withdrawn` one and for a copy a wall took out that no record names;
  `403` without `retrieval:review`. Audit:
  `retrieval.library_file_downloaded`, `entity_type: retrieval_library_entry`, `case_id` the
  case that held the entry while it is `held` and none otherwise (`detail: {status,
  held_reason, industry_code, publisher_host, sha256, size_bytes}`, `held_reason` `""` unless
  held). It files nothing anywhere.
- `POST /api/retrieval/library/{id}/retire` (`retrieval:review`) `{note: str (1–2000, required,
  whitespace collapsed)}` → `LibraryEntry`, status `retired`. `404` unknown, `409` already
  retired; an `active`, `stale`, `superseded`, `withdrawn` or `held` entry may be retired.
  **A note the entry already has is kept**, and the retirement's follows it: the entry's `note`
  becomes `"<its note> | then retired: <note>"`, or the retirement's note alone when it had none
  (the event's `detail.note` is the retirement's note, and it keeps `previous_status`). It is
  filed into no new case, a later search that finds it again does not put it back, and the cases
  that hold it keep their copies. The entry records the status it was retired from
  (`retired_from`, stored and not served). **Retiring a `held` entry is the reviewer's
  rejection**, for every industry: its library bytes are deleted too, unless another `active`
  or `held` entry has the same SHA-256, and a later lookup of any industry that finds the same
  bytes or address neither files nor holds it (`rejected_by_reviewer`); the entry served back
  keeps its `sha256` and `source_url`, has `has_file` false and `bytes_deleted` true when the
  bytes went. **While the master switch is off, a `held` entry is not rejected** (`409
  internet_documents_off`, `503 upstream_unavailable` when it cannot be read, after the `404`
  and the `409` "already retired"): a reject deletes the bytes the switch keeps. Any other entry
  is retired as ever (ADR-0042).
  Audit: `settings.retrieval_library_entry_retired`, configuration-family with no `case_id`
  (`detail: {note, previous_status, industry_code, country, publisher_host, sha256, cases_filed,
  bytes_deleted: bool}`, `bytes_deleted` true only when a held entry's bytes were deleted).
- `POST /api/retrieval/library/{id}/approve` (`retrieval:review`) `{note: str (1–2000, required,
  whitespace collapsed)}` → `200 LibraryEntry`, status `active` (or `superseded` or `stale`,
  below), `held: null`, `approved_by` and `approved_at` set, `note` `"<its note> | approved: <note>"` or `"approved: <note>"` when it
  had none. The published `industry_report` document validity rule is read ONCE before the
  session opens (as the list reads it), after the master switch: **refused first while the
  switch is off** (`409 internet_documents_off`) **or cannot be read** (`503
  upstream_unavailable`, "… so the report was not approved."), because the reviewer cannot open
  the copy (ADR-0042). **An entry the rule says has expired is approved
  `stale`** (still `200`), `approved_by` and `approved_at` set and `" | then <the stale
  note>"` added after the approval in its note ("its validity ended on <d MMMM yyyy>: …",
  as `mark_stale` writes it), and no supersession is run, so a later, longer rule revives
  it on that approval. **With no rule published, the age setting decides the same way**,
  by `mark_stale`'s own arithmetic: an entry whose `period_year` is older than
  `CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS` is approved `stale` (`200`), its note gaining `"
  | then its period (<year>) is older than <n> years (retrieval_industry_max_age_years), as
  of <yyyy-mm-dd>"`, with no supersession and no `503` on that path. **Supersession is
  re-run** by the lookup's rule (same industry, same publisher's
  registrable domain, same title stem, other bytes): when an `active` later edition or later
  printing exists, the approved entry is served `status: "superseded"` with `superseded_by` its
  id and `" | superseded by '<title>' (<published_on or period>[, a reissue of the same
  year]), already in the library"` added to its note — still `200`; otherwise every older such
  `active` entry becomes `superseded` by it. **A later edition the library will not file**
  (`industry.will_not_file`, above) is never that later one: beside it the approved entry is
  served `status: "active"`, `superseded_by: null`, its note gains no "| superseded by …",
  the event's `superseded_by` is `""`, and that edition is left as it is. Refused, in this order: `404` unknown; `409` "this
  report is not held for review (it is <status>)" when it is not `held`; **`503`
  `upstream_unavailable`** "the document validity master could not be read, so whether this
  report is still valid is not known and it is not approved; try again when the master can
  be read" while the master cannot be read, or answers with an `industry_report` rule row
  that cannot be parsed, a body that is not a list of rows, or a list holding a row that is
  no rule (not an object, or no string `doctype_code`); `409` "a paywall now
  covers this report: <where> ('<quote>'), so it is not approved as a free release" when a
  stored `PaywallRecord` still in its window covers it, by the covers rule (item 5) against the
  entry's stems, addresses and SHA-256 — its period read from its cover's printed year alone,
  and any domain's record that refused its bytes, or is a licensed copy of them, included;
  `409` "these bytes were refused as a paid report under <the record's url> on <the day it was
  met, yyyy-mm-dd, or "a day not recorded">: '<quote>', and bytes refused as sold are refused
  for good, so it is not approved as a free release" when no record in its window covers it but ANY record, whatever
  its window, records the entry's SHA-256 as its `sha256` (a copy wall) or in its
  `refused_sha256` (the newest such record; bytes refused as sold are refused for good, as the
  file route's `410` and revival read them); `409` "the report's own first pages
  say it is a licensed copy ('<marker>'), so it is not approved as a free release" when the
  library's bytes of it read so by today's licence reading; `409` "these bytes were withdrawn
  from the library as '<title>' (the <industry_code> industry's entry) because a paywall
  covered them, so they are not approved as a free release" when another entry of the same
  bytes is `withdrawn`; `422` a missing, blank or over-long note; `403` without
  `retrieval:review`. Approving one industry's entry approves only that entry. It files nothing
  into any case: the case that held it, like every case of the industry, is filed it from the
  library on its next lookup. Audit: `settings.retrieval_library_entry_approved`,
  configuration-family with no `case_id`, `entity_type: retrieval_library_entry` (`detail:
  {note, held_reason, industry_code, country, publisher_host, sha256, case_id, status,
  superseded_by, supersedes: [entry_id]}`, `case_id` being the case that held it, `""` when
  none was recorded; `status` what the entry is now, `active`, `superseded` or `stale`;
  `superseded_by` the later entry's id or `""`; `supersedes` the ids of the older entries it
  superseded).
- `GET /api/retrieval/receipts/{id}` and `GET /receipts?document_id=` serve industry receipts
  too. **An industry receipt is every case's that the library filed the report into**, because
  it is the permission that case's copy rests on: an analyst who owns such a case may open it,
  and is shown it with `case_id`, `lookup_id` and `document_id` null (they are the fetching
  case's). `GET /receipts?document_id=<a library-filed copy>` returns the receipt of the
  download that brought the report into the library. `GET /receipts/{id}` answers `403` to an
  analyst none of whose cases holds the report.

An industry lookup still `running` at startup is marked `failed` with the same note as an entity
lookup. Industry lookups add nothing to `country_stats`, the fallback pile, the review queue or
the register. The library columns added after the first build (`countries`, `published_on`,
`stems`, the held queue's `held_reason`, `held_detail`, `held_case_id`, `held_lookup_id`,
`approved_by`, `approved_at`, and `retired_from`) are added at startup to a table an earlier
build made; an entry written before them reads as scoped to its one `country`, dated by year
alone, known by its title stem and the stems its addresses spell until a lookup reads it
again, and never held; one retired before `retired_from` existed is read as a rejection when
it carries a held reason and no approval. So are the lookup column `held` (null on an earlier
row, served as `[]`) and the paywall columns `sold`, `years`, `sha256`, `period`, `files` and
`refused_sha256` (one written before `files` holds nothing by (c), and one written before
`refused_sha256` covers no bytes by it). The startup sweep (above) runs after the columns are
added. A `PaywallRecord` is read with the cover the build that wrote
it gave it, which fails closed until its window ends: one written before `period` narrows
nothing by year; one written before `sold`, `years` and `sha256` (round one's) covers every
report file its page linked and every stem its title, heading and link texts named, and a
licensed copy's such record walls by its title stem, other editions included.

### Countries and counts (spec §7, §10, §6 layer 3)

- `GET /api/retrieval/countries` (`retrieval:run` or `retrieval:countries`) →
  `{edition: str, demo_clear_all: bool, questions: {q1..q6: str}, groups: [str], countries: [Country]}`,
  in the specification's order. `questions` are §7's six, verbatim.
- `PATCH /api/retrieval/countries/{iso2}` (`retrieval:countries`)
  `{group?, cleared?: bool, feed_confirmed?: bool, classification?: {q1..q6: str (≤4000)}, signoff_ref: str (≤200)}`
  → `Country`. **`signoff_ref` is required for any change** (`422`): a country change is a
  recorded legal decision, and the service records that a sign-off was given and its
  reference, never a judgement of its own. `group` must be one of the six; `official_feed`
  only for a country that has a feed, and `feed_confirmed` likewise (`422`). Classification
  answers merge into the stored six; another key is a `422`. A request that changes nothing is
  a `422`. Each change appends `{at, by, signoff_ref, changes: {field: [from, to]}}` to the
  row's `history` and emits `settings.retrieval_country_updated` (configuration family).
- `GET /api/retrieval/stats` (`retrieval:countries`) →
  `{edition, by_country: [CountryStats], unknown_country: CountryStats, fallback_items: int}`.
  Counters incremented as each lookup finishes — not a count over the lookups table, so they
  survive lookup retention and business_admin reads them without reading a table that names
  companies. `unknown_country` (`iso2: ""`) counts lookups whose country was never established.
  A lookup the country gate stopped counts as `blocked` and adds 0 to `fallback_items`: a
  missing sign-off is not a licence case. So does a lookup that sent nothing because
  `CAM_RETRIEVAL_CONTACT` is unset, whatever its own status: a missing line of configuration
  is not one either. So does a lookup the master switch for documents from the internet
  stopped while it ran (ADR-0042), which opens no fallback; one refused at the route is not
  counted at all. All of them count in `fallback_rate`, which is every lookup that did not
  finish automatically.

**No country is cleared by default.** The service seeds the countries table at startup from
`retrieval.countries.COUNTRIES`, inserting missing rows only and never overwriting one, so a
restart cannot undo a sign-off. The **demo overlay** `CAM_RETRIEVAL_DEMO_CLEAR_ALL` (unset =
follow `CAM_DEV_MODE`) clears every country when a row is READ — `effective_cleared = cleared
OR overlay` — and is never written to a row; under it the on-hold and unclassified groups take
the company-site route through the four checks, and every check and barrier still applies.
An explicit `true` outside dev mode logs a warning at startup.

### Shapes

```
KINDS = annual_report | audited_financials | interim_report | results_announcement |
        investor_presentation | earnings_call | esg_report | governance_report |
        credit_rating | prospectus
# filed as the doctype of the same code, except audited_financials -> annual_report: one
# statutory filing answers both and is filed ONCE, under one type. Seven of those doctypes
# were added for this (seed/doctypes.json, off the bank's list, never critical):
#   interim_report "Interim / Quarterly Report" · results_announcement "Results Announcement"
#   investor_presentation "Investor Presentation" · earnings_call "Earnings Transcript"
#   governance_report "Governance Report" · credit_rating "Agency Ratings Report"
#   prospectus "Prospectus / Offering Circular"
# Three names are shorter than the retrieval contract's ("Earnings Call Transcript",
# "Corporate Governance Report", "Credit Rating Report"): a doctype's NAME is keyword
# signal for EVERY upload, and "call", "corporate" and "credit" are words the bank's own
# call notes, client notes and credit memos use constantly.
# An industry lookup files as "industry_report" ("Industry Report", ADR-0040): off the bank's
# list, never critical, NOT an external_* type (so the fact extractor reads it), and in the
# source_doc_types of p2_business_assessment, p2_key_risks_mitigants and p2_financial_analysis.

Lookup = {id, case_id, party_id, requested_by, created_at, finished_at,
          status: "running"|"complete"|"partial"|"fallback"|"blocked"|"on_hold"|"failed",
          kinds: [KIND],
          entity: {legal_name, lei, country, registration_number, stock_code,
                   source: "analyst"|"gleif"|"register", other_names?: [str]},
          country: {iso2, name, group, feed, feed_confirmed, cleared, effective_cleared} | null,
          route: "register"|"feed"|"company_site"|"none",
          clearance: "signoff"|"demo_default"|null,        # null when the gate stopped it
          outcomes: [{kind, status: "retrieved"|"fallback"|"blocked", document_id,
                      receipt_id,   # retrieved: its filed receipt; otherwise the kind's latest
                                    # download that filed nothing, or null
                      fallback_id, reason_code, reason,
                      switch?}],    # "off"|"unreadable" on an internet_documents_off outcome
                                    # only: which read of the master switch stopped it
          notes: [str],   # what the lookup did and did not ask, in words: GLEIF not asked or
                          # refused, a reused terms reading, a cool-down set or not kept, ...
          stopped_by_switch: "off"|"unreadable"|null}   # whether the master switch stopped the
                          # lookup, and by which read (ADR-0042): derived from its note "the
                          # lookup stopped: <reason>", so set with no outcome too
# status: on_hold = stopped at the country gate (whatever the reason); failed = an
# internal error or a restart, never a URL that failed; blocked = a barrier met, or a kept
# barrier of a site or feed stopped on (documents confirmed before it are still filed);
# else complete | partial | fallback by how many kinds were retrieved, except that a lookup the
# master switch stopped (ADR-0042) is blocked when it retrieved nothing and partial otherwise.
# An outcome is "blocked" exactly when its reason_code is a barrier_* code or
# internet_documents_off; the latter has fallback_id null.

Fallback = {id, lookup_id, case_id, kind, reason_code, reason,
            candidate_urls: [str],      # links the market lookup FOUND; most were never fetched
            site_url: str|null, status: "open"|"resolved"|"dismissed",
            resolved_document_id, resolved_by, resolved_at, note, created_at}

ReviewItem = {id, lookup_id, case_id, entity: {...as Lookup.entity}, country, site_url,
              site_host, reason_code, reason,
              checks: {bots_permitted?, investor_section_open?, own_site?, no_barrier?, proof?},
              status: "open"|"decided", verdict: "allowed"|"manual"|"not_entity"|null,
              allowed_hosts: [str], terms_url, terms_verdict, note, decided_by, decided_at,
              created_at}
# checks holds only the checks reached before the site failed: a check that is absent was
# NOT REACHED, never passed. At most one open item per entity and host.
# decided_by is the reviewer's username, or "automated" on an item the engine closed when a
# fresh reading of its own terms_url permitted robots; that item has verdict null and the note
# "the site's terms now permit automated access (re-read <YYYY-MM-DD>)".
# terms_verdict "forbidden" (or reason_code "terms_forbidden"): decide refuses "allowed".

RegisterEntry = {id, entity_key, lei, legal_name, country, registration_number, stock_code,
                 group, site_url, site_host, allowed_hosts: [str], not_entity_hosts: [str],
                 verdict: "feed"|"allowed"|"manual"|"not_entity",
                 verdict_source: "automated"|"reviewer",
                 site_verdict: "allowed"|"manual"|"not_entity"|null,
                 site_verdict_source: "automated"|"reviewer"|null,
                 feed, terms_url, terms_sha256,
                 terms_verdict: "permitted"|"forbidden"|"unclear"|null,
                 terms_read_at, robots_sha256,
                 pages: {KIND: url},    # the verified page each kind was found from
                 confirmed_at, confirmed_by, created_at, updated_at}
# entity_key: the LEI, else "<ISO2>:<registration no.>", else "<ISO2>:stock:<code>", else
# "<ISO2>:name:<name>" (only ever for an entity a feed found). The register is SEARCHED by
# every identifier the lookup gives, and by country + normalised legal name when it gives
# none, so a second lookup finds the entry whatever the analyst typed. Two entries under one
# name in one country are no match: the name is never guessed between.
# verdict is the entity's route; site_verdict is its own site's verdict, which differs only
# for a feed entity that also has a site for the kinds the feed does not carry.
# "manual" with source "automated" is the tool's own last reading: a visit read the terms as
# forbidding robots. The site is still visited under §8's rules and turns back to "allowed"
# when a re-read permits. A reviewer's verdict (source "reviewer") is never rewritten by the
# tool. terms_* is the last reading of actual text; a visit that read nothing stores nothing,
# and robots_sha256 is stored only with a new reading.

Receipt = {id, lookup_id, case_id,
           document_id,                           # the filed document; null unless outcome "filed"
           outcome: "filed"|"held"|"unconfirmed"|"quarantined"|"refused"|"infected"|null,
           country, kind,
           kinds: [KIND],                         # the kinds confirm accepted it as; [] for none
           route: "feed"|"company_site"|"industry_library", feed,
           source_url, final_url,                 # asked for; answered, after redirects
           sha256,                                # of the bytes FILED (or that would have been)
           original_sha256,                       # of the bytes FETCHED
           size_bytes, filed_as: "original"|"text_rendering",
           terms_url, terms_text, terms_sha256, terms_verdict,
           terms_read_at,                         # when those terms were READ (may predate fetched_at)
           robots_url, robots_text, robots_sha256,
           robots_status: "found"|"absent"|"refused"|"unavailable"|null,
           policy_text,                           # a feed's documented access policy
           checks: {bots_permitted, investor_section_open, own_site, no_barrier,
                    free_release?, in_scope?, newest?, library_open?, topic?, year?, full?,
                    internet_documents?},   # only on a download the master switch kept out
                                            # (outcome "refused"), pass false, with
                                            # state "off"|"unreadable" (ADR-0042)
                   # each {pass: true|false|null, detail}; null is unknown, and unknown fails.
                   # free_release is on every industry receipt of a report decided on the
                   # outcome lattice: true on a filed one (the detail names the page, E1, quotes
                   # the file's own line, E2, or says the library holds the same bytes as an
                   # active entry), null on a held one (the detail begins "Held for an
                   # analyst's review: " and the reason in plain words), false on a refused one
                   # (the wall), and null on one the master switch kept out of the library
                   # before it could be held (the detail begins "Not held for an analyst's
                   # review, and not filed: "). The keys after it appear only on an industry
                   # receipt that ended its report unfiled, each FAILED and naming why
                   # (below). An industry
                   # receipt's no_barrier is null exactly when the sale could not be checked
                   # (held "unchecked_paywall"), and false when a sale or a barrier was found
           clearance: "signoff"|"demo_default",
           publisher_host,                        # an industry report's publisher host; null otherwise
           licence_notes: [str],                  # its licence clauses, quoted (ADR-0040); [] otherwise
           fetched_at}
# ONE PER DOWNLOAD, filed or not (AC6). outcome: filed — on the case, document_id names it;
# held — an industry report held for a reviewer (ADR-0040), filed into no case; unconfirmed —
# confirm refused it (summary, year, entity) or it is no format the platform
# files; quarantined — by the document service at intake; refused — the filing call failed
# (the document service refused it, or could not be reached), or the master switch for
# documents from the internet kept the download out of the case or the library (ADR-0042; the
# check internet_documents is then {pass: false, detail: why, state: "off"|"unreadable"});
# infected — the engine's own AV scan stopped it before anything parsed it. null only on a
# row written before the column existed, every one of which was filed. When confirm accepted
# it for no kind, kinds is [] and kind is the first kind it was fetched as.
# robots_* is the robots.txt read that day, for the host the file was SERVED from; the
# own_site and investor_section_open details name final_url, and say when it was reached by
# a redirect. terms_* is the reading the download rested on: a register visit inside
# CAM_RETRIEVAL_TERMS_REREAD_DAYS reuses an earlier one, which terms_read_at dates.
# HTML or XML (a 10-K, a DART filing) is filed as a .txt rendering: filed_as
# "text_rendering", sha256 of the text, original_sha256 + source_url of the original.
# A feed receipt shows the four checks passed with the reason, the feed's policy in
# policy_text and null robots fields: an API built for software is governed by its policy.
# The same bytes already on the case are not filed again; the new download still gets
# its own receipt ("filed"), naming the existing document.
# route "industry_library": a download made by an industry lookup (kind "industry_report").
# The four check keys are kept, their details worded for a publisher's site; robots_* and
# terms_* are the publisher's. The receipt is the fetching case's, and is also served to
# every case the library filed the report into, with case_id, lookup_id and document_id null.
# Its outcome is "held" for a download the outcome lattice holds (row "held_for_review"):
# document_id null, free_release pass null, and no_barrier as the checks found it — passed
# when every check was made and met nothing; pass null when the landing check could not be
# made (held_reason "unchecked_paywall"; the detail begins "whether the report is sold could
# not be checked" and says why); pass false when a publisher barrier stopped the landing check.
# Its outcome is "unconfirmed" for EVERY other download that ends its report unfiled after the
# download (outside the AV scan and the document service's own outcomes), and the receipt
# carries one FAILED check that says why (ADR-0040 J-N7):
#   no_barrier   — pass false: a paywall covers it (skip "paywalled": a licensed-copy marker
#                  on its own first pages, or a wall met for it anywhere in the lookup, its
#                  landing check included; the detail names the wall, and free_release fails
#                  with it), or the same bytes are held as a withdrawn entry, in any industry
#                  (skip "withdrawn", free_release failing too). An unconfirmed
#                  receipt written before the held queue may carry pass null here, for a
#                  landing check not made (skip "unchecked_paywall"), or pass false, for one a
#                  publisher barrier stopped (that barrier_* skip)
#   in_scope     — the report is about another market (skip "out_of_scope")
#   newest       — the library holds a later edition from the publisher, or the same bytes as a
#                  superseded entry (skip "superseded")
#   library_open — the same bytes are held as a retired entry (skip "retired"), a reviewer
#                  rejected them when they were held, for any industry (skip
#                  "rejected_by_reviewer"), or they were filed into this case once and removed
#                  since (skip "already_in_library")
#   topic, year, full — confirm's own checks, as {pass, detail} (skips "off_topic", "too_old",
#                  "period_unknown", "not_full_report"); `full` alone for "not_a_report"; and
#                  `year` for the same bytes held as a stale entry (skip "stale")
# A FILED or HELD report that no page in front of it named carries its landing check in
# checks.no_barrier.detail: every `site:` query made, joined by "; ", and "no paywall on <n>
# page(s) of <domain> the search found for this title" (", and <m> more sell(s) without being
# shown to sell this report" when some do) or "the search found no page of <domain> for this
# title".
# There is no outcome of its own for a paid copy.

BarrierRecord = {id, host, site_host,     # where it was met; the site the visit was to ("" for
                                          # a feed, GLEIF or the vendor), as the fetcher contacts them
                 kind: "login"|"human_check"|"blocked"|"rate_limited",
                 reason_code,                 # the barrier_* code
                 url,                         # cut to 2,048 characters (host and path start kept, "…")
                 status: int|null, detail,
                 lookup_id, case_id, entity_key,
                 review_item_id,              # the item it waits on; null for a feed, GLEIF, the vendor
                 met_at,
                 cool_until,                  # null when it waits on an item
                 cool_basis}                  # what set cool_until, in words (<= 80 chars), e.g.
                                              # "its Retry-After of 120", "an hour, for a rate
                                              # limit that named no Retry-After", "a day, for a
                                              # blocked barrier"
# STORED, NOT SERVED: no route returns, lists or deletes one (see Barriers and cool-downs).

IndustryLookup = {id, case_id, industry_code, industry_name,   # the name from the industry master
                  country,                    # what was asked for: "global", or the ISO2 of the
                                              # country's reports; "" when none was found
                  gate_country,               # the ISO2 the lookup was gated on (R4): the
                                              # country itself, or for "global" the case's first
                                              # country of exposure; "" when none was found
                  requested_by, created_at, finished_at,
                  status: "running"|"complete"|"partial"|"none_found"|"blocked"|"failed",
                  clearance: "signoff"|"demo_default"|null,  # null when the gate stopped it
                  from_library: int,          # entries filed from the library with no request
                  fetched: int,               # every download this lookup made: filed,
                                              # held, refused or off topic alike
                  filed: [{library_entry_id, document_id, title, publisher_host,
                           period,            # e.g. "2026"
                           licence_notes: [str], receipt_id}],
                  skipped: [{url, reason_code, reason, receipt_id,  # receipt_id null when nothing
                                                                   # was downloaded
                             library_entry_id?, held_reason?,       # on a "held_for_review" row
                                              # only: the held entry, and one of the seven held
                                              # reasons; its reason begins "Held for an
                                              # analyst's review: "
                             switch?}],       # "off"|"unreadable" on an internet_documents_off
                                              # row only: which read of the master switch
                                              # stopped it
                  held: [library_entry_id],   # each entry of this lookup's industry it held,
                                              # once, in order; another industry's entry a row
                                              # points at is not here; [] when none, and on a
                                              # row from before the column
                  notes: [str],   # what the lookup did and did not do, in words: stale entries,
                                  # entries valid again under the validity rule (superseded,
                                  # held or withdrawn among them), a validity master that
                                  # could not be read and the library reports the setting's
                                  # age limit then kept out of the case,
                                  # a reused terms reading, a paywall met, an entry withdrawn
                                  # (naming this case when it holds a copy, counting the others),
                                  # a report removed from this case and not filed again, a
                                  # landing check made or not made, the later searches run only
                                  # for a selling page ("<n> page(s) read for a paywall only and
                                  # <m> file(s) not asked for"), an entry moved to held, and
                                  # "<n> report(s) were held for an analyst's review: ...", ...
                  stopped_by_switch: "off"|"unreadable"|null}   # as on Lookup (ADR-0042): set
                                  # even when the switch stopped it before any report had a row
# filed lists only what THIS lookup filed into the case; copies already on it are counted in a
# note. A held report is in held and in skipped (row "held_for_review"), never in filed, and
# counts toward neither the reports wanted nor the status. A report the search found again
# under another address, whose bytes the library already holds as an active entry, is filed
# and counted in neither counter.
# A global lookup: country "global", gate_country the case's first country of exposure; only
# global entries are filed, and its searches name no country.
# status: blocked = the gate stopped it, or it could ask nobody (no contact, the vendor refused
# or is cooling down, search off, or the master switch for documents from the internet stopped
# it, ADR-0042) and the case holds none; failed = an internal error or a
# restart; else complete when the case holds at least max_reports (else the minimum), partial
# when it holds some, none_found when it holds none.

LibraryEntry = {id, industry_code,
                country,                      # "" = global, else the first of countries
                countries: [str],             # the ISO2 of each market it covers: every one
                                              # its title names, else the one to three its
                                              # opening names twice; [] = global
                title, publisher_host, source_url, sha256, size_bytes,
                period,                       # the year it was PUBLISHED, e.g. "2026"; "" when unknown
                pages, licence_notes: [str],
                receipt_id,                   # the download that brought it into the library
                status: "active"|"stale"|"retired"|"superseded"|"withdrawn"|"held",
                superseded_by,                # the later edition's or reissue's id, else null
                fetched_at,
                cases_filed: int,             # distinct cases holding a copy of it, WHATEVER
                                              # its status (held and withdrawn included)
                note,                         # why it is stale, valid again, superseded,
                                              # withdrawn, held, approved or retired, each
                                              # after the last
                held: {reason,                # one of the seven held reasons
                       detail,                # the receipt's free_release detail, in words;
                                              # the sweep's or revival's own sentence for
                                              # one they held (Staleness, The startup sweep)
                       case_id, lookup_id}    # the case and lookup that held it; null for
                                              # one the startup sweep or revival held
                      |null,                  # null unless status is "held"
                approved_by,                  # the reviewer who approved it; null until then
                approved_at,                  # when (ISO 8601); null until then
                has_file: bool,               # the library keeps its bytes to serve
                                              # (GET /library/{id}/file); false for a withdrawn
                                              # entry, one retired after it was withdrawn
                                              # (by retired_from, or a legacy note), and any
                                              # entry whose SHA-256 a PaywallRecord records
                bytes_deleted: bool,          # a reviewer's rejection with has_file false:
                                              # its held copy is gone (or walled)
                bytes_refused: bool}          # a PaywallRecord records its SHA-256, whatever
                                              # the record's window: refused for good, never
                                              # served, filed or approved
# Only an active entry is filed into a new case, and into one case once, ever. held: a lookup
# held it for a reviewer (ADR-0040's outcome lattice); it is filed into no case, supersedes
# nothing, and is approved (POST /library/{id}/approve) or rejected (retire, which deletes its
# bytes; a rejection holds for every industry). Held reasons: selling_page_links_it, selling_page_names_it, doubt_on_page,
# licence_conflict, sample_of_paid, unchecked_paywall, no_free_release. An approved entry is
# active with held null; its held_* columns are kept, stored and not served. An entry covers a
# country when countries is [] or names it. A row from before `countries` existed is served with
# countries [country] (or [] when global). withdrawn: a later lookup met a paywall for it; its
# note gives the date, the lookup, where the wall was met and the quoted words (or the startup
# sweep, or revival, read its own bytes as a licensed copy), from active, held, stale or
# superseded: a wall is not about age. stale: past the published industry_report
# validity rule, or the age setting where none is published, or approved after the rule
# expired it; revival makes it active, held or withdrawn again (Staleness, above). Stored and not
# served: final_url, the landing page_url, title_stem, stems (every title stem the report is
# known by: its title line's, its other cover lines', its PDF /Title's, its addresses'; null
# on a row from before the column, then its title stem and its addresses' stems), filename,
# content_type, published_on
# ("YYYY-MM-DD" from the file's own date, "YYYY-MM" from its cover, "" when it gives only the
# year: what orders a same-year reissue), lookup_id (the lookup that fetched it), retired_by,
# retired_at, updated_at, held_reason, held_detail, held_case_id, held_lookup_id (served inside
# held while it is held), retired_from (the status it was retired from: "held" is a reviewer's
# rejection; null on a row retired before the column, read as a rejection when it has a
# held_reason and no approved_by; read as withdrawn, for the file route and has_file, when its
# note records "withdrawn on <yyyy-mm-dd>").
# LibraryLink (entry, case_id, document_id, filed_at) is stored and not served; it is what lets
# a later case's analyst open the receipt and GET /receipts?document_id= find it, and what keeps
# an entry from being filed into a case a second time after the analyst removed it.

PaywallRecord = {id, site_key,                # the publisher's registrable domain
                 url,                         # where the wall was met: a page, or the file
                 quote,                       # the words that made it a wall (<= 200), or
                                              # "HTTP 402 Payment Required", or the marker
                 urls: [str],                 # the addresses walled themselves: the page, a
                                              # file request it answered, a URL that answered 402
                 stems: [str],                # the title stems the page's own <title> and <h1>
                                              # name (a 402: the stem its address spells)
                 sold: [str],                 # the ONE report file the page links, when it
                                              # links only one, a host's root included; else []
                 years: [int],                # the years its title or heading names
                 period: int|null,            # the ONE plain year they name, when they name
                                              # exactly one and no range, horizon, forecast,
                                              # date, programme name or release phrase;
                                              # null = every period
                 files: [str],                # EVERY report file the page links: rule (c),
                                              # which holds and never refuses
                 sha256,                      # a licensed copy's own bytes; "" for a page's wall
                 refused_sha256: [str],       # EVERY set of bytes a lookup refused under this
                                              # wall, whatever its kind (the startup sweep's
                                              # copy wall: the copy's own)
                 lookup_id,                   # "" for the startup sweep's copy wall
                 met_at,
                 until}                       # met_at + CAM_RETRIEVAL_TERMS_REREAD_DAYS
# STORED, NOT SERVED (table industry_paywalls). Read by industry lookups only, and never as a
# barrier record: a paywall keeps nobody off a site. Addresses compare leniently (lower-case
# scheme and host, http = https, no leading www., no default port, fragment, QUERY or trailing
# slash, the path percent-decoded, dot segments resolved and case-folded). It covers a report
# on site_key whose address is in urls, whatever its period. FIRST, on any domain, it covers the
# bytes in refused_sha256, and a licensed copy's record (sha256 set) its own bytes, wherever
# they are; a licensed copy's record covers nothing else but the report with
# those bytes. A page's record otherwise covers a report whose address is in sold, whatever
# its period; and a report ANY of whose title stems names one report with one of stems —
# equal; the shorter, of two words or more, a phrase inside the longer; or every word of the
# shorter, of three words or more, in the longer in any order, with at most one word added —
# unless period is set and the report is of exactly one other year (a downloaded report's year
# is its cover's printed year alone). A page's record that is not the host's root, with two or
# more files, HOLDS (never refuses) a report or an active entry whose address is among files.
# A row written before sold, years, sha256, period, files or refused_sha256 existed has them
# null, read as [], [], "", every period, [] and [].
# Past `until` it is ignored, not deleted.

Country = {iso2, name, group, feed, feed_confirmed, cleared, effective_cleared,
           clearance: "signoff"|"demo_default"|"none", signoff_ref, cleared_by, cleared_at,
           classification: {q1..q6: str},
           history: [{at, by, signoff_ref, changes: {field: [from, to]}}],
           updated_by, updated_at}
# group: official_feed | eu_pending_esap | exchange_bans_bots | no_free_feed |
#        on_hold_sanctions | unclassified
# feed:  sec_edgar (US) | companies_house (GB) | edinet (JP) | dart (KR) | cvm (BR) | null.
#        cvm is a candidate (spec §10) and sends nothing until confirmed.

CountryStats = {iso2, name, group, lookups, automated, partial, fallback, blocked,
                fallback_items,   # one per kind handed to a person: the pile itself
                fallback_share,   # this country's share of ALL fallback items, every country
                fallback_rate}    # share of this country's own lookups not finished automatically
# automated counts "complete"; blocked counts "blocked" and "on_hold" (a country-gate stop,
# which adds 0 to fallback_items), a lookup that sent nothing for want of
# CAM_RETRIEVAL_CONTACT and a lookup the master switch stopped (ADR-0042; each also 0 to
# fallback_items, whatever its own status says); fallback counts "fallback" and "failed".
```

`reason_code` — why a kind was not retrieved, in the analyst's words in `reason`:

| code | meaning |
|---|---|
| `country_not_cleared` · `on_hold` · `country_unclassified` · `country_unknown` | the country gate: no recorded sign-off · sanctions group · not yet classified by §7's six questions · outside the fifty, or never established |
| `feed_unavailable` · `feed_not_found` · `feed_missing_document` | the feed could not be used (no key, unconfirmed, an error) · it does not hold the entity · it holds the entity but no filing of this kind |
| `lookup_unavailable` | the market lookup is switched off, has no key, or the vendor refused — this lookup, or an earlier one whose cool-down has not ended |
| `no_candidate` | nothing found, nothing of this kind linked from a verified page, or no candidate site usable (one skipped because another entity's reading of its terms forbids robots) |
| `proof_failed` | the site does not show the exact legal name and an identifier (§3's proof test) |
| `terms_forbidden` · `terms_unclear` | check 1 failed · could not be confirmed, which is a fail (§4). Either may rest on a stored reading that still stands, with only robots.txt asked |
| `robots_disallowed` · `robots_unavailable` | check 2: robots.txt shuts the path · could not be read, which is a fail |
| `not_own_site` | check 3: an exchange's, regulator's or aggregator's copy, a shared-hosting platform's bare name, a multi-tenant file host, another tenant's host, or a host the gate cannot place as the entity's |
| `barrier_login` · `barrier_human_check` · `barrier_blocked` · `barrier_rate_limited` | check 4: the source put up a barrier and the entity stopped there — on this lookup, or on an earlier one whose site still awaits a reviewer or whose feed is still cooling down (the reason says which, and when) |
| `document_unconfirmed` | the year, the full document or the entity did not check out — or the link led, after redirects, back to a page this lookup had read ("not the document") |
| `reviewer_manual` | a reviewer decided this site is fetched by hand |
| `fetch_failed` | a fetch error, a format the platform cannot file, a filing refused, an internal error — or no `CAM_RETRIEVAL_CONTACT`, when nothing at all was sent (the reason then says so, in the words quoted above) |
| `infected` | the file failed the AV scan, which runs before anything parses it |
| `internet_documents_off` | the master switch for documents from the internet was off, or could not be read, when the lookup came to send or file (ADR-0042): the lookup stopped and sent nothing more. An outcome only, `status: "blocked"`, never a fallback; every kind not retrieved takes it once the lookup has read the switch off. The outcome adds `switch`: `"off"`, or `"unreadable"` when the read failed |

`skipped[].reason_code` — why an industry lookup did not file a candidate:

| code | meaning |
|---|---|
| `not_own_site` | check 3: a re-upload, file-sharing, aggregator, exchange, regulator or government host, or a file linked from one publisher's page but sitting on another's domain. Refused before anything is sent to that host |
| `robots_disallowed` · `robots_unavailable` | check 2: robots.txt shuts the page or the file · could not be read, which is a fail |
| `terms_forbidden` · `terms_unclear` | check 1: the publisher's terms forbid robots · could not be confirmed, which is a fail (including a page that links no terms on a host whose root cannot be read) |
| `barrier_login` · `barrier_human_check` · `barrier_blocked` · `barrier_rate_limited` | check 4: the publisher put up a real barrier (a login, human check, block or rate limit), on this lookup (a page its landing check read included) or one whose cool-down has not ended. Never a paywall |
| `paywalled` | check 4: a paid report, never fetched or filed, or one the evidence ties to a sale closely enough (the boundary fails closed) — reached through a landing page whose wording sells (never followed to any file it links); selling wording on a page of the publisher's that SELLS it (it is that one report's page, a host's root included, whatever the years; or its own title or heading names it by any of the report's stems, outside the one other plain year it names), a currency amount put on sale among it (item 5's second rule); a page the landing check found for its title that answers 402, or sells, links one report file at most and names no different report; a page answering for its file; HTTP 402; a wall that refused the same bytes at another address, on any domain; or, on its own first pages, a licensed-copy marker with no line saying this copy is open or free, a marker naming a buyer or a user, a buyer's stamp, or a subscriber's line; met on this lookup (whatever the search order, its landing check included) or kept from an earlier one. Never generic shop wording on a catalogue, or on a root linking two report files or more, alone (a selling page that is not the root and links it among two files or more holds it instead: `held_for_review`). Writes no barrier record and keeps nobody off the site |
| `held_for_review` | the outcome lattice HELD it for a reviewer (ADR-0040): filed into no case, kept as a `held` library entry. The row adds `library_entry_id` (the held entry, also in the lookup's `held`) and `held_reason`: `selling_page_links_it` (a selling page, not the root, links its exact address among two report files or more) · `selling_page_names_it` (a selling page the lookup read — the walk's landing page, a host's root, a page the landing check found — prints its title) · `doubt_on_page` (a page in front of it, the root in front of a direct link included, or a page the landing check read, carries a doubt signal, a currency amount nothing explains among them) · `licence_conflict` (a marker naming no buyer on its own pages beside a line calling this copy open or free, or with a free phrase in its own clause) · `sample_of_paid` (the file says it is a sample of a report sold in full) · `unchecked_paywall` (its landing check could not be made: the vendor refused or did not answer, a page found could not be read, a publisher barrier stopped it, no title phrase, or the landing checks were spent) · `no_free_release` (no page of the publisher's that sells nothing, a directory page of its address included, links this exact file at its own host and path, and the file states no named open licence). Bytes another industry holds for one of the first five reasons are held here with that reason, `reason` ending "(held for <industry> on a doubt)", and the row may point at the other industry's entry when this industry's approved entry stands. `reason` is the plain words, beginning "Held for an analyst's review: ". `receipt_id` is null when the library already holds that address as held and nothing was downloaded |
| `unchecked_paywall` | written only by lookups before the held queue: check 4 could not be made, and the report was skipped. A lookup now holds such a report (`held_for_review`, `held_reason: "unchecked_paywall"`) |
| `fetch_failed` | the page or the report could not be fetched |
| `no_report_link` | the landing page links no visible report file on the publisher's own domain, the link led back to a page this lookup had read, or the landing page is a server's directory listing (no file it lists is followed) |
| `not_a_report` | not a PDF or DOCX: a page where the report should be, a format the platform does not file, or a host whose root answers with a file |
| `infected` | the file failed the AV scan, which runs before anything parses it |
| `off_topic` · `too_old` · `period_unknown` · `not_full_report` | confirm (R2): neither the industry's own name (two words or more) is in its title or first pages, nor one word of it (a distinctive word, or a one-word name) on its title line or the subtitle under it · the year it was published is past the window · it states no publication year · a summary, flyer, press release, teaser, or below 8 pages (16,000 characters when the page count is not known) |
| `out_of_scope` | the report covers other markets than the lookup's country and is not global (the countries and regions' members its title line names, else those its opening names twice), or the lookup asked for global reports and it covers a market. Not put in the library |
| `already_in_library` · `stale` · `superseded` · `retired` · `withdrawn` | the library already speaks for it: the same address or bytes as an entry with that status, or a later edition from the same publisher is held; `already_in_library` also for the same bytes filed into this case once and removed since. `withdrawn` and `retired` hold across industries (the bytes, or the address, withdrawn or retired for another industry); `stale` and `superseded` within this lookup's industry |
| `rejected_by_reviewer` | a reviewer rejected the same bytes or address when it was held for review (retired from `held`), for this industry or any other: neither filed nor held, and not fetched again when matched by its address. Also for this industry's own active entry of those bytes when no reviewer approved it, which is filed into no new case. When the bytes were downloaded, the receipt is `unconfirmed`, failing `library_open` |
| `quarantined` · `filing_refused` | the document service quarantined the filing · refused it, or could not be reached |
| `internet_documents_off` | the master switch for documents from the internet was off, or could not be read, when the lookup came to request, store, open or file the report (ADR-0042), or the document service refused the filing for its own reading of it: not kept in the library, not filed, and a library copy not opened. The row adds `switch`: `"off"`, or `"unreadable"` when the read failed. Its receipt, when the report was downloaded, is `refused` with the check `internet_documents` failed and its `state`; a report stopped at its own request has the row and no receipt |

### Settings (`CAM_RETRIEVAL_*`)

| Variable | Default | Meaning |
|---|---|---|
| `CAM_RETRIEVAL_USER_AGENT_PRODUCT` | `CAM-Retrieval/1.0` | the product token every request names itself by, and the token robots.txt is matched against. A browser string is refused |
| `CAM_RETRIEVAL_CONTACT` | "" | operator mailbox or URL carried in every request's User-Agent. **Required to fetch anything**, with the master switch `internet_documents_enabled` on (a stored setting, not an environment variable, §2): empty, the service sends no request at all — GLEIF, the feeds and every site included — and every kind a lookup would have fetched falls back `fetch_failed`. No default is shipped, on purpose; the service logs a warning at startup and `run_stack` prints one |
| `CAM_RETRIEVAL_TIMEOUT_SECONDS` | 20 | per request; slower is unavailable, never a retry |
| `CAM_RETRIEVAL_MAX_DOCUMENT_MB` | 60 | ceiling on one file. Read by the document service too, so set it for both |
| `CAM_RETRIEVAL_MIN_HOST_INTERVAL_SECONDS` | 1.0 | spacing between two requests to one host |
| `CAM_RETRIEVAL_TERMS_REREAD_DAYS` | 365 | §8: terms re-read yearly, or when robots.txt changes |
| `CAM_RETRIEVAL_TERMS_MODEL_FLOOR` | 0.8 | the confidence at which the model may lift a SOFT unclear; never applied below 0.5 |
| `CAM_RETRIEVAL_USE_TERMS_MODEL` | true | off, every soft unclear stays unclear |
| `CAM_RETRIEVAL_LOOKUP_PROVIDER` | `serpapi` | "" switches market lookup off. Reuses `CAM_CONNECTOR_SERPAPI_URL` / `_ENGINE` / `_KEY_ENV` / `_COUNTRY` / `_LANGUAGE` |
| `CAM_RETRIEVAL_COMPANIES_HOUSE_KEY_ENV` | `COMPANIES_HOUSE_API_KEY` | the NAME of the env var holding the key (NFR-06) |
| `CAM_RETRIEVAL_EDINET_KEY_ENV` | `EDINET_API_KEY` | ditto |
| `CAM_RETRIEVAL_DART_KEY_ENV` | `DART_API_KEY` | ditto |
| `CAM_RETRIEVAL_EDINET_SCAN_DAYS` | 400 | days of EDINET's daily lists walked back; also one Japanese lookup's request budget |
| `CAM_RETRIEVAL_RECEIPT_RETENTION_DAYS` | 0 | 0 = keep every receipt |
| `CAM_RETRIEVAL_RUN_INLINE` | false | tests: run the lookup inside the request |
| `CAM_RETRIEVAL_DEMO_CLEAR_ALL` | unset | the demo overlay; unset follows `CAM_DEV_MODE` |
| `CAM_RETRIEVAL_INDUSTRY_MIN_REPORTS` | 3 | an industry lookup searches only while the library holds fewer ACTIVE reports than this for the industry and country (global ones count). Lower, a case is drafted from one publisher's view; higher, every new case of a thinly covered industry sends a fresh round of requests to third-party publishers |
| `CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS` | 2 | the FALLBACK (ADR-0041): only where no `industry_report` document validity rule is published, the rule is measured from receipt (the year floor alone), or the master cannot be read on that lookup (the year floor, and what that lookup files from the library, with nothing marked stale), a report whose period is older than this is `stale` and filed into no new case, and a download older than this is not confirmed |
| `CAM_RETRIEVAL_INDUSTRY_QUERIES` | 3 | searches per industry lookup, each a paid vendor call, each run only when the candidates before it are spent, or while a report found has not met its own page (every query then runs). The landing checks' `site:` searches are on top of these |
| `CAM_RETRIEVAL_INDUSTRY_MAX_CANDIDATES` | 8 | candidates TRIED per lookup across all its searches (pages read for a wall only among them), and separately the landing checks per lookup, counted per report, each up to 3 `site:` searches and up to 5 page reads per search: the bounds on what one lookup asks of sites that are not ours and of the vendor |

---

## Common library (`cam.common`) — what services import

- `config.py` — `Settings` (env-driven): `gateway_url`, `service_name`, `jwt_secret`, `db_url`
  (default `sqlite:///.data/<service>.db`), `data_dir`, provider settings.
- `db.py` — `make_engine(url)`, `SessionLocal`, `Base`, `init_db(app_models)`.
  Models must stay SQLite+Postgres compatible (String/Text/Integer/Float/Boolean/DateTime/JSON).
- `security.py` — `create_user_token(user)`, `create_service_token(svc)`, `decode_token`,
  FastAPI deps: `current_principal`, `require(*capabilities)`, `require_service`.
  `rbac.py` — the capability matrix above as data.
- `audit.py` — `emit(action, entity_type, entity_id, *, principal, correlation_id, case_id=None,
  run_id=None, cam_id=None, detail=None, entity_label=None)` → POSTs to
  `{gateway}/api/audit/events` with a service token; failures logged, never crash business flow
  (fail-open, WARN). `with_label(detail, entity_label)` is the whole of the labelling decision
  and none of the plumbing, kept pure so all three of its rules are testable: the label goes
  INSIDE `detail` (so the hash covers it), is capped at `MAX_LABEL` (a search handle, not a
  payload), and never displaces a key the caller set itself.
- `correlation.py` — ASGI middleware: read/generate `X-Correlation-ID`, stash in contextvar;
  `get_correlation_id()`.
- `http.py` — `gateway_client()` httpx.Client with service token + correlation header baked in.
- `placeholders.py` — `find_placeholders(text)`, `validate_placeholders(text, doctype_codes)`,
  `resolve_placeholders(text, mapping)`.
- `errors.py` — `ApiError(status, code, message, details)` + FastAPI handler producing the envelope.
- `markdownish.py` — tiny markdown helpers shared by exports (split paragraphs/bullets/tables).
- `validity.py` — document validity (ADR-0041), PURE (no network, no database, no clock; `today`
  is always passed in), so the retrieval service may import it without breaching its
  single-caller boundary: `Rule.from_payload(row)` (None for a malformed row),
  `rules_by_doctype(rows)`, `read_period_end(label)`, `add_months`, `valid_until`,
  `assess(rule, *, period_label, received, today, warning_days)` → `DocumentValidity|None`,
  `unassessed()`, `readiness_warnings(documents, *, assessed)`, and the industry library's
  `library_valid_until` / `library_is_stale` / `min_period_year` / `stale_note` /
  `revived_note`. For a rule of N whole years from period end, `library_is_stale` is exactly
  `period_year < today.year - N`, the arithmetic `CAM_RETRIEVAL_INDUSTRY_MAX_AGE_YEARS` applies.

Every service `main.py`: FastAPI app + correlation middleware + error handler +
`GET /healthz` → `{status:"ok", service}`.
