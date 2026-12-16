# ADR-0051 — No platform cap on a model call: the model's own limits are the only ones

**Status:** accepted · **Date:** 2026-11-16
**Decisions:** D-23 (`.rearchitecture/DECISIONS.md`). D-6 to D-9 hold here as everywhere.
**Builds on:** ADR-0043 (one retry point and one deadline), ADR-0044 (a running job renews its
lease), ADR-0046 (one table of limits), ADR-0048 (the knowledge block goes first in every memo
call), ADR-0049 (a document goes whole, or is read in full in parts).
**Replaces:** the 2,000-token reply ceiling (`CAM_GENAI_MAX_TOKENS`), the 8,192-token ceilings of
the reading and knowledge-base calls, the 160 s ceiling on a call's deadline and the 150 s default,
and the business admin's 200,000-character document budget as the size of a Claude call.

## Context

The owner asked whether a reply was held to 2,000 tokens. It was: every drafting call asked for at
most 2,000 tokens (`config.genai_max_tokens`), a reading or knowledge-base call for at most 8,192,
and a reply that reached its ceiling stopped mid-sentence and went into the memo as if complete;
nothing read the stop reason. A call's documents were held to 200,000 characters
(`grounding_budget_chars`), so a 300-page annual report was read in parts, and a call had 150 s.

The owner wrote:

> "Remove any cap on output
> Also remove caps on calls - we have agreed to pass full documents and full kB (it will never be 8192)"

and, to four recommendations (no reply ceiling, a 30-minute call with a 2-minute stall retry,
reading in parts only beyond the model's window, the knowledge base and documents cached across
sections), "Go all 4 recommendations".

The model's own limits cannot be removed: on every current Claude model a request holds up to
1M tokens and a reply up to 128,000 (the Messages API states both per model on
`GET /v1/models/{id}` as `max_input_tokens` and `max_tokens`). The Messages API also requires a
`max_tokens` on every request, and the SDK requires a streamed request for a long reply.

## Decision

1. **A reply runs to the model's own maximum.** A Claude call asks for the `max_tokens` the
   models endpoint reports for its model, read once per model by `AnthropicProvider.model_limits`
   (the config route asks), and `FALLBACK_MAX_OUTPUT_TOKENS` (64,000) when it has not been read.
   An OpenAI-compatible or Azure call sends no `max_tokens`, so the server's own maximum applies.
   No setting caps a reply: `CAM_GENAI_MAX_TOKENS`, `CAM_READING_MAX_OUTPUT_TOKENS` and
   `CAM_KNOWLEDGE_MAX_OUTPUT_TOKENS` are gone from the settings, the table of limits and the
   environment files (a deployment that still sets one starts, and the value is ignored). The
   LLM endpoint has no `genai_max_tokens` any more: one an older screen sends is ignored, and
   one saved before is not applied. The Max tokens field left the settings screen, and the
   config route reports `max_tokens: null`. Only a prompt master that sets its own
   `model_overrides.max_tokens` has a ceiling (0 to 1,000,000; 0 is none).
2. **A reply cut at a limit is refused.** A stop reason of `max_tokens`,
   `model_context_window_exceeded` or `length` is the failure `cut_off`, answered as 502
   `reply_cut_off`, never retried. A section fails with that reason rather than print a half
   reply; a reading call takes it as it takes a timeout and asks again in smaller groups.
3. **A call's documents fill the model's window.** At run creation the platform reads the model's
   window (`context_window_tokens` on `GET /api/genai/config`) and sets the run's document text per
   call to `window_budget_chars`: the window less 48,000 tokens kept for the instructions, the facts
   and the reply, at 3 characters a token, less the knowledge-base block. On a 1M-token model that
   is about 2.8 million characters, so a 300-page annual report and the whole knowledge base go to
   every section call that uses them. The run records `grounding_budget_source: model_window`. A
   prompt the model still refuses as too long halves the budget and reads the rest in parts, as
   before (ADR-0049, 3.8). The settings' figure is used only for a model that reports no window
   (an Azure deployment, a server that does not name it, the offline model); a vLLM server's
   `max_model_len` is read. The table's ceiling for that figure is 10,000,000.
4. **A call may run 30 minutes.** `CAM_GENAI_DEADLINE_SECONDS` defaults to 1,800 s and may be set up
   to 1,800. Every model call's attempt may use the whole of what is left of it.
   `CAM_GENAI_TIMEOUT_SECONDS` (120 s) is now the longest a streamed Claude reply may go silent: it
   is the read timeout between two chunks, and a silent stream is retried. The gateway waits
   1,830 s on the model plane (`/api/genai`, services only) and 180 s on every other hop; the
   worker and the knowledge-base jobs wait 1,900 s. A call longer than the job lease keeps it: the
   heartbeat renews it (ADR-0044). A caller that says it waits less (chat, tagging) still shortens
   its own calls.
5. **The knowledge base and the documents are cached across sections.** The layout of ADR-0049 A6
   stands: the knowledge block, one fixed line, then the documents, then the instructions. The
   file's own documents now go longest first, and with more than one a cache point closes the
   longest, so every section whose documents include the annual report reads it from the
   provider's cache even when its other documents differ. The bytes sent are unchanged when a
   section has one document.

## Consequences

- Cost: every section call that uses the annual report carries it. For a report of about 350,000
  tokens read by 12 sections, the input is about $21 a memo at $5 a million input tokens without
  the cache, and about $4 with it (one cache write, eleven reads).
- Long prompts can blur detail; the reading in parts that avoided that now happens only beyond the
  model's window.
- An OpenAI-compatible or Azure call is not streamed, so it has no stall retry: an attempt may use
  the whole deadline and is retried only if it fails.
- A deployment that copied the old `.env.example` keeps `CAM_GENAI_DEADLINE_SECONDS=150` until it is
  changed; the ceilings it copied are ignored. DEPLOYMENT.md's upgrade note says so.
- The chat and the tagging calls still wait as long as their callers say (110 s for the chat).
- The intake limits stay as they were, by the owner's choice: a file's first 5,000,000 characters
  and 50,000 rows a sheet, disclosed every time.
- With fewer, longer calls, a reading call now carries every section of a part in one reply
  (it took two at 8,192 tokens), so a reading costs fewer calls.
