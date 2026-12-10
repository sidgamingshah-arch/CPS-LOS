# ADR-0053 — A PDF goes to the model as the file itself; the platform's extract stays the record

**Status:** accepted · **Date:** 2026-11-17
**Decisions:** D-25 (`.rearchitecture/DECISIONS.md`). D-6 to D-9 hold here as everywhere.
**Builds on:** ADR-0049 (a document goes to the model whole, or is read in full in parts),
ADR-0051 (no cap of the platform's on a model call), ADR-0048 (the knowledge block and the fact
guard), ADR-0043 (one retry point and one deadline).

## Context

Every document reached the model as the text the document service extracted from it at intake.
A table lost its columns, a chart was not there at all, and a scanned page with no text layer was
not read: such a PDF was named "not read" in the section's sources and, when its doctype was
required, as present but unreadable in the memo's gap trailer.

The owner asked:

> "Tell me from an extraction perspective - does it make sense to pass all documents as objects to
> LLM rather than using any extraction service to extract ?"

The answer was to send the file as well as keep the extract, not instead of it. The figure checks
(`untraceable_numbers`), the citations, the fact guard and the reading pass all read the
platform's text, and that text is the record a reviewer can open. The owner then wrote:

> "Let's build out the object option and make it on for now by default via config"

Claude reads a PDF sent as a `document` block: each page as its text and as a picture. Its limits
are 600 pages a request (100 when the request's window is under 1M tokens) and a request of
128 MB on Claude's own API; Amazon Bedrock takes 20 MB, Google Cloud 30 MB, and the other cloud
platforms 32 MB. A page costs its text and its picture, up to 4,784 tokens on the newest Claude
models and 1,568 on older ones. On Bedrock and Google Cloud, more
than 20 image or document blocks in one request bring a stricter size limit for each picture.
OpenAI's chat completions take a PDF as a `file` part, which a gateway may pass on.

## Decision

1. **What may go as the file.** A PDF that a memo call sends whole goes to the model as the PDF
   file where the call's budget has room for its pages' pictures. Only on a provider that takes
   files: Claude's own API, an OpenAI-compatible endpoint, Azure OpenAI. Never the offline
   stand-in, so its replies and the mock digest do not move. genai's switch,
   `CAM_DOCUMENT_OBJECTS_ENABLED`, is on by default; false sends text only, as before.
2. **The extract stays.** The document's text stays in the request (`GroundingDoc.text`). genai
   checks figures, citations and quoted facts against it as it always did, and sends it when the
   file cannot go. A figure the model read from a page the platform has no text of is flagged
   untraceable, and the sources say why (point 8).
3. **The plan chooses** (`cam.common.grounding.choose_files`). A document is offered as a file when
   genai's config route says files may go (`document_objects.enabled`), the document service
   reports the file's type, size, sha256 and pages (`GET /api/documents/{id}/text` → `file`), it is
   a PDF that is not locked by a password and could be opened, and the plan sends it whole. The
   pictures are paid for out of the call's budget, in item order: a file costs its text and
   `pages × page_tokens × 3` characters, and is chosen only while the budget has room. The
   request's limits hold too: at most `max_files` files, `max_pages` pages, and
   `max_request_bytes`, counted as 256 KB plus 1.2 bytes for each character of text sent plus each
   file in base64.
4. **genai checks again and fetches the file** (`genai/document_objects.py`). It sends a file only
   while its own switch is on, the provider takes files and has not refused one, and the request's
   files, pages (at most 600) and bytes stay within the limits. It reads the file from the document
   service through the gateway, with its own service identity, pinned to the case the plan named
   (`GET /api/documents/{id}/file?case_id=`), and sends it only when it starts with `%PDF-` and its
   sha256 is the plan's. A file the plan names no case or no sha256 for is never read: it goes
   as its text. Files are kept in memory, up to 128 MB, for the section's later calls, keyed by
   the case as well, so a file read for one case is never served for another.
   Nothing logs a file or its text: a log line names codes and counts.
5. **In the prompt** the file takes the place of its text between the same fence lines:
   `<document doctype=".." label=".." form="file">`, then a placeholder, then `</document>`. Claude
   is sent a `document` block, in base64, where the placeholder is. An OpenAI-compatible endpoint
   is sent a `file` part named `document-<n>.pdf`, never the uploaded file's name. A call with a
   file is always laid out documents first. A file weighs what it is counted as in the documents'
   order, and the cache points fall where they did, so the file is cached with the documents
   before it.
6. **An endpoint that refuses the file is sent the text.** A 400, 415 or 422 from the endpoint on a
   call with files is sent again at once as text. When the text call succeeds, the files were what
   it refused: genai sends no file again until its provider is rebuilt (a save of the model
   settings, `POST /api/genai/reload`, or a restart), and its config route says
   `{"enabled": false, "reason": "refused"}`. A prompt the model refuses as too long with its files
   is sent again as text without that memory. Any other failure is raised as before, since the
   text would meet it too.
7. **genai says what it sent.** A response whose request offered a file carries
   `document_objects: {sent, pages, bytes, as_text?, fallback?}`; `as_text` names each file sent
   as text with why (`switched_off`, `provider`, `refused`, `not_pdf`, `not_whole`, `no_pages`,
   `limits`, `unavailable`, `too_long`). When genai sent fewer files than the plan offered, the
   worker makes the plan again with only the files it sent: after the extraction call, so the
   drafting call offers what the model read; after the draft, for the section's sources; and after
   a reconcile re-draft. Each call's trace entry records the counts and reason codes.
8. **The sources say how it was read.** A source sent as the file has `form: "file"` and
   `file_pages`, and the pages intake found no text on move from `unread` to `unchecked`: the model
   read their pictures, but no figure from them can be checked against text. The run page shows a
   "PDF file" chip and names those pages. The record line, and the memo's Sources appendix, read
   "sent whole as the PDF file (12 pages); no text of pp. 3–5 to check figures against".
9. **A scanned PDF is a document again.** With files on, a PDF intake found no text in, with its
   pages counted, is present: it grounds the sections of its doctype and is sent as the file where
   the budget has room. Where it is not chosen, it is named "not read", as before. A PDF locked by
   a password or one that could not be opened stays unreadable.

The limits are genai's environment settings, held to the platform's table of limits (ADR-0046):

| Setting | Default | Bounds | What it is |
|---|---|---|---|
| `CAM_DOCUMENT_OBJECTS_ENABLED` | `true` | | the switch |
| `CAM_DOCUMENT_OBJECTS_MAX_REQUEST_MB` | 20 | 1–500 | the largest request the endpoint takes |
| `CAM_DOCUMENT_OBJECTS_MAX_PAGES` | 100 | 1–600 | pages of files in one request; 100 under a 1M window |
| `CAM_DOCUMENT_OBJECTS_MAX_FILES` | 20 | 1–100 | files in one request |
| `CAM_DOCUMENT_OBJECTS_PAGE_TOKENS` | 4784 | 100–20,000 | what one page's picture is counted as |

## Consequences

- With the switch off, or the offline stand-in, every call is what it was: no request, response,
  trace entry or source changes, and the mock digest is the same.
- A file costs more than its text: up to 4,784 tokens a page on every call that sends it (the
  extraction call, the draft and each revision of each section that uses it). The prompt cache
  serves the documents again within a section and across sections. The trace's `tokens_in` shows
  the cost.
- Where genai reports no model window, the plan's budget is the business admin's 200,000
  characters, and a page's picture counts as 14,352 of them: only a short PDF, about a dozen pages
  beside its text, goes as the file. Where the window is reported (ADR-0051), most PDFs of a
  hundred pages or fewer do.
- The plan reads genai's config through a one-minute cache. After a refusal the plan may offer
  files for up to a minute; genai sends their text and says `refused`.

## Residuals

- **Text only, still:** the reading pass (a document too long for its call is read in parts as
  text, ADR-0049), the memo's chat, the risk-acceptance sheets and the checks.
- **One refusal turns files off** for the genai process until its provider is rebuilt, so one bad
  file can stop files for every memo until a reload.
- **A gateway that drops a file part without refusing it** leaves the model with the placeholder
  and not the text. Nothing detects this yet. Test a gateway once with files on: a section whose
  sources say "PDF file" should show a `tokens_in` well above the same section with files off.
- **The fact guard and scans.** With a knowledge block, genai keeps an extracted fact only when its
  quote is in a document's text (ADR-0048). A fact read from a scanned page has no such text and is
  dropped.
- **A required doctype held only by a scan** counts as present when a run is created with files
  on. Where no section could send it as the file, it is named "not read" in the sources and in the
  trailer's pages not read, not as a required document present but unreadable.
