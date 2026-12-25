# Sizing the AI capabilities: what Helix adds, and what the GPU must serve

This note separates two questions that are easy to mix up:

1. **What Helix adds around a model call** — the time a request spends in the gateway, the service, the prompt
   fence, the safety screen and the ledger, on top of the model's own time. The load suite's AI lane
   (`scripts/perf_load_suite.py --ai`) measures this against a responder whose service time is known, so the
   difference is Helix's.
2. **What the model server must serve** — tokens, time to first token, throughput per sequence, concurrency and
   KV-cache headroom. This depends on the model, its precision, the context each capability sends and the bank's
   volume. Helix cannot state it for the bank: it is measured on the bank's own server.

The worked memory arithmetic and its assumptions stay in `DEPLOYMENT-AIR-GAPPED.md` §3. This note says what to
measure, how, and where to record it. **No figure below is a vendor claim or a benchmark.**

## 1. Helix's overhead around a model call (measured)

The AI lane runs the four model-backed endpoints (RAG narrative, proposal commentary, snippet translation, copilot)
on a private stack, beside the classic load classes, against `scripts/perf_llm_responder.py`: a deterministic
OpenAI-compatible responder that holds each call for `ttftMs + completion tokens × 1000 / tokensPerSecond` inside a
fixed number of slots, and answers text that is labelled as not a model's. Overhead = the request's latency minus
that modelled time. A call that fell back to the deterministic path is never counted as a sample.

From the committed reference run `docs/handoff/u5-lane-c-perf/report.md` (commit `3b32162`, after the round-2 fixes; host: a 4-CPU Linux VM;
JVM 21.0.13.1 at `-Xms1g -Xmx1g`; private PostgreSQL 16 with durable commits; **synthetic responder profile**: ttft
300 ms, 40 tokens/s per sequence, 8 slots, label `perf-responder` — not a model and not any hardware). Nominal is
2 AI virtual users beside 4 classic ones, peak 6 beside 12, 60 s each:

| Capability | Modelled call ms | Overhead p50 / p95 ms, nominal | Overhead p50 / p95 ms, peak | Bound (p90 / p95) ms |
|---|---|---|---|---|
| `rag-narrative` | 3300 | 65 / 94 | 91 / 141 | 3000 (AI_DRAFT) |
| `commentary` | 5300 | 119 / 257 | 195 / 250 | 3000 (AI_DRAFT) |
| `translation` | 1300 | 47 / 111 | 62 / 105 | 3000 (AI_DRAFT) |
| `copilot` | 3300 | 155 / 216 | 255 / 398 | 5000 (AI_COPILOT) |

Every answer was model-drafted (0 fallbacks), the ledger recorded at least one ANSWERED model call per sample, and
the AI deals' figures of record were byte-identical after the run. The classic classes stayed within their bounds
beside the AI load (`report.md`). The bounds are borrowed from the classic classes, not derived from a measurement
(handoff `u5-lane-c.md`, Q5). A different host gives different figures: re-run the suite there.

What this does **not** say: anything about a real model's speed, its token counts (the responder's are an estimate,
characters ÷ 4), or GPU capacity. The responder answers every call in its modelled time; a real server under load
does not.

## 2. What to measure on the bank's model server, per capability

| Metric | Why it matters |
|---|---|
| prompt tokens (p50 / p95) | KV cache per sequence; prefill time |
| completion tokens (p50 / p95) | decode time; the per-capability `max-tokens` |
| time to first token | the wait before any text, dominated by prefill |
| tokens per second per sequence | decode speed at that concurrency |
| p95 latency at N concurrent | the figure the user feels |
| KV-cache headroom | how many sequences fit before the server queues or evicts |
| sequences per replica | the concurrency one replica sustains within its p95 |
| replicas for the bank's volume | concurrency at the busiest hour ÷ sequences per replica (DEPLOYMENT-AIR-GAPPED §3) |

### Auto-scoring's calls per case (stated from the code, not measured)

The Auto-scoring module makes one model call per parameter it assesses — 63 on the SME model — plus its
extraction calls, at most 10 at once (`DEFAULT_CONCURRENCY`, `modules/autoscoring/assessment/orchestrator.py`). CPS's
risk-service waits at most 180 s for the module's answers (`helix.autoscoring.read-timeout-seconds`, `AUTOSCORING_READ_TIMEOUT_SECONDS`,
`risk-service/src/main/resources/application.yml`), and falls back to its built-in heuristic, labelled BUILT_IN,
beyond that. So 63 calls in ⌈63 ÷ 10⌉ = 7 waves must finish inside 180 s: about **25 s per call at most, before the
extraction calls are counted** — *a derived bound, not a measurement*. A model server that cannot hold that at 10
concurrent sequences turns every Auto-scoring answer into a BUILT_IN fallback.

## 3. How to measure

1. Run the bank's OpenAI-compatible server on an internal host.
2. List that host in `HELIX_LLM_EGRESS_ALLOWED_HOSTS` and give the deployment a label (`HELIX_LLM_MODEL_LABEL`).
3. Run the load suite's external-model mode:

   ```bash
   PERF_MODEL_API_KEY=<only if the server needs one> \
   python3 scripts/perf_load_suite.py --ai \
     --model-base-url https://llm.bank.internal/v1 --model-egress-host llm.bank.internal \
     --model-label local-gpu-a [--model-name <the server's model name>] \
     [--model-ca-bundle <the bank's internal CA, PEM>] --out <dir>
   ```

   A server whose certificate comes from the bank's internal CA needs `--model-ca-bundle` (passed to the stack as
   `HELIX_LLM_CA_BUNDLE`); without it every pre-flight call fails TLS and the run is NOT RUN. A `--model-name` the
   report would carry (equal to, inside or containing the label, or anywhere in the targets file) is refused before
   anything boots.

   It boots the same private stack with no responder. `AI_LATENCY` is NOT_ASSESSED (no modelled service time to
   subtract); the drafted, ledger, figures-unchanged and classic gates still apply. The report states latency, ledger
   latency and the server's real token counts per capability, by label only — the model name is never written.
4. Read the ledger for the per-call figures: `GET /<svc>/api/llm/usage?capability=<cap>` (latency, prompt and
   completion tokens, outcome).
5. Raise `ai.load` concurrency in a copy of `config/perf/targets.json` (`--targets`), and raise `ai.responder.slots`
   to at least the new peak (the targets validator refuses a peak above the slots in every mode, even though no
   responder runs in external mode); repeat until p95 or the KV cache saturates; that concurrency is the replica's.
6. For Auto-scoring, start the module on its adapter (`AUTOSCORING_LLM=openai-compatible`, `modules/autoscoring/README.md`)
   against the same server and time a case of the model the bank uses.

## 4. The GPU table (to be filled by the bank)

Every cell reads **Not stated** until a measurement on the bank's hardware fills it.

| Capability | prompt tok p50 / p95 | completion tok p50 / p95 | TTFT | tok/s per seq | p95 at N | KV headroom | seq / replica | replicas | provenance (hardware, server, model label, date, report) |
|---|---|---|---|---|---|---|---|---|---|
| `rag-narrative` | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated |
| `commentary` | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated |
| `translation` | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated |
| `copilot` | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated |
| Auto-scoring, per parameter | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated |
| `doc-extract`, `spreading-extract` | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated |
| `doc-translation` | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated |
| `document-qa`, `policy-answer`, `decision-memory-answer` | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated |
| `proposal-draft`, AI CAM sections | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated | Not stated |

Record a model by its **label** only (the AI-BOM rule, `scripts/ai_bom.py`), never the provider's model identifier.
