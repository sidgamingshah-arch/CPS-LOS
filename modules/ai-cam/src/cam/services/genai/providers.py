"""LLM providers behind the GenAI gateway.

``mock``     — deterministic, offline composer used for local dev, tests and
               demos. It only ever repeats figures found in the supplied
               grounding material, so the no-fabrication trace check stays
               meaningful end-to-end without network access.
``anthropic``— the bank-approved model endpoint via the official Anthropic SDK
               (swap-in point for Bedrock/Vertex per the bank's hosting choice).
``openai``   — any user-supplied, OpenAI-compatible chat-completions endpoint
               (vLLM, LiteLLM, Azure OpenAI, Ollama, a bank-hosted gateway).
               Configured entirely from env: base URL, model, and an API key
               read from a named env var at construction — never logged (NFR-06).
"""
from __future__ import annotations

import dataclasses
import hashlib
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field

import httpx

from cam.common import llm_egress
from cam.common.config import Settings
from cam.common.errors import ApiError
from cam.common.failures import safe_id
from cam.common.tokens import estimate_usage, heuristic_count

from . import assembly, reliability
from .reliability import UpstreamFailure


@dataclass
class GenResult:
    content: str
    model: str
    usage: dict = field(default_factory=dict)
    rationale: str = ""
    # {attempts, request_id?, reported_model?, requested_model?} for a call that
    # reached a model endpoint (reliability.call_record); None for the mock,
    # which makes no call (ADR-0043)
    call: dict | None = None


@dataclass
class EmbedResult:
    vectors: list[list[float]]
    model: str
    dim: int
    usage: dict = field(default_factory=dict)
    call: dict | None = None


def _json_or_none(resp) -> object:
    """A response body as JSON, or None when it is not JSON (an HTML error page)."""
    try:
        return resp.json()
    except ValueError:
        return None


def _estimate_usage(system: str, user: str, content: str) -> dict:
    """Usage for a call whose provider reported none — see cam.common.tokens.

    Was ``len(text) // 4``, which is the rule of thumb for English prose and
    undercounts this platform's traffic by close to half: a credit memo prompt is
    mostly markdown tables and figures, where nearly every cell and pipe is its
    own token.
    """
    return estimate_usage(system, user, content)


def _read_policy(policy: reliability.Policy) -> reliability.Policy:
    """A model call's policy: one attempt may use the whole call deadline, so a
    long reply is not cut at the attempt timeout while time is left (D-19).
    Every model call is held to this since the caps came off (D-23): a reply is
    as long as the model makes it, and only a stalled stream ends an attempt
    early (`genai_timeout_seconds`, read between two chunks)."""
    return dataclasses.replace(policy, attempt_timeout=policy.deadline_seconds)


# The longest reply asked for when the provider has not said what its model can
# give (D-23). Every current Claude model accepts it; a model's own maximum,
# read from the provider's models endpoint by `model_limits`, replaces it.
FALLBACK_MAX_OUTPUT_TOKENS = 64_000

# Stop reasons that mean the reply was cut at a length limit, not finished.
CUT_OFF_STOPS = frozenset({"max_tokens", "model_context_window_exceeded", "length"})


def _cache_points(request: dict, system: str, user: str) -> list[str]:
    """The prompt's leading parts a provider may cache, shortest first: the
    knowledge block, then every cache point of the user turn (assembly)."""
    points = []
    prefix, _rest = assembly.split_knowledge(system, request.get("knowledge_block") or "")
    if prefix:
        points.append(prefix)
    for cut in getattr(user, "cache_cuts", ()):
        points.append(system + "\x00" + user[:cut])
    return points


class PromptCache:
    """The offline provider's stand-in for a provider's prompt cache (D-19, A6).

    It caches what a provider would: a leading part of at least
    `assembly.CACHE_MIN_TOKENS` tokens, at the points a prompt marks. A call whose
    marked prefix was seen before reports the tokens it read from the cache, and
    one that adds to it reports the tokens it wrote, so the cache figures of a
    run can be tested offline. Deterministic for a given order of calls; it keeps
    digests of prefixes only, never their text, and forgets the oldest past
    `size`."""

    def __init__(self, size: int = 512):
        self.size = size
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self._seen.clear()

    def figures(self, request: dict, system: str, user: str) -> dict:
        counted = [(hashlib.sha256(p.encode()).hexdigest(), heuristic_count(p))
                   for p in _cache_points(request, system, user)]
        counted = [(key, n) for key, n in counted if n >= assembly.CACHE_MIN_TOKENS]
        if not counted:
            return {}
        with self._lock:
            read = max((n for key, n in counted if key in self._seen), default=0)
            last_key, last_n = counted[-1]
            written = 0 if last_key in self._seen else last_n - read
            for key, _n in counted:
                self._seen[key] = None
                self._seen.move_to_end(key)
            while len(self._seen) > self.size:
                self._seen.popitem(last=False)
        return {name: value for name, value in (("cache_read_input_tokens", read),
                                                ("cache_creation_input_tokens", written))
                if value > 0}


MOCK_PROMPT_CACHE = PromptCache()


# --------------------------------------------------------------------- mock

# Words that carry no signal when matching a question against section text. Small
# and deliberate: an offline reply that matched on "the" would cite every section.
_STOPWORDS = {"what", "which", "where", "does", "this", "that", "them", "they",
              "have", "with", "from", "about", "into", "your", "yours", "would",
              "could", "should", "there", "these", "those", "been", "being",
              "than", "then", "when", "were", "will", "shall", "cam", "memo",
              "draft", "section", "sections", "please", "tell", "show", "give"}

_SENTENCE_SPLIT = re.compile(r"(?<=[.;])\s+|\n+")
_HAS_DIGIT = re.compile(r"\d")

# Lines that say where a section's material CAME FROM rather than what it says.
# Discarded whole, before any sentence splitting: the source list names sections,
# and a section name containing a semicolon ("Financial Analysis (Historical and
# Interim Accounts; required at least annually)") splits the list into fragments
# that no longer look like a preamble, so filtering sentence-by-sentence let the
# tail of the list through as the quote.
_PREAMBLE_LINE = re.compile(
    r"^\s*(assessment of\b|grounded on\b|prepared in\b|sources not provided\b|"
    r"\*?prepared in\b)|grounded on the following sources", re.IGNORECASE)

_MIN_QUOTE_CHARS = 30


def _substantive_sentence(body: str) -> str:
    """The sentence most likely to BE the answer: not a provenance line, not a
    sub-heading, and carrying a figure where one is available — a credit answer
    usually turns on a number.

    The length floor is a preference, not a filter. Applied as a filter it dropped
    a 28-character sentence that WAS the answer and fell back to returning the
    whole body, which is the failure this function exists to avoid.
    """
    kept = " ".join(ln.strip() for ln in body.splitlines()
                    if ln.strip() and not ln.lstrip().startswith("#")
                    and not _PREAMBLE_LINE.search(ln))
    sentences = [s.strip() for s in _SENTENCE_SPLIT.split(kept) if s.strip()]
    if not sentences:
        return (body.strip()[:200] or "(no content)")
    long_enough = [s for s in sentences if len(s) >= _MIN_QUOTE_CHARS] or sentences
    chosen = next((s for s in long_enough if _HAS_DIGIT.search(s)), long_enough[0])
    return _trim_quote(chosen)


# A quote is a pointer into the draft, not an excerpt of it. Unbounded, a section
# whose body has no sentence terminator came back as one 331-character run-on, and
# a markdown table came back as raw pipes.
_MAX_QUOTE_CHARS = 180


def _trim_quote(text: str) -> str:
    # A table row read as prose: cells joined, and the markdown separator row
    # (`|---|---|`) dropped rather than rendered as a row of dashes.
    cells = [c.strip() for c in re.split(r"\s*\|\s*", text)]
    cells = [c for c in cells if c and not re.fullmatch(r"[:\-\s]+", c)]
    text = " · ".join(cells) if len(cells) > 1 else (cells[0] if cells else "")
    text = re.sub(r"\s{2,}", " ", text).strip()
    if len(text) <= _MAX_QUOTE_CHARS:
        return text
    cut = text[:_MAX_QUOTE_CHARS]
    space = cut.rfind(" ")
    return (cut[:space] if space > _MAX_QUOTE_CHARS // 2 else cut).rstrip(" ,;:·") + " …"

_LENGTH_FACTS = {"concise": 3, "standard": 6, "detailed": 10}


def _fact_sentences(text: str, cap: int) -> list[str]:
    facts = []
    for raw in _SENTENCE_SPLIT.split(text or ""):
        s = " ".join(raw.split()).strip(" -|")
        if 15 <= len(s) <= 240 and _HAS_DIGIT.search(s):
            facts.append(s.rstrip(".") + ".")
        if len(facts) >= cap:
            break
    return facts


class MockProvider:
    # This provider runs no model. Every consumer that shows a verdict to a
    # human needs to be able to SAY so, structurally rather than by matching a
    # string in a note — a tag in prose reached no screen at all.
    offline = True

    name = "mock"

    # The offline stand-in reads the extracted text: it is never sent a file
    # (D-25), so its replies, and the digest they are pinned by, do not move.
    takes_files = False

    def __init__(self, settings: Settings):
        self.model = "mock-cam-composer-v1"

    @staticmethod
    def model_limits(model: str | None = None) -> dict:
        # no model, so no window: a run keeps its settings' document budget
        return {}

    @staticmethod
    def _cached(result: GenResult, request: dict, system: str, user: str) -> GenResult:
        """What a provider's cache would have served and stored for this prompt,
        on the result's call record; nothing for a prompt too short to cache."""
        figures = MOCK_PROMPT_CACHE.figures(request, system, user)
        if figures:
            result.call = figures
        return result

    def generate(self, request: dict, system: str, user: str) -> GenResult:
        return self._cached(self._generate(request, system, user), request, system, user)

    def _generate(self, request: dict, system: str, user: str) -> GenResult:
        placeholders = request.get("placeholders") or {}
        docs = request.get("grounding_docs") or []
        prefs = (request.get("preferences") or {}) if not request.get("fixed_format") else {}
        # The subject of THIS block, which on a per-entity section is the party
        # being assessed rather than the transaction's borrower. Falls back to the
        # borrower, so a combined section is unchanged. Without this the offline
        # composer prints "Assessment of <borrower>" under a guarantor's heading —
        # the mock never reads the prompt, so resolving {{subject_name}} there
        # cannot reach it.
        borrower = (placeholders.get("subject_name")
                    or placeholders.get("borrower_name", "the borrower"))
        industry = placeholders.get("industry_name", "")

        cap = _LENGTH_FACTS.get(prefs.get("length", "standard"), 6)
        facts: list[tuple[str, str]] = []
        extracted = request.get("extracted_facts") or []
        if extracted:
            # agentic pipeline: the extraction agent's facts are the grounding
            for fact in extracted[:cap]:
                quote = str(fact.get("quote", "")).rstrip(".") + "."
                facts.append((str(fact.get("source", "source")), quote))
        for doc in docs:
            if extracted:
                break
            for fact in _fact_sentences(doc.get("text", ""), max(2, cap // max(len(docs), 1) + 1)):
                if len(facts) < cap:
                    facts.append((doc.get("label") or doc.get("doctype_code", "source"), fact))

        # WHICH DOCUMENTS GROUNDED THE SECTION IS NOT MEMO CONTENT. It used to open
        # every section — "grounded on the following sources: cad_report:GASG_CAD…,
        # Section output · ESG Assessment, …" — sixteen labels ahead of the first
        # sentence of analysis. A credit paper does not cite its own plumbing; the
        # same information is on the job's `input_docs` and in the figure-level
        # citations, which is what the evidence panel and the citation markers read.
        parts: list[str] = []
        intro = f"Assessment of {borrower}"
        if industry:
            intro += f" ({industry})"
        parts.append(intro + ".")

        if not docs:
            parts.append("[data gap: no mapped source documents were available for this section]")
        elif not facts:
            parts.append("The mapped source documents contain no quantitative data points "
                         "usable for this section. [data gap: quantitative inputs missing "
                         "from mapped sources]")
        elif prefs.get("table_usage") == "prefer":
            rows = ["| Observation |", "|---|"]
            rows += [f"| {fact} |" for _label, fact in facts]
            parts.append("\n".join(rows))
        elif prefs.get("structure_bias") == "bullets":
            parts.append("\n".join(f"- {fact}" for _label, fact in facts))
        else:
            parts.append(" ".join(fact for _, fact in facts))

        # Ratios a real draft computes: they appear in no source document, so
        # they exercise the figure-level citation path that traces a computed
        # figure to the statements it is computed FROM. Stated only where the
        # extracted line items support them.
        if extracted:
            from . import agents
            derived = agents.mock_derived_metrics(extracted)
            if derived:
                parts.append("Derived metrics, computed from the figures above: "
                             + ", ".join(derived) + ".")

        # A data gap is credit content and stays. WHICH AGENT FOUND IT is not, so it
        # is no longer named: the heading said "(per check agent)" and a revision
        # announced itself as "Figures realigned … per the consistency check", both
        # of which describe the platform rather than the obligor. The check that
        # raised each gap is on the section's `checks` and reaches the reader
        # through the run view.
        feedback = request.get("feedback") or {}
        coverage = []
        for omission in feedback.get("omissions") or []:
            coverage.append(f"- {omission}: not evidenced in the supplied sources "
                            "[data gap: input required]")
        if coverage:
            parts.append("**Not evidenced in the supplied sources:**\n" + "\n".join(coverage))

        content = "\n\n".join(parts)
        return GenResult(content=content, model=self.model,
                         usage=_estimate_usage(system, user, content))

    def edit(self, request: dict, system: str, user: str) -> GenResult:
        return self._cached(self._edit(request, system, user), request, system, user)

    def _edit(self, request: dict, system: str, user: str) -> GenResult:
        current = request.get("current_content", "")
        instruction = (request.get("instruction") or "").lower()
        docs = request.get("grounding_docs") or []

        if request.get("scope") == "document":
            return self._answer_about_draft(current, request.get("instruction") or "",
                                            system, user)

        if "shorten" in instruction or "concise" in instruction or "summar" in instruction:
            sentences = [s for s in _SENTENCE_SPLIT.split(current) if s.strip()]
            keep = max(1, len(sentences) // 2)
            content = " ".join(s.strip() for s in sentences[:keep])
            rationale = f"Shortened the content from {len(sentences)} to {keep} sentences."
        elif "table" in instruction:
            rows = ["| # | Point |", "|---|---|"]
            idx = 0
            for s in _SENTENCE_SPLIT.split(current):
                s = " ".join(s.split()).strip("-| ")
                if _HAS_DIGIT.search(s) and len(s) > 10:
                    idx += 1
                    rows.append(f"| {idx} | {s} |")
            content = "\n".join(rows) if idx else current
            rationale = (f"Converted {idx} quantitative points into a markdown table."
                         if idx else "No quantitative points found to tabulate; content unchanged.")
        elif docs:
            facts = []
            for doc in docs:
                facts += [f"- {fact} *(source: {doc.get('label') or doc.get('doctype_code')})*"
                          for fact in _fact_sentences(doc.get("text", ""), 4)]
            supplement = ("\n\n**Supplementary analysis from newly supplied documents:**\n"
                          + ("\n".join(facts) if facts
                             else "- The supplied documents contain no additional quantitative "
                                  "data points. [data gap]"))
            content = current + supplement
            rationale = f"Incorporated {len(docs)} newly supplied document(s) as additional grounding."
        else:
            content = " ".join(x.strip() for x in current.splitlines() if x.strip())
            if content == current:
                content = current + "\n\n*Reviewed against the instruction; no factual changes required.*"
            rationale = ("Reformatted the section per the instruction without altering facts "
                         "or figures.")

        return GenResult(content=content, model=self.model, rationale=rationale,
                         usage=_estimate_usage(system, user, content))

    def _answer_about_draft(self, current: str, question: str,
                            system: str, user: str) -> GenResult:
        """Answer a document-scoped question offline.

        It must NOT return the draft. Document-scoped replies are printed to the
        analyst as the assistant's answer, so echoing the memo back would put the
        whole document in the chat panel dressed as a response. What it can do
        honestly is point at the sections that bear on the question and quote a
        line from each — locating the answer without inventing one.
        """
        words = {w for w in re.findall(r"[a-z]{4,}", question.lower())} - _STOPWORDS
        # Body lines are kept as LINES. Joining them with a space first destroyed the
        # line structure `_substantive_sentence` needs to discard the provenance
        # line, so the quote came back as the section's source list.
        sections: list[tuple[str, str]] = []
        heading, body = "", []
        for line in current.splitlines():
            if line.startswith("## "):
                if heading:
                    sections.append((heading, "\n".join(body)))
                heading, body = line[3:].strip(), []
            elif line.strip():
                body.append(line.strip())
        if heading:
            sections.append((heading, "\n".join(body)))

        scored = sorted(
            ((sum(1 for w in words if w in (h + " " + b).lower()), h, b) for h, b in sections),
            key=lambda t: -t[0])
        hits = [(h, b) for score, h, b in scored[:3] if score]
        if not hits:
            content = ("The draft does not appear to address that. Nothing here has been "
                       "inferred — ask about a section by name, or check the Data Gaps & "
                       "Disclosures annexure for what the file is missing. "
                       "(Offline model: this reply locates material in the draft rather "
                       "than reasoning about it.)")
        else:
            lines = [f"Drawing on {len(hits)} section(s) of the draft:"]
            for h, b in hits:
                lines.append(f"- **{h}** — {_substantive_sentence(b)}")
            lines.append("(Offline model: this reply locates material in the draft rather "
                         "than reasoning about it. No figure has been added or changed.)")
            content = "\n".join(lines)
        return GenResult(content=content, model=self.model,
                         rationale="Answered from the draft without proposing a revision.",
                         usage=_estimate_usage(system, user, content))

    def map_headings(self, request: dict, system: str, user: str) -> GenResult:
        """Offline stand-in for the heading mapper: significant-word overlap
        between each section and each unclaimed heading.

        Honest about what it cannot do. Overlap catches a heading that says the
        same thing in nearly the same words — which the deterministic ladder
        upstream has usually caught already — and it cannot catch "Obligor
        Background & Group Structure" for "Borrower Profile", because those share
        no word at all. So on the cases this feature exists for it returns a LOW
        confidence, the resolver discards anything under its floor, and the
        section is appended and disclosed.

        That is the right offline behaviour. Inventing a plausible mapping with
        no model behind it would put content under a bank's heading on the
        strength of a word count, and the export would carry a
        `sections_placed_by_model` entry naming a model that never ran.
        """
        import json
        import re

        stop = {"and", "the", "of", "for", "to", "a", "an", "or", "in", "on",
                "its", "with", "by", "at", "from", "as"}

        def words(text: str) -> set[str]:
            out = set(re.split(r"[^a-z0-9]+", (text or "").lower()))
            return {w for w in out if len(w) > 2 and w not in stop}

        headings = [str(h) for h in (request.get("headings") or [])]
        taken: set[str] = set()
        mappings = []
        for section in request.get("sections") or []:
            bag = words(f"{section.get('name', '')} {section.get('purpose', '')}")
            best, best_score = None, 0.0
            for heading in headings:
                if heading in taken:
                    continue
                hb = words(heading)
                if not hb or not bag:
                    continue
                score = len(bag & hb) / len(hb)
                if score > best_score:
                    best, best_score = heading, score
            if best is None:
                continue
            # ALWAYS capped below the resolver's floor, with no exception for a
            # total overlap. The first version let overlap 1.0 through at 0.75,
            # and a four-word heading whose every word appears in a section's
            # purpose reached that by accident — it placed a section under the
            # document's own title. An offline word count is not evidence a
            # credit officer would agree, so offline the AI rung proposes and
            # never places: the sections it cannot reach are appended and
            # disclosed, which is the honest outcome when no model has run.
            confidence = round(min(best_score * 0.6, 0.69), 3)
            mappings.append({"section_code": section.get("section_code"),
                             "heading": best, "confidence": confidence,
                             "reason": f"offline word overlap {best_score:.2f}"})
        content = json.dumps({"mappings": mappings})
        return GenResult(content=content, model=self.model,
                         rationale="Offline word-overlap mapping; no model consulted.",
                         usage=_estimate_usage(system, user, content))

    def classify(self, request: dict, system: str, user: str) -> GenResult:
        """Deterministic semantic-ish fallback: bag-of-words overlap between the
        document and each doctype's whole vocabulary (name, code, synonyms,
        keywords AND description) — catches documents whose wording overlaps a
        type without containing its exact master phrases."""
        import json
        import re

        words = set(re.split(r"[^a-z0-9]+",
                             f"{request.get('filename', '')} {request.get('text', '')}".lower()))
        words.discard("")
        best_code, best_overlap = None, 0
        for doctype in request.get("doctypes") or []:
            vocab = " ".join([doctype.get("code", "").replace("_", " "),
                              doctype.get("name", ""), doctype.get("description", ""),
                              " ".join(doctype.get("synonyms") or []),
                              " ".join(doctype.get("keywords") or [])]).lower()
            vocab_words = {w for w in re.split(r"[^a-z0-9]+", vocab) if len(w) > 2}
            overlap = len(words & vocab_words)
            if overlap > best_overlap:
                best_code, best_overlap = doctype.get("code"), overlap
        payload = {"code": best_code if best_overlap >= 3 else None,
                   "confidence": round(best_overlap / (best_overlap + 3.0), 3),
                   "rationale": (f"{best_overlap} vocabulary words overlap with "
                                 f"'{best_code}'" if best_code else "no meaningful overlap")}
        return GenResult(content=json.dumps(payload), model=self.model,
                         usage=_estimate_usage(system, user, json.dumps(payload)))

    # agentic pipeline roles — deterministic mirrors of the model behaviour
    def extract(self, request: dict, system: str, user: str) -> GenResult:
        import json

        from . import agents
        content = json.dumps(agents.mock_extract(request))
        return self._cached(GenResult(content=content, model=self.model,
                                      usage=_estimate_usage(system, user, content)),
                            request, system, user)

    def materiality(self, request: dict, system: str, user: str) -> GenResult:
        import json

        from . import agents
        content = json.dumps(agents.mock_materiality(request))
        return self._cached(GenResult(content=content, model=self.model,
                                      usage=_estimate_usage(system, user, content)),
                            request, system, user)

    def consistency(self, request: dict, system: str, user: str) -> GenResult:
        import json

        from . import agents
        content = json.dumps(agents.mock_consistency(request))
        return self._cached(GenResult(content=content, model=self.model,
                                      usage=_estimate_usage(system, user, content)),
                            request, system, user)

    def reconcile(self, request: dict, system: str, user: str) -> GenResult:
        import json

        from . import agents
        content = json.dumps(agents.mock_reconcile(request))
        return self._cached(GenResult(content=content, model=self.model,
                                      usage=_estimate_usage(system, user, content)),
                            request, system, user)

    def deviations(self, request: dict, system: str, user: str) -> GenResult:
        import json

        from . import agents
        content = json.dumps(agents.mock_deviations(request))
        return self._cached(GenResult(content=content, model=self.model,
                                      usage=_estimate_usage(system, user, content)),
                            request, system, user)

    def rac_criteria(self, request: dict, system: str, user: str) -> GenResult:
        import json

        from . import agents
        content = json.dumps(agents.mock_extract_rac(request))
        return self._cached(GenResult(content=content, model=self.model,
                                      usage=_estimate_usage(system, user, content)),
                            request, system, user)

    def read_part(self, request: dict, system: str, user: str) -> GenResult:
        import json

        from . import agents
        content = json.dumps(agents.mock_read_part(request))
        return self._cached(GenResult(content=content, model=self.model,
                                      usage=_estimate_usage(system, user, content)),
                            request, system, user)

    def read_terms(self, request: dict, system: str, user: str) -> GenResult:
        import json

        from . import agents
        content = json.dumps(agents.mock_read_terms(request))
        return GenResult(content=content, model=self.model,
                         usage=_estimate_usage(system, user, content))

    # the knowledge base's two steps (ADR-0048)
    def knowledge_notes(self, request: dict, system: str, user: str) -> GenResult:
        import json

        from . import knowledge
        content = json.dumps(knowledge.mock_notes(request))
        return GenResult(content=content, model=self.model,
                         usage=_estimate_usage(system, user, content))

    def knowledge_merge(self, request: dict, system: str, user: str) -> GenResult:
        import json

        from . import knowledge
        content = json.dumps({"text": knowledge.mock_merge(request)})
        return GenResult(content=content, model=self.model,
                         usage=_estimate_usage(system, user, content))

    def knowledge_edit_notes(self, request: dict, system: str, user: str) -> GenResult:
        import json

        from . import knowledge
        content = json.dumps(knowledge.mock_edit_notes(request))
        return GenResult(content=content, model=self.model,
                         usage=_estimate_usage(system, user, content))


# ----------------------------------------------------------------- anthropic

# Models where sampling params (temperature/top_p/top_k) are rejected by the API.
_NO_SAMPLING_PREFIXES = ("claude-opus-4-7", "claude-opus-4-8", "claude-fable",
                         "claude-mythos", "claude-sonnet-5")


def _counted(value: object) -> bool:
    # bool is an int, and `true` is not a token count
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# What the prompt cache served and what it stored, which a Messages reply counts
# apart from `input_tokens` (ADR-0048).
_CACHE_COUNTS = ("cache_read_input_tokens", "cache_creation_input_tokens")


def _message_parts(response) -> tuple[str, dict] | None:
    """`(text, usage)` from a Messages reply, or None when it does not have the
    shape of one. The SDK hands back whatever a 200's body held, an HTML page as
    a str and a JSON list as a list, and what the body left out comes back as
    None or not at all, so every part is read with `getattr` and checked by type
    before the success path relies on it.

    The reply's `input_tokens` is only the part of the prompt the cache did not
    serve, so the two cache counts are added to it: otherwise a memo whose block
    came from the cache would seem to read a fraction of its prompt. They also
    travel in the usage under their own names, for `_call` to take out."""
    stop = getattr(response, "stop_reason", None)
    blocks = getattr(response, "content", None)
    usage = getattr(response, "usage", None)
    counts = (getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None))
    if not isinstance(stop, str) or not isinstance(blocks, list) or not all(map(_counted, counts)):
        return None
    text: list[str] = []
    for block in blocks:
        kind = getattr(block, "type", None)
        if not isinstance(kind, str):
            return None
        if kind == "text":
            part = getattr(block, "text", None)
            if not isinstance(part, str):
                return None
            text.append(part)
    cached = [getattr(usage, name, None) for name in _CACHE_COUNTS]
    cached = [value if _counted(value) and value > 0 else 0 for value in cached]
    return "".join(text), {"input_tokens": counts[0] + sum(cached), "output_tokens": counts[1],
                           "method": "provider", **dict(zip(_CACHE_COUNTS, cached))}


class AnthropicProvider:
    offline = False

    name = "anthropic"

    # Sends a PDF as the file itself (D-25); genai stops when the endpoint
    # refuses one, until the provider is built again.
    takes_files = True
    files_refused = False

    def __init__(self, settings: Settings):
        import anthropic  # optional dependency: pip install "cam-platform[anthropic]"

        self._anthropic = anthropic
        self.settings = settings
        self.policy = reliability.Policy.from_settings(settings)
        # The SDK's own retries are OFF: retrying is reliability.call's job, and
        # two retry loops stacked would multiply attempts past the deadline. Its
        # timeout is set phase by phase, as every attempt's is (ADR-0043).
        # Credentials from env / vault (NFR-06).
        # Redirects are never followed (the SDK's own client follows them by default): a redirect could carry a
        # request past the model egress list.
        self.client = anthropic.Anthropic(max_retries=0,
                                          timeout=self._timeout(settings.genai_timeout_seconds),
                                          http_client=httpx.Client(follow_redirects=False))
        # model -> {"context_window_tokens", "max_output_tokens"}, as the models
        # endpoint reports them; filled by `model_limits` (the config route)
        self._limits: dict[str, dict] = {}

    def _timeout(self, seconds: float, stall: float | None = None):
        """One attempt's timeouts. `stall` is the longest wait between two
        chunks of a streamed reply: the read timeout, which on a stream is
        measured between reads, not over the whole reply (D-23)."""
        phases = reliability.phase_timeouts(seconds)
        if stall is not None:
            phases["read"] = max(1.0, min(float(stall), seconds))
        return self._anthropic.Timeout(**phases)

    def model_limits(self, model: str | None = None) -> dict:
        """The model's own context window and longest reply, from the models
        endpoint, read once per model in this process. Empty when the endpoint
        does not say (an older SDK, a gateway without it, an outage): the
        caller then uses its fallbacks."""
        model = model or self.settings.genai_model
        if model in self._limits:
            return self._limits[model]
        found: dict = {}
        try:
            info = self.client.models.retrieve(model, timeout=self._timeout(10.0))
            for key, attr in (("context_window_tokens", "max_input_tokens"),
                              ("max_output_tokens", "max_tokens")):
                value = getattr(info, attr, None)
                if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                    found[key] = value
        except Exception:  # noqa: BLE001 - any failure means "not reported"
            return {}
        self._limits[model] = found
        return found

    def _max_tokens(self, model: str, overrides: dict) -> int:
        """The reply's ceiling: a prompt's own choice when it makes one, else the
        model's own maximum (D-23). No platform cap applies."""
        chosen = overrides.get("max_tokens")
        if chosen:
            return int(chosen)
        return int((self._limits.get(model) or {}).get("max_output_tokens")
                   or FALLBACK_MAX_OUTPUT_TOKENS)

    def _attempt(self, kwargs: dict, timeout: float) -> tuple[str, dict, object, str | None]:
        """One request: `(content, usage, reported_model, request_id)`, or an
        UpstreamFailure. The SDK's exceptions are read with `getattr` alone, so
        the locked 0.x SDK and the 1.x in the venv both work, and their message,
        which quotes the provider, is never read at all."""
        try:
            # Streamed (D-23): the SDK requires it for long replies, and a stream
            # that stops sending is caught by the read timeout between chunks
            # rather than by a wait as long as the whole reply.
            end = reliability.monotonic() + timeout
            with self.client.messages.stream(
                    **kwargs, timeout=self._timeout(timeout,
                                                    stall=self.settings.genai_timeout_seconds)
            ) as stream:
                for _event in stream:
                    if reliability.monotonic() > end:
                        raise UpstreamFailure("timeout")
                response = stream.get_final_message()
                stream_request_id = reliability.safe_ids(
                    getattr(stream, "request_id", None),
                    getattr(getattr(stream, "response", None), "headers", {}).get("request-id"))
        except self._anthropic.APIStatusError as exc:
            headers = getattr(getattr(exc, "response", None), "headers", None)
            status, body = getattr(exc, "status_code", None), getattr(exc, "body", None)
            raise UpstreamFailure(
                "status", status=status,
                code=(reliability.PROMPT_TOO_LONG if reliability.too_long(status, body)
                      else reliability.error_code(body)),
                request_id=reliability.safe_ids(
                    getattr(exc, "request_id", None),
                    headers.get("request-id") if headers is not None else None),
                headers=headers) from None
        except self._anthropic.APIConnectionError as exc:
            timed_out = isinstance(exc, getattr(self._anthropic, "APITimeoutError", ()))
            raise UpstreamFailure("timeout" if timed_out else "connection") from None
        except UpstreamFailure:
            raise
        except Exception:  # noqa: BLE001
            # a 200 the SDK could not read as a stream of a message (a body that
            # is not one, a stream that ended without its message). It would
            # read the same the next time, so it is never retried, and the
            # exception is not read: its text quotes the body
            raise UpstreamFailure("unreadable", status=200) from None
        request_id = stream_request_id or self._request_id(response)
        stop = getattr(response, "stop_reason", None)
        if stop == "refusal":
            raise UpstreamFailure("refusal", status=200, code="refusal", request_id=request_id)
        if stop in CUT_OFF_STOPS:
            # the reply stopped at a length limit: never passed on as complete
            raise UpstreamFailure("cut_off", status=200, code=stop, request_id=request_id)
        parts = _message_parts(response)
        if parts is None:
            raise UpstreamFailure("unreadable", status=200, request_id=request_id)
        content, usage = parts
        return content, usage, getattr(response, "model", None), request_id

    @staticmethod
    def _request_id(response) -> str | None:
        return reliability.safe_ids(getattr(response, "_request_id", None),
                                    getattr(response, "id", None))

    def _call(self, request: dict, system: str, user: str,
              policy: reliability.Policy | None = None) -> GenResult:
        overrides = request.get("model_overrides") or {}
        model = overrides.get("model") or self.settings.genai_model
        max_tokens = self._max_tokens(model, overrides)

        kwargs: dict = {}
        temperature = overrides.get("temperature")
        if temperature is not None and not model.startswith(_NO_SAMPLING_PREFIXES):
            kwargs["temperature"] = temperature

        request_kwargs = {"model": model, "max_tokens": max_tokens,
                          "system": self._system(request, system),
                          "messages": [{"role": "user", "content": self._content(user)}],
                          **kwargs}
        (content, usage, reported, request_id), attempts = reliability.call(
            lambda timeout: self._attempt(request_kwargs, timeout),
            policy or _read_policy(self.policy),
            requested_model=model)
        # the result's usage keeps its three keys; the cache counts go on the record
        cache_read, cache_creation = (usage.pop(name, None) for name in _CACHE_COUNTS)
        # the endpoint's own name for the model only when it is a name: the result's
        # model is what the trace, the run's model identity and a log line carry
        reported = safe_id(reported)
        return GenResult(content=content, model=reported or model, usage=usage,
                         call=reliability.call_record(attempts, request_id=request_id,
                                                      reported_model=reported,
                                                      requested_model=model,
                                                      cache_read_input_tokens=cache_read,
                                                      cache_creation_input_tokens=cache_creation))

    @staticmethod
    def _system(request: dict, system: str) -> str | list[dict]:
        """`system` as it is, or, when it starts with the memo's knowledge block,
        two text blocks: the block, marked for the prompt cache, then the rest.

        A cache marker caches everything up to it. Tools would come before the
        system, and no call here sends any, so what is cached is the block, and
        it is byte for byte the same on every call for the memo (ADR-0048)."""
        prefix, rest = assembly.split_knowledge(system, request.get("knowledge_block") or "")
        if not prefix:
            return system
        blocks = [{"type": "text", "text": prefix, "cache_control": {"type": "ephemeral"}}]
        if rest.strip():
            blocks.append({"type": "text", "text": rest})
        return blocks

    @staticmethod
    def _content(user: str) -> str | list[dict]:
        """`user` as it is, or, when it marks cache points (assembly.CachedPrompt),
        text blocks cut there, each but the last marked for the prompt cache: the
        section's documents block on a memo call, the end of the part on a reading
        call (D-19, A6). With the knowledge block's marker that is at most three,
        within the provider's four. A PDF sent as the file is a `document`
        block, in base64, where its placeholder is (D-25)."""
        if not getattr(user, "cache_cuts", ()) and not getattr(user, "attachments", ()):
            return str(user)
        blocks: list[dict] = []
        for kind, value, cached in assembly.prompt_pieces(user, max_cuts=3):
            if kind == "file":
                block = {"type": "document",
                         "source": {"type": "base64", "media_type": value.media_type,
                                    "data": value.data}}
            else:
                block = {"type": "text", "text": value}
            if cached:
                block["cache_control"] = {"type": "ephemeral"}
            blocks.append(block)
        return blocks

    def generate(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def read_part(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user, policy=_read_policy(self.policy))

    def edit(self, request: dict, system: str, user: str) -> GenResult:
        result = self._call(request, system, user)
        result.rationale = "Revision proposed by the model per the analyst's instruction."
        return result

    def classify(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def map_headings(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def extract(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def materiality(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def consistency(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def reconcile(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def deviations(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def rac_criteria(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def read_terms(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def knowledge_notes(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def knowledge_merge(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def knowledge_edit_notes(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)


# ------------------------------------------------------- openai-compatible

def _cached_prompt_tokens(usage: object) -> object:
    """The part of the prompt the endpoint's own cache served, or None:
    `prompt_tokens_details.cached_tokens` (OpenAI, Azure, vLLM), else the
    `cache_read_input_tokens` a gateway in front of Anthropic passes on, else
    `prompt_cache_hit_tokens`. Such endpoints cache a repeated leading run of
    tokens by themselves, and their `prompt_tokens` already includes what the
    cache served, so the input count is left as it is (ADR-0048)."""
    if not isinstance(usage, dict):
        return None
    details = usage.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    for name in ("cache_read_input_tokens", "prompt_cache_hit_tokens"):
        if cached is None:
            cached = usage.get(name)
    return cached


def _written_prompt_tokens(usage: object) -> object:
    """The prompt tokens the endpoint's cache stored, where it says (a gateway in
    front of Anthropic passes `cache_creation_input_tokens` on), or None."""
    return usage.get("cache_creation_input_tokens") if isinstance(usage, dict) else None


def _user_content(user: str) -> str | list[dict]:
    """The user message's content: the prompt as it is, or, when it carries a
    PDF sent as the file (D-25), text parts with a `file` part where each file
    goes, the form OpenAI's chat completions takes a PDF in. The file is named
    `document-<n>.pdf`, never by its uploaded name; the fence line before it
    says what it is."""
    if not getattr(user, "attachments", ()):
        return str(user)
    parts: list[dict] = []
    for kind, value, _cached in assembly.prompt_pieces(user, max_cuts=0):
        if kind == "file":
            parts.append({"type": "file", "file": {
                "filename": value.filename,
                "file_data": f"data:{value.media_type};base64,{value.data}"}})
        else:
            parts.append({"type": "text", "text": value})
    return parts


def _usage_estimate(system: str, user: str, content: str) -> dict:
    """`_estimate_usage`, with each file sent as the PDF counted at what the
    plan counted it as (D-25): its text is not in the prompt's text."""
    usage = _estimate_usage(system, user, content)
    files = sum(a.file.est_tokens for a in getattr(user, "attachments", ()) or ())
    if files:
        usage = {**usage, "input_tokens": usage["input_tokens"] + files}
    return usage


class OpenAICompatibleProvider:
    """A user-supplied, OpenAI-compatible chat-completions endpoint.

    One HTTP path serves every role; the pre-assembled ``system`` and ``user``
    strings are sent verbatim as chat messages (the provider never re-assembles
    prompts). The API key is read from the env var named by
    ``settings.genai_api_key_env`` and held only on the HTTP client's headers —
    it is never stored on Settings and never logged (NFR-06). Upstream failures
    map to the same 502 envelope the Anthropic path uses.
    """
    offline = False


    name = "openai"

    # Sends a PDF as a `file` part (D-25), which OpenAI's own API takes and a
    # gateway may pass on; genai stops when the endpoint refuses one.
    takes_files = True
    files_refused = False

    # Where the endpoint names its request id, in order of preference; the
    # body's own `id` stands in when none of them is sent.
    _REQUEST_ID_HEADERS = ("x-request-id",)

    def __init__(self, settings: Settings):
        if not settings.genai_base_url:
            raise ApiError(500, "genai_misconfigured",
                           "CAM_GENAI_BASE_URL must be set when CAM_LLM_PROVIDER=openai")
        self.settings = settings
        self.policy = reliability.Policy.from_settings(settings)
        self._url = settings.genai_base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        key = os.environ.get(settings.genai_api_key_env, "")
        if key:
            scheme = (settings.genai_auth_scheme or "").strip()
            headers["Authorization"] = f"{scheme} {key}".strip()
        # kept for the process lifetime (provider is a get_provider() singleton)
        self.client = httpx.Client(timeout=settings.genai_timeout_seconds, headers=headers,
                                   follow_redirects=False)

    def _failure_reason(self, status: int, code: str | None) -> str:
        # how an error status is classified; Azure reads one of them as a refusal
        return "status"

    def model_limits(self, model: str | None = None) -> dict:
        """The model's context window where the server reports it: vLLM names it
        `max_model_len` on GET /models. Empty when it does not (D-23)."""
        model = model or self.settings.genai_model
        cache = self.__dict__.setdefault("_limits", {})
        if model in cache:
            return cache[model]
        found: dict = {}
        try:
            resp = self.client.get(self._url.rsplit("/chat/completions", 1)[0] + "/models",
                                   timeout=10.0)
            rows = (resp.json() or {}).get("data") if resp.status_code < 400 else None
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, dict) and row.get("id") == model:
                    for key in ("max_model_len", "context_length", "context_window"):
                        value = row.get(key)
                        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                            found["context_window_tokens"] = value
                            break
        except Exception:  # noqa: BLE001 - any failure means "not reported"
            return {}
        cache[model] = found
        return found

    def _attempt(self, body: dict, timeout: float) -> tuple[dict, str, str | None]:
        """One POST: `(data, content, request_id)`, or an UpstreamFailure. The
        timeout is set on the call rather than the client, so a test's
        replacement client is held to it as well."""
        try:
            resp = self.client.post(self._url, json=body,
                                    timeout=httpx.Timeout(**reliability.phase_timeouts(timeout)))
        except httpx.TimeoutException:
            raise UpstreamFailure("timeout") from None
        except httpx.HTTPError:
            # carries no request/response detail (NFR-06)
            raise UpstreamFailure("connection") from None

        request_id = reliability.safe_ids(*(resp.headers.get(h) for h in self._REQUEST_ID_HEADERS))
        if resp.status_code >= 400:
            body = _json_or_none(resp)
            code = (reliability.PROMPT_TOO_LONG if reliability.too_long(resp.status_code, body)
                    else reliability.error_code(body))
            raise UpstreamFailure(self._failure_reason(resp.status_code, code),
                                  status=resp.status_code, code=code, request_id=request_id,
                                  headers=resp.headers)
        try:
            data = resp.json()
            choice = (data.get("choices") or [{}])[0]
            message = choice.get("message") or {}
            content = message.get("content") or ""
            finish = choice.get("finish_reason")
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            # AttributeError: a 200 body that is a JSON array/scalar, not an object
            raise UpstreamFailure("unreadable", status=resp.status_code,
                                  request_id=request_id) from None

        if isinstance(content, list):  # some gateways return content as parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))

        request_id = request_id or reliability.safe_ids(data.get("id"))
        if finish == "content_filter":
            raise UpstreamFailure("refusal", status=resp.status_code, code="content_filter",
                                  request_id=request_id)
        if finish in CUT_OFF_STOPS:
            # the reply stopped at a length limit: never passed on as complete
            raise UpstreamFailure("cut_off", status=resp.status_code, code=finish,
                                  request_id=request_id)
        return data, content, request_id

    def _call(self, request: dict, system: str, user: str,
              policy: reliability.Policy | None = None) -> GenResult:
        overrides = request.get("model_overrides") or {}
        model = overrides.get("model") or self.settings.genai_model
        # no platform ceiling (D-23): only a prompt that sets its own sends one
        max_tokens = overrides.get("max_tokens")
        temperature = overrides.get("temperature")
        if temperature is None:
            temperature = self.settings.genai_temperature

        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": str(system)},
                {"role": "user", "content": _user_content(user)},
            ],
        }
        # No ceiling unless a prompt or the operator chose one (D-23): left out,
        # the server lets the reply run to the model's own maximum.
        if max_tokens:
            body["max_tokens"] = max_tokens
        # Some models (e.g. Claude opus-4-x behind an OpenAI-compatible gateway)
        # reject sampling params — mirror the Anthropic path and omit them there.
        if temperature is not None and not model.startswith(_NO_SAMPLING_PREFIXES):
            body["temperature"] = temperature
        (data, content, request_id), attempts = reliability.call(
            lambda timeout: self._attempt(body, timeout),
            policy or _read_policy(self.policy),
            requested_model=model)

        # usage is best-effort: default to an estimate, override only with clean
        # numeric counts (a non-dict or non-numeric usage must not 500 the call).
        usage = _usage_estimate(system, user, content)
        usage_raw = data.get("usage")
        if isinstance(usage_raw, dict):
            try:
                inp = int(usage_raw.get("prompt_tokens") or 0)
                out = int(usage_raw.get("completion_tokens") or 0)
                if inp or out:
                    usage = {"input_tokens": inp, "output_tokens": out,
                             "method": "provider"}
            except (TypeError, ValueError):
                pass
        # the body's model only when it is a name, or else the one asked for: the
        # result's model is what the trace, the run's model identity and a log
        # line carry, and a sentence there would be quoted on
        model_id = safe_id(data.get("model"))
        return GenResult(content=content, model=model_id or model, usage=usage,
                         call=reliability.call_record(
                             attempts, request_id=request_id, reported_model=model_id,
                             requested_model=model,
                             cache_read_input_tokens=_cached_prompt_tokens(usage_raw),
                             cache_creation_input_tokens=_written_prompt_tokens(usage_raw)))

    def generate(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def read_part(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user, policy=_read_policy(self.policy))

    def edit(self, request: dict, system: str, user: str) -> GenResult:
        result = self._call(request, system, user)
        result.rationale = "Revision proposed by the model per the analyst's instruction."
        return result

    def classify(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def map_headings(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def extract(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def materiality(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def consistency(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def reconcile(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def deviations(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def rac_criteria(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def read_terms(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def knowledge_notes(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def knowledge_merge(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)

    def knowledge_edit_notes(self, request: dict, system: str, user: str) -> GenResult:
        return self._call(request, system, user)


# ------------------------------------------------------------- azure openai

class AzureOpenAIProvider(OpenAICompatibleProvider):
    """Azure OpenAI chat completions. Differs from the generic OpenAI-compatible
    path in three ways: the URL is deployment-scoped with an ``api-version``
    query param, auth is the ``api-key`` header (not Bearer), and o-series
    *reasoning* deployments use ``max_completion_tokens`` and reject sampling
    params. The chat deployment name is taken from ``genai_model``. The key is
    read from the env var named by ``azure_openai_api_key_env`` and never
    stored/logged (NFR-06). Role methods + response parsing are inherited.
    """

    name = "azure"

    _REQUEST_ID_HEADERS = ("apim-request-id", "x-request-id", "x-ms-request-id")

    def __init__(self, settings: Settings):
        if not settings.azure_openai_endpoint:
            raise ApiError(500, "genai_misconfigured",
                           "CAM_AZURE_OPENAI_ENDPOINT must be set when CAM_LLM_PROVIDER=azure")
        if not settings.genai_model:
            raise ApiError(500, "genai_misconfigured",
                           "CAM_GENAI_MODEL (the chat deployment name) must be set for azure")
        self.settings = settings
        self.policy = reliability.Policy.from_settings(settings)
        base = settings.azure_openai_endpoint.rstrip("/")
        self._url = (f"{base}/openai/deployments/{settings.genai_model}"
                     f"/chat/completions?api-version={settings.azure_openai_api_version}")
        headers = {"Content-Type": "application/json"}
        key = os.environ.get(settings.azure_openai_api_key_env, "")
        if key:
            headers["api-key"] = key
        self.client = httpx.Client(timeout=settings.genai_timeout_seconds, headers=headers,
                                   follow_redirects=False)

    def model_limits(self, model: str | None = None) -> dict:
        # Azure's chat endpoint does not report a deployment's window (D-23)
        return {}

    def _failure_reason(self, status: int, code: str | None) -> str:
        # Azure's content filter refuses a prompt with a 400 rather than a
        # finish reason. It is the model's answer, not an outage: a refusal.
        return "refusal" if status == 400 and code == "content_filter" else "status"

    def _call(self, request: dict, system: str, user: str,
              policy: reliability.Policy | None = None) -> GenResult:
        overrides = request.get("model_overrides") or {}
        # no platform ceiling (D-23): only a prompt that sets its own sends one
        max_tokens = overrides.get("max_tokens")
        # The deployment (model) is encoded in the URL, not the body.
        body: dict = {"messages": [{"role": "system", "content": str(system)},
                                   {"role": "user", "content": _user_content(user)}]}
        if self.settings.azure_openai_reasoning:
            # o-series reasoning deployments: token budget is max_completion_tokens
            # and sampling params (temperature) are rejected. Left out unless
            # chosen (D-23): the deployment's own maximum applies.
            if max_tokens:
                body["max_completion_tokens"] = max_tokens
        else:
            if max_tokens:
                body["max_tokens"] = max_tokens
            temperature = overrides.get("temperature")
            if temperature is None:
                temperature = self.settings.genai_temperature
            if temperature is not None:
                body["temperature"] = temperature
        deployment = self.settings.genai_model
        (data, content, request_id), attempts = reliability.call(
            lambda timeout: self._attempt(body, timeout),
            policy or _read_policy(self.policy),
            requested_model=deployment)
        usage = _usage_estimate(system, user, content)
        usage_raw = data.get("usage")
        if isinstance(usage_raw, dict):
            try:
                inp = int(usage_raw.get("prompt_tokens") or 0)
                out = int(usage_raw.get("completion_tokens") or 0)
                if inp or out:
                    usage = {"input_tokens": inp, "output_tokens": out,
                             "method": "provider"}
            except (TypeError, ValueError):
                pass
        # The deployment stays the model of record, so run.model_identity does not
        # move; the model Azure says served it is reported beside it.
        reported = data.get("model") if isinstance(data.get("model"), str) else None
        return GenResult(content=content, model=deployment, usage=usage,
                         call=reliability.call_record(
                             attempts, request_id=request_id, reported_model=reported,
                             requested_model=deployment,
                             cache_read_input_tokens=_cached_prompt_tokens(usage_raw),
                             cache_creation_input_tokens=_written_prompt_tokens(usage_raw)))


def make_provider(settings: Settings):
    # The model egress list, judged FIRST (CPS U4 lane f): before any class is built or any SDK is imported. A
    # refused provider raises model_egress_refused; it never falls back to the offline mock.
    if settings.llm_provider in ("anthropic", "azure", "openai"):
        llm_egress.require_listed(settings, "chat")
    if settings.llm_provider == "anthropic":
        return AnthropicProvider(settings)
    if settings.llm_provider == "azure":
        return AzureOpenAIProvider(settings)
    if settings.llm_provider == "openai":
        return OpenAICompatibleProvider(settings)
    return MockProvider(settings)


# ============================================================ embeddings
# Embeddings serve the hybrid passage ranking (ADR-0049): a document goes to the
# model whole or is read in full in parts, and the ranking only picks which
# pages of a long one are sent in full. A dedicated abstraction —
# NOT a fourth role on the chat providers — because the embed contract is
# texts -> vectors (not the request/system/user -> GenResult of chat), and
# Anthropic has no embeddings endpoint, so the embed backend must be selectable
# independently of the chat provider.

import math

_EMBED_TOKEN = re.compile(r"[^a-z0-9]+")


def _l2_normalise(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return vec
    return [v / norm for v in vec]


class MockEmbedder:
    """Deterministic, offline embedder used for dev, tests and demos.

    Each text is tokenised the same way the mock classifier is, every token is
    hashed (stable ``hashlib`` digest — NOT the salted builtin ``hash``) into a
    fixed-dimension bag-of-words vector, and the vector is L2-normalised so
    cosine similarity is meaningful. Keyword-overlapping passages therefore rank
    together — enough for retrieval to work end-to-end without a network.
    """

    name = "mock"

    def __init__(self, settings: Settings):
        self.model = "mock-embed-v1"
        self.dim = max(16, int(settings.genai_embed_dim or 256))

    def _one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for tok in _EMBED_TOKEN.split((text or "").lower()):
            if len(tok) <= 2:
                continue
            idx = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16) % self.dim
            vec[idx] += 1.0
        return _l2_normalise(vec)

    def embed(self, texts: list[str]) -> EmbedResult:
        vectors = [self._one(t) for t in texts]
        chars = sum(len(t or "") for t in texts)
        return EmbedResult(vectors=vectors, model=self.model, dim=self.dim,
                           usage={"input_tokens": chars // 4, "output_tokens": 0})


class OpenAIEmbedder:
    """OpenAI-compatible embeddings endpoint (POST ``<base_url>/embeddings``).

    Reuses the chat provider's URL/auth convention: ``genai_embed_base_url`` (or
    ``genai_base_url``) already carries the version prefix (e.g. ``/v1``) and
    ``/embeddings`` is appended. The API key is read from the env var named by
    ``genai_embed_api_key_env`` and held only on the HTTP client's headers —
    never stored on Settings, never logged (NFR-06). Inputs are sub-batched to
    stay within provider request limits; failures map to the 502 envelope.
    """

    name = "openai"
    _BATCH = 96
    # the body of an embeddings reply carries no id, so the headers are its source
    _REQUEST_ID_HEADERS = ("x-request-id",)

    def __init__(self, settings: Settings):
        base = (settings.genai_embed_base_url or settings.genai_base_url or "").rstrip("/")
        if not base:
            raise ApiError(500, "genai_misconfigured",
                           "CAM_GENAI_EMBED_BASE_URL (or CAM_GENAI_BASE_URL) must be set "
                           "when CAM_GENAI_EMBED_PROVIDER=openai")
        if not settings.genai_embed_model:
            raise ApiError(500, "genai_misconfigured",
                           "CAM_GENAI_EMBED_MODEL must be set when CAM_GENAI_EMBED_PROVIDER=openai")
        self.settings = settings
        self.policy = reliability.Policy.from_settings(settings)
        self.model = settings.genai_embed_model
        self._url = base + "/embeddings"
        headers = {"Content-Type": "application/json"}
        key = os.environ.get(settings.genai_embed_api_key_env, "")
        if key:
            scheme = (settings.genai_auth_scheme or "").strip()
            headers["Authorization"] = f"{scheme} {key}".strip()
        self.client = httpx.Client(timeout=settings.genai_timeout_seconds, headers=headers,
                                   follow_redirects=False)

    def _attempt(self, texts: list[str], timeout: float) -> tuple:
        """One POST for one batch: `(vectors, tokens, request_id, reported_model)`,
        or an UpstreamFailure."""
        try:
            resp = self.client.post(self._url, json={"model": self.model, "input": texts},
                                    timeout=httpx.Timeout(**reliability.phase_timeouts(timeout)))
        except httpx.TimeoutException:
            raise UpstreamFailure("timeout") from None
        except httpx.HTTPError:
            # carries no request/response detail (NFR-06)
            raise UpstreamFailure("connection") from None
        request_id = reliability.safe_ids(*(resp.headers.get(h) for h in self._REQUEST_ID_HEADERS))
        if resp.status_code >= 400:
            raise UpstreamFailure("status", status=resp.status_code,
                                  code=reliability.error_code(_json_or_none(resp)),
                                  request_id=request_id, headers=resp.headers)
        try:
            data = resp.json()
            rows = sorted(data["data"], key=lambda d: d.get("index", 0))
            vectors = [[float(x) for x in row["embedding"]] for row in rows]
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            raise UpstreamFailure("unreadable", status=resp.status_code,
                                  request_id=request_id) from None
        if len(vectors) != len(texts):
            raise UpstreamFailure("mismatch", status=resp.status_code, request_id=request_id)
        usage_raw = data.get("usage") if isinstance(data, dict) else None
        toks = 0
        if isinstance(usage_raw, dict):
            try:
                toks = int(usage_raw.get("prompt_tokens") or usage_raw.get("total_tokens") or 0)
            except (TypeError, ValueError):
                toks = 0
        reported = data.get("model") if isinstance(data, dict) else None
        return vectors, toks, request_id, reported if isinstance(reported, str) else None

    def _call_batch(self, texts: list[str], deadline: float | None = None,
                    earlier_attempts: int = 0) -> tuple:
        """One batch, retried under `deadline`: `(vectors, tokens, attempts,
        request_id, reported_model)`. `earlier_attempts` is what the batches
        before it made, so a later batch starts only with room for an attempt."""
        (vectors, toks, request_id, reported), attempts = reliability.call(
            lambda timeout: self._attempt(texts, timeout), self.policy, endpoint="embedding",
            requested_model=self.model, deadline=deadline, earlier_attempts=earlier_attempts)
        return vectors, toks, attempts, request_id, reported

    def embed(self, texts: list[str]) -> EmbedResult:
        # ONE deadline for every batch: a document of many batches must not spend
        # a fresh budget on each of them. No batch after the first starts without
        # room for the shortest attempt; the call is then a timeout that counts
        # every attempt made so far, never a bill that cannot be answered
        deadline = reliability.request_deadline(self.policy)
        vectors: list[list[float]] = []
        tokens = attempts = 0
        request_id = reported = None
        for start in range(0, len(texts), self._BATCH):
            batch = texts[start:start + self._BATCH]
            vecs, toks, tries, batch_id, batch_model = self._call_batch(batch, deadline,
                                                                        attempts)
            vectors.extend(vecs)
            tokens += toks
            attempts += tries
            request_id = batch_id or request_id
            reported = batch_model or reported
        dim = len(vectors[0]) if vectors else 0
        if tokens == 0:
            tokens = sum(len(t or "") for t in texts) // 4
        call = (reliability.call_record(attempts, request_id=request_id,
                                        reported_model=reported, requested_model=self.model)
                if attempts else None)
        return EmbedResult(vectors=vectors, model=self.model, dim=dim,
                           usage={"input_tokens": tokens, "output_tokens": 0}, call=call)


class AzureOpenAIEmbedder(OpenAIEmbedder):
    """Azure OpenAI embeddings — deployment-scoped URL + api-version + api-key
    header. The embedding deployment name is taken from ``genai_embed_model``.
    Batching and response parsing are inherited from OpenAIEmbedder.
    """

    name = "azure"

    _REQUEST_ID_HEADERS = ("apim-request-id", "x-request-id", "x-ms-request-id")

    def __init__(self, settings: Settings):
        if not settings.azure_openai_endpoint:
            raise ApiError(500, "genai_misconfigured",
                           "CAM_AZURE_OPENAI_ENDPOINT must be set when "
                           "CAM_GENAI_EMBED_PROVIDER=azure")
        if not settings.genai_embed_model:
            raise ApiError(500, "genai_misconfigured",
                           "CAM_GENAI_EMBED_MODEL (the embedding deployment name) must be "
                           "set when CAM_GENAI_EMBED_PROVIDER=azure")
        self.settings = settings
        self.policy = reliability.Policy.from_settings(settings)
        self.model = settings.genai_embed_model
        base = settings.azure_openai_endpoint.rstrip("/")
        self._url = (f"{base}/openai/deployments/{self.model}"
                     f"/embeddings?api-version={settings.azure_openai_api_version}")
        headers = {"Content-Type": "application/json"}
        key = os.environ.get(settings.azure_openai_api_key_env, "")
        if key:
            headers["api-key"] = key
        self.client = httpx.Client(timeout=settings.genai_timeout_seconds, headers=headers,
                                   follow_redirects=False)


def make_embedder(settings: Settings):
    # The model egress list, judged FIRST (CPS U4 lane f), as for the chat provider.
    if settings.genai_embed_provider in ("azure", "openai"):
        llm_egress.require_listed(settings, "embed")
    if settings.genai_embed_provider == "azure":
        return AzureOpenAIEmbedder(settings)
    if settings.genai_embed_provider == "openai":
        return OpenAIEmbedder(settings)
    return MockEmbedder(settings)
