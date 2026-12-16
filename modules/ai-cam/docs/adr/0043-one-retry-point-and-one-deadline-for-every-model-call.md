# ADR-0043 — One retry point and one deadline for every model call

**Status:** accepted · **Date:** 2026-11-07
**Amended by:** ADR-0051 (D-23): the deadline defaults to 1,800 s and may be set up to 1,800; the gateway waits 1,830 s on the model plane; on a streamed Claude reply the timeout is the longest it may go silent; a reply cut at a length limit is refused as `reply_cut_off` and not retried.
**Amends:** ADR-0005 (genai is still the single egress, but a live provider is now one
single-attempt function that `reliability.call` retries, the SDK's own retries are off, every
request has one deadline, and a failure answers in status and error codes only);
ADR-0006 (each `agent_trace` entry of a live call nests genai's call record, a failed
section keeps the calls it made, and a retried section starts with an empty trace)
**Builds on:** D-9 in `.rearchitecture/DECISIONS.md` (error text carries codes only)

## Context

A section job calls the model several times (extract, generate, materiality, consistency,
revisions; assumption A-4 counts about 69 base calls for a full memo). Before this change:

- the Anthropic SDK retried on its own, the httpx paths made one attempt, and nothing
  shared a deadline with the caller, so a caller that gave up at 30 s could still be billed
  for attempts at 90 s;
- an Anthropic error's message was the whole upstream body, and it travelled into the job
  row's `error`, `run.section_failed.detail.error`, the run page and the audit export;
- no route said how many attempts a call took, which request id the provider gave it, or
  which model answered;
- the worker's trace named the model the route reported, and nothing else about the call.

## Decision

### 1 — One retry point, `services/genai/reliability.py`

- **Each live provider is a single-attempt function** that `reliability.call(attempt,
  policy, *, endpoint, requested_model, deadline, earlier_attempts)` wraps. The module owns
  the policy, the deadline, backoff, Retry-After, classification and the error envelope, and
  imports nothing from the genai app. The Anthropic client is built with `max_retries=0`, so
  retries never stack.
- **What is retried:** statuses 408, 429, 500, 502, 503, 504 and 529, a timeout, and a
  connection error. **Never retried:** every other status (409 included), a content filter
  (the OpenAI-compatible `finish_reason`, or an Azure 400 with code `content_filter`, which
  maps to `model_refusal`), an Anthropic refusal, an unreadable 200, a mismatched embedding
  vector count, `x-should-retry: false`, and the reserved code `model_calls_stopped`.
- **Attempts.** `CAM_GENAI_MAX_ATTEMPTS`, default 4 (1 to 8 in the limits table, ADR-0046).
  Setting it to 1 switches retries off.
- **Delay before the next attempt.** `retry-after-ms` is read first, then `retry-after`, as
  ASCII seconds or an HTTP date; anything else is ignored. With one, the delay is at least
  0.5 s, and the call fails at once when it asks for more than 30 s or leaves no room for the
  shortest attempt. Without one, the delay is `min(20, 2^(n−1)) × (0.5 + 0.5·random)`. No
  sleep runs past the deadline.

### 2 — One deadline per request

- **`CAM_GENAI_DEADLINE_SECONDS`**, default 150 (10 to 160 in the limits table), is the whole
  time one call may take, every retry included. It is environment only: never an admin
  override, never in a run's snapshot. Startup refuses a deadline whose 15 s of slack would
  pass the gateway's 180 s cut-off, and an attempt timeout above the deadline.
- **A caller may say how long it waits**, in `X-CAM-Timeout-Seconds`
  (`common/http.py` `CALLER_TIMEOUT_HEADER`, sent by `genai_headers`). The deadline is then
  `min(genai_deadline_seconds, h − margin(h))` with `margin(h) = min(10, max(1, 0.2·h))`,
  floored at 1 s. A 25 s caller gets a 20 s deadline. Tagging classify sends 25, RAC
  extraction inside `create_run` and the query embed 60, map-headings and read-terms 50,
  the copilot edit, the intake embed and the master-config sandbox 110. The worker sends
  none, so the deadline setting applies.
- **The deadline is fixed when the request arrives**, by the pure-ASGI
  `CallerTimeoutMiddleware`, which sets a context variable. Outside a request it is now plus
  the setting.
- **Each attempt's total** is `min(genai_timeout_seconds, time left)`. After the first
  attempt, none starts with less than `min(10, genai_timeout_seconds)` left. The transport
  times each phase separately, so `phase_timeouts` sets them all: connect `min(10, t/4)`,
  pool `min(5, t/8)`, write `min(10, t/8)`, and read the rest, never less than
  `min(1, t/2)`. They sum to the attempt's total.
- **An embedding's batches share one deadline** (96 texts a batch). A later batch never
  starts with less than the shortest attempt left; when it cannot, the call fails as a
  timeout that counts the attempts of the batches before it.

### 3 — Codes only, never the provider's words

- **The envelope.** A failed call answers `502 genai_upstream_error` with text built from
  codes: "model endpoint returned 529 (overloaded_error) after 4 attempts", "… timed out after
  N attempts", "… timed out before the first attempt", "… unreachable after N attempts",
  "… returned an unreadable response", "… returned a mismatched vector count", and
  "embedding endpoint …" for embeddings. A refusal is `502 model_refusal` with the unchanged
  sentence. The reserved stop is `503 model_calls_stopped`. `details` is
  `{attempts, reason, status, code, request_id}`.
- **Sanitising.** A request id or model name is kept only when it is ASCII, at most 128
  characters and matches `^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$` (`common/failures.py`
  `safe_id`). An error code is kept only when it matches `^[A-Za-z0-9_.-]{1,64}$`
  (`safe_code`). Anything else is dropped.
- **The shared failure fields.** `failure_fields(exc, *, job, cause)` returns
  `{job_id, kind, cause, claims, error_type?, upstream?}`, where `upstream` is
  `{reason, status, code, attempts, request_id}` from the envelope's `details`. It never
  returns exception text. Every failure event of ADR-0045 is built from it.

### 4 — The call record

- `GenResult` and `EmbedResult` carry `call: {attempts, request_id?, reported_model?,
  requested_model?}`. A route adds `call` only when the provider made a real call, so a mock
  reply never carries it. An embedding adds up attempts across its batches and keeps the last
  request id.
- The worker nests it in each `agent_trace` entry as `call`, and in each
  `run.section_completed.detail.token_usage[]` entry. It is nested because its `attempts`
  counts tries at one model call while the job's own `attempts` counts claims.
- `GET /api/genai/config` gains `deadline_seconds`, `max_attempts` and
  `attempt_timeout_seconds` (the smaller of the timeout and the deadline).

### 5 — Seams for W4, built and unused

- `reliability.attempt_hooks` runs before each attempt; the list is empty.
- `model_calls_stopped` is reserved and never retried.
- `requested_model` is recorded on every live call.

### Corrected after review

- **FX-W1-1: an embedding stops at its shared deadline.** No batch after the first starts
  with less than the shortest attempt left. A later batch that the floor refuses ends the
  call as a 502 timeout with the attempts of every batch so far (`earlier_attempts`).
  Accepted scope (fix gate point 5): attempts are summed only when a later batch is refused
  before its first attempt. See Residuals.
- **FX-W1-3: hook time counts against the attempt.** The hooks run first, and what is left
  is measured after them. A hook that raises fails the call with the attempts made so far.
  This changes the order R-W1-15 described; the ruling wins.
- **FX-W1-4: no attempt after the deadline; the phases never outlast an attempt.** When the
  deadline has passed before the first attempt, nothing is sent and the call fails as a
  timeout with 0 attempts, "timed out before the first attempt". Below 2 s the read phase is
  floored at half the total, not at 1 s, so the four phases sum to the attempt's total for
  every total. This changes R-W1-3's "read at least 1 s"; the ruling wins.
- **FX-W1-5: an unreadable 200 from Anthropic is "unreadable".** A 200 the SDK cannot parse
  (bad JSON, HTML, a JSON list, a body without `content`, `stop_reason` or `usage`) fails
  after one attempt as reason `unreadable`, and the exception text is never read.
- **FX-W1-6: a retried section starts clean, and the failed attempt's calls stay on
  record.** `run.section_failed` carries `token_usage`, the failed attempt's calls in the
  shape of the run's `token_usage` entries, when the job failed with an exception.
  `retry_section` and the reaper's requeue clear `agent_trace`, `tokens_in` and
  `tokens_out`. This changes R-W1-8 ("a failed section keeps its partial trace"): the trace
  is kept on the failed row and in the failure event, and cleared when the row is queued
  again. The ruling wins.
- **FX-W1-7: the endpoint's own model name passes `safe_id`.** On the live
  OpenAI-compatible and Anthropic paths, `GenResult.model` is the body's model only when it
  passes `safe_id`; otherwise it is the requested name. Azure keeps its deployment, and the
  mock classes are unchanged. This changes R-W1-6's "GenResult.model unchanged" for that one
  case; the ruling wins.
- **FX-E2E-5: one word, one meaning.** The run page's sections table calls the number of
  times a worker started a section "Times run", with a title saying retries are included.
  "Attempts" is kept for one model call's attempts: the trace's "· N attempts" and genai's
  messages.
- **FX-E2E-7: the page shows the model that was asked for.** When a call record's
  `requested_model` differs from the model shown, the trace's model cell adds
  "asked for <requested_model>". It reads only the call record, which `safe_id` keeps safe.

## Consequences

- A call that cannot finish inside its caller's wait stops sending, and no caller is billed
  for attempts it will never read.
- The text a reader sees for a failed call is the same on the run page, in the job row, in
  the audit export and in a log line, and it is codes only.
- A retry storm can multiply billable calls by up to `genai_max_attempts` (4 by default)
  for the calls it hits. W4's per-run budget is what bounds that.
- W4 can stop calls and count them through `attempt_hooks` without touching a provider.
  Because a hook runs before the floor check, it can run for an attempt the deadline then
  refuses: **W4 must count a call when its request is sent, not when its hook runs** (fix
  gate point 6).

## Residuals

- The lock file's SDK version (0.120.2) differs from the venv's (1.15.0). The providers
  classify errors with `getattr` only, so both work. A CI job that installs from the lock, or
  aligning the two, is the follow-up (spec §9).
- A server that trickles bytes can stretch one read phase of an attempt. The gateway's 180 s
  cut-off still bounds the caller (spec §9).
- `POST /api/runs` runs the connectors (0 means no cap) and RAC extraction inside the
  gateway's 180 s, so a user can see a 502 for a run that was created (spec §9).
- Retries can multiply billable calls up to 4× during a storm, with no per-run cap until W4
  (spec §9).
- A failure inside a later embedding batch reports that batch's own attempts, so the call's
  total attempts are under-reported (fix gate point 5).
- W4 is not built: the model pin and the stop switch (spec §9). The owner's two decisions for
  it stand: when the stop switch cannot be read, model calls stop (D-3), and a business admin
  picks the model and provider only from a list an operator approved in the deployment
  configuration (D-4).
