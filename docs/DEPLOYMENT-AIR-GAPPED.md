# On-prem / air-gapped deployment (G2)

Helix runs inside a bank's network with **no outbound call by default**. This guide covers what that means service
by service, how to serve a local open-weight model behind the one LLM boundary, how to size the GPU for it, how to
build and ship everything without internet access, the software and AI bills of materials, and the self-check that
proves a deployment is closed before it starts.

Nothing here changes a figure of record: with no model at all every AI capability runs its deterministic path, and
every model output stays advisory behind a named human gate.

## 1. No outbound calls by default

Every path that could leave the bank, its shipped default, and what an air-gapped deployment sets.

| Path | Shipped default | Air-gapped setting | Checked by |
|---|---|---|---|
| Model calls (`GovernedLlmClient`, the one LLM boundary) | `HELIX_LLM_PROVIDER=none` | `none`, or `openai` pointed at an internal OpenAI-compatible server (§2) | `LLM_BASE_URL` |
| LLM egress allow-list | `localhost,127.0.0.1,::1` | loopback + the internal model host only | `EGRESS_LLM` |
| Retrieval embeddings (U5) | `HELIX_RETRIEVAL_EMBEDDING_PROVIDER=none` | `none`, or `bundled` (in process, pinned resource; nothing leaves) | in process, no check needed |
| OCR (`helix.ocr.provider`) | `none` | `none`, `tesseract` (local binary), or `http` to an internal OCR host on `HELIX_OCR_EGRESS_ALLOWED_HOSTS` | `EGRESS_OCR`, `OCR` |
| Malware scan (`helix.dms.scan.provider`) | `builtin` (EICAR / executable check, in process) | `builtin`, `command` (local scanner), or `http` to an internal scanner on `HELIX_SCAN_EGRESS_ALLOWED_HOSTS` | `EGRESS_SCAN`, `SCAN` |
| UDIN verification (`helix.dms.udin.provider`, U2c) | `none` (every UDIN NOT VERIFIED, no call) | `none`, or `http` to an internal verification relay on `HELIX_SCAN_EGRESS_ALLOWED_HOSTS` (it sends only `{udin, membershipNumber}`); `stub` is a test stand-in | `EGRESS_SCAN`, `UDIN` |
| Commodity brokers (Theme T2) | no `COMMODITY_BROKER` record seeded (none approved); `HELIX_BROKER_EGRESS_ALLOWED_HOSTS` loopback | keep unseeded, or approve only an internal relay on the BROKER channel | `EGRESS_BROKER`, `LIVE_COMMODITY_BROKER` |
| E-sign providers (U4 lane b) | no `ESIGN_PROVIDER` record seeded (none approved); `ESIGN_POLICY` seeded disabled; `HELIX_ESIGN_EGRESS_ALLOWED_HOSTS` loopback | keep unseeded, or approve only an internal relay on the ESIGN channel | `EGRESS_ESIGN`, `LIVE_ESIGN_PROVIDER` |
| External data connectors (D3) | providers shipped NOT approved; `HELIX_DATA_EGRESS_ALLOWED_HOSTS` loopback | keep unapproved, or approve only an internal relay | `EGRESS_DATA`, `LIVE_EXTERNAL_DATA_PROVIDER` |
| Core-banking write-back (Theme Q) | no `CBS_ENDPOINT` record shipped (delivery OFF); `HELIX_CBS_EGRESS_ALLOWED_HOSTS` loopback; the CBS channel is separate from DATA | approve the CBS's internal relay as an enabled `CBS_ENDPOINT` AND put its exact host on the CBS channel (two keys, each maker-checker) | `EGRESS_CBS`, `LIVE_CBS_ENDPOINT` |
| Charge filings (U4 a) | no `FILING_ENDPOINT` record shipped (filing OFF); `HELIX_FILING_EGRESS_ALLOWED_HOSTS` loopback; the FILING channel is separate from CBS, DATA and BROKER | approve the registry's (or the bank's filing relay's) internal host as an enabled `FILING_ENDPOINT` AND put its exact host on the FILING channel (two keys, each maker-checker) | `EGRESS_FILING`, `LIVE_FILING_ENDPOINT` |
| Source-system connectors (CRM, bureau, registry, market data, rating agency, inbound mail) | every base-url empty | empty, or internal hosts | `CONNECTORS` |
| Document store | filesystem | filesystem, or an internal S3-compatible endpoint | `CONNECTORS` |
| Document store credentials (`helix.dms.s3.credentials`) | `static` (unused while the store is filesystem) | `static` keys held in the secret store, or `task-role` read only from the ECS endpoint `169.254.170.2` (or a loopback `AWS_CONTAINER_CREDENTIALS_FULL_URI`); the instance metadata address is never read | `DMS_S3_CREDENTIALS` |
| Identity provider | `helix.security.mode=none` (demo) | the bank's internal OIDC issuer / LDAP | `CONNECTORS` |
| Notifications | `outbox` (stored, not sent) | `outbox`, or `smtp` / `sms` to an internal relay — never `graph` | `NOTIFY` |
| Co-editing | no-op | no-op (`graph` is a cloud service) | `COEDIT` |
| AI CAM module | `CAM_LLM_PROVIDER=mock`, embeddings `mock`, connector URLs empty; `CAM_LLM_EGRESS_ALLOWED_HOSTS` loopback (the hosts the module's settings API may point a model / embedding / Azure endpoint at, and, since U4 lane f, the hosts the module's model and embedding clients may be BUILT for: an unlisted host is refused where the client is constructed, `model_egress_refused`, before any socket opens and with no fallback to the mock, whether it came from the environment or a stored setting) | `mock`, or `openai` with `CAM_GENAI_BASE_URL` on the internal model host, that host on `CAM_LLM_EGRESS_ALLOWED_HOSTS` (an `anthropic` provider calls `ANTHROPIC_BASE_URL`'s host, else the public default, and the settings API refuses it unless that host is listed); no SerpAPI, no `CAM_RETRIEVAL_HTTPS_PROXY` | `MODULE_AICAM` |
| FinExtract module | `[llm] provider = "stub"`, `[ocr] engine = "stub"`, document engine URLs empty | `stub`, or `openai_compatible` with an internal `base_url`; OCR `stub` / `docling`; no Azure, no hosted engine | `MODULE_FINEXTRACT` |
| Auto-scoring module | `AUTOSCORING_LLM=fixture`, `AUTOSCORING_SEARCH=none` | the same. Its `anthropic` mode calls a vendor directly and fails the check; its `openai-compatible` adapter (U5c, OFF as shipped) passes only toward an internal host on `AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS` (loopback by default, exact host, no proxy, no redirect), through `modules/autoscoring/cps-run.sh` only; the container image (`docker/Dockerfile.autoscoring`) still accepts fixture / anthropic / none, an owner follow-up (U5c Q1) | `MODULE_AUTOSCORING` |
| Telemetry export | none built in; actuator exposes `health,info` | the same; no `OTEL_*`, Zipkin, Sentry or Langfuse variable | `TELEMETRY_*` |
| Fonts | every face bundled under `frontend/src/assets/fonts` (DM Sans, Manrope, IBM Plex Sans Arabic for Theme O, IBM Plex Sans Devanagari for U3), each listed in `fonts-manifest.json` with family, weight, subset, licence, source and sha256, and each a CycloneDX `file` component in `sbom/helix-frontend.cdx.json` (week 4); a bilingual document's print page embeds its second language's face as a `data:` URI (CSP `font-src data:` only); no font CDN | the same; a replacement face is added to the manifest with its licence file, then `build_sbom.py --skip-maven` | `FONTS` |

The module HA front (`docker/module_front.py`, `docker-compose.module-ha.yml`, U5 lane a) connects only to its two
configured copies on the module's own network: an internal relay, not an egress path; nothing to allow-list.

Runtime approvals are governed too: a host can be added to an egress channel only through a maker-checker
`LLM_EGRESS_ALLOWLIST` record (one exact host, a channel, a purpose). In an air-gapped deployment approve only
internal hosts; the live self-check (`--stack`) lists every approved host.

## 2. A local open-weight model behind the one LLM boundary

Every model call in Helix goes through `GovernedLlmClient` (helix-common): the prompt fence and standing rules, the
egress allow-list, the answer screen, abstentions and the usage ledger apply whatever serves the model. A local model
is an **OpenAI-compatible** inference server on an internal host — any server that answers
`POST /v1/chat/completions` (several open-source servers do). Helix does not ship or name a model.

```bash
# the model server runs on llm.bank.internal:8000, inside the network
HELIX_LLM_PROVIDER=openai
HELIX_LLM_BASE_URL=http://llm.bank.internal:8000/v1
HELIX_LLM_EGRESS_ALLOWED_HOSTS=localhost,127.0.0.1,::1,llm.bank.internal
HELIX_LLM_MODEL=<the name the server serves the model under>   # configuration only; never written to an artefact
HELIX_LLM_MODEL_LABEL=<the bank's label for it>                # telemetry, LLM_PRICE, the AI-BOM use the label
HELIX_LLM_API_KEY=<any value the server accepts>               # many local servers ignore it
HELIX_LLM_CA_BUNDLE=/etc/helix/internal-ca.pem                 # when the server uses the bank's internal CA
```

- **Per-capability models**: the `LLM_CONFIG` master's `capabilityModels` routes a capability to another model the
  same server serves (e.g. a smaller one for `translation`, a longer-context one for `document-qa`).
- **Modules** point at the same server (FOUR-PRODUCT-MERGE-PLAN §2): FinExtract `[llm] provider = "openai_compatible"`
  with `base_url`; AI CAM `CAM_LLM_PROVIDER=openai` with `CAM_GENAI_BASE_URL`; Auto-scoring `AUTOSCORING_LLM=openai-compatible`
  with `AUTOSCORING_LLM_BASE_URL`, `AUTOSCORING_LLM_MODEL` (the server's model name, sent only in the request body),
  `AUTOSCORING_LLM_MODEL_LABEL` (the label every record carries), `AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS` (the internal
  host, exactly) and, where the server needs one, `AUTOSCORING_LLM_API_KEY`, through `modules/autoscoring/cps-run.sh` only; the container image (`docker/Dockerfile.autoscoring`) still accepts fixture / anthropic / none, an owner follow-up (U5c Q1). The shipped default stays `fixture`.
- **No model at all** is a supported production posture: every capability falls back to its deterministic path, labelled
  (e.g. a translation reads "original only, not translated"; a Q&A shows the ranked passages with their citations).
- **No autonomous learning**: Helix never trains or fine-tunes a model; glossaries, templates and thresholds change only
  through maker-checker masters.

## 3. GPU sizing guidance

Sizing depends on the model, its precision, the context each capability needs and how many requests run at once. The
figures below are **assumptions to replace with the bank's own measurements** — they are not vendor claims and no
throughput number here is a benchmark.

**Memory per model replica**

```
weights      = parameters × bytes per parameter          (FP16 / BF16: 2 · 8-bit: 1 · 4-bit: ~0.5)
KV cache     = 2 × layers × KV heads × head dim × bytes × context tokens × concurrent sequences
total        ≈ (weights + KV cache) × 1.2                (runtime overhead, activations, fragmentation)
```

Worked example (assumptions stated): an 8-billion-parameter model with 32 layers, 8 KV heads of dimension 128, served in
16-bit precision. Weights ≈ 16 GB. KV cache ≈ 2 × 32 × 8 × 128 × 2 bytes ≈ 128 KB per token, so 8 concurrent
sequences of 16 k tokens ≈ 16 GB. Total ≈ (16 + 16) × 1.2 ≈ 38 GB — one accelerator with ≥ 48 GB, or two smaller ones
with tensor parallelism. A 4-bit build of the same model needs ≈ 4 GB of weights; the KV cache is unchanged unless it is
quantised too.

**Context per capability** (input + output tokens; measure on your documents)

| Capability | Typical prompt | Context to provision |
|---|---|---|
| `doc-extract`, `spreading-extract` | one document slice + field hints | 8–16 k |
| `doc-translation` | one block (≤ 4,000 characters) + glossary | 2–4 k (output ≈ input) |
| `document-qa`, `policy-answer`, `decision-memory-answer` | up to 6 fenced passages of ~700 characters | 4–8 k |
| `commentary`, `proposal-draft`, AI CAM sections | the figures package + grounded facts | 8–32 k |
| `copilot` | grounded facts for one deal or the book | 8–16 k |

**Concurrency** = peak requests per minute × average seconds per request ÷ 60. Estimate requests per minute from the
volume plan (documents uploaded per day × blocks translated per document, questions per analyst per day, memos per
week), take the busiest hour, and add headroom (×1.5). Measure seconds per request on the target hardware with a
representative prompt from each capability (the usage ledger, `GET /<svc>/api/llm/usage`, records latency and tokens
per call). Then **replicas** = concurrency ÷ sequences one replica serves within its KV-cache budget.

The deterministic paths need no GPU: a deployment can start with `provider none`, enable capabilities one at a time
under the AI governance switch, and size from the ledger's real numbers.

How to measure these figures on the bank's own server, and the table to fill in, is in `docs/SIZING-AI.md`.

## 4. Offline build: packages and images

Build once on a connected build host, carry the artefacts across the boundary, build or load offline inside.

```bash
# Maven: resolve everything (dependencies AND plugins, the CycloneDX plugin included) into a portable repository
mvn -Dmaven.repo.local=$PWD/offline/m2 -DskipTests package
mvn -Dmaven.repo.local=$PWD/offline/m2 org.cyclonedx:cyclonedx-maven-plugin:2.9.1:makeAggregateBom
mvn -Dmaven.repo.local=$PWD/offline/m2 dependency:go-offline
#   inside: mvn -o -Dmaven.repo.local=/opt/helix/m2 -DskipTests clean package

# npm: a populated cache for the frontend
(cd frontend && npm ci --cache ../offline/npm-cache)
#   inside: (cd frontend && npm ci --offline --cache /opt/helix/npm-cache)

# Python modules (AI CAM, FinExtract): a wheelhouse from each module's lock
pip download -r modules/ai-cam/deploy/requirements.lock.txt -d offline/wheels
#   inside: pip install --no-index --find-links /opt/helix/wheels -r requirements.lock.txt

# Docker: build the images, save them as tarballs, load them inside
docker compose build
docker save -o offline/helix-images.tar $(docker compose config --images)
#   inside: docker load -i /opt/helix/helix-images.tar && docker compose up -d
```

Pin every base image by digest in the build host's registry mirror, and record the tarball's sha256 beside it.

## 5. SBOM and AI-BOM

```bash
python3 scripts/build_sbom.py            # offline; --online allows one attempt to resolve the CycloneDX plugin
```

| File | What it is |
|---|---|
| `sbom/helix-maven.cdx.json` | CycloneDX 1.5 for the whole Maven reactor (the CycloneDX Maven plugin, managed in the root pom and never bound to a phase, so an ordinary offline build does not need it) |
| `sbom/helix-frontend.cdx.json` | CycloneDX 1.5 for the frontend, built from `frontend/package-lock.json` (every package, version, purl, integrity hash, dev or not) — no npm call |
| `sbom/helix-ai-bom.json` | the AI-BOM (`scripts/ai_bom.py`): the one boundary and its egress default; models by **label** only (never a provider's model identifier); every governed capability and the human gate that decides its output; every prompt-building source file with the capabilities it names and its content hash (the prompt's version), the prompt-normaliser version and the standing-rules fence; AI CAM's shipped templates with their hashes; each committed cassette set's origin, provider kind, recorded-at, normaliser and note; the local embedders, by label, with the bundled resource's sha256; the no-learning statement |

Regenerate both on every release; a prompt site whose hash changed is a prompt change to review.

## 6. Startup self-check

```bash
python3 scripts/airgap_check.py --env-file /etc/helix/helix.env --internal-hosts llm.bank.internal
python3 scripts/airgap_check.py --stack http://helix-gateway:8080 --internal-hosts llm.bank.internal   # + the running stack
```

It reports each check (`EGRESS_*`, `LLM_BASE_URL`, `OCR`, `SCAN`, `CONNECTORS`, `NOTIFY`, `COEDIT`, `MODULE_AICAM`,
`MODULE_FINEXTRACT`, `MODULE_AUTOSCORING`, `TELEMETRY_ENV`, `TELEMETRY_BUILD`, `TELEMETRY_FRONTEND`,
`TELEMETRY_ACTUATOR`, `FONTS` (`--frontend-src` checks another copy's fonts), and with `--stack` every service's effective lane plus the governed `LLM_EGRESS_ALLOWLIST` and
`EXTERNAL_DATA_PROVIDER` records) as PASS / FAIL / WARN, and exits 1 on any FAIL. Run it in the deployment pipeline
before the services start, and again against the running stack. It reads only. `scripts/e2e_airgap_check.py` asserts
it passes the shipped defaults and names each planted failure.
