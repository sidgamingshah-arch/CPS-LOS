"""PDFs sent to the model as the file itself (D-25, ADR-0053), offline.

A PDF the plan sends whole goes to the model as the PDF file where the call's
budget has room for its pages' pictures. genai fetches it from the document
service through the gateway, pinned to its case and checked by its hash, and
sends it as a Claude `document` block or an OpenAI-compatible `file` part. The
extracted text stays with the request, so the figure checks read it as they
always did. A file that cannot be sent goes as its text, and the call's report
says why. No model is called and no real document is read: invented names,
generated PDFs and scripted transports only (D-6).
"""
from __future__ import annotations

import base64
import dataclasses
import hashlib
import io
import json

import httpx
import pytest
from fastapi.testclient import TestClient

import cam.services.genai.main as genai
import cam.services.orchestration.main as orch
from cam.common import grounding as G
from cam.common.config import Settings
from cam.common.errors import ApiError
from cam.services.document import main as doc_main
from cam.services.document import vaf
from cam.services.genai import assembly, document_objects, providers, reliability
from cam.services.genai.providers import GenResult
from cam.services.orchestration import resolver, worker
from tests.conftest import make_service_headers, make_user_headers
from tests.grounding_support import (FACTS, SECTION_SPECS, extraction_step, job_of, recorded,
                                     report, section, start_run, template)
from tests.test_genai import GEN_BODY
from tests.test_genai_reliability import _sdk_http, anthropic_provider, openai

__all__ = ["recorded"]

# The real read, kept before the shared fixture stands in for it in each test.
REAL_FETCH_EXTRACT = resolver.fetch_document_extract

# An invented PDF: the header a PDF starts with, and nothing of anyone's.
PDF_BYTES = b"%PDF-1.4\n% an invented test file for Example Fabrikam Holdings\n%%EOF\n"
PDF_SHA = hashlib.sha256(PDF_BYTES).hexdigest()
B64 = base64.standard_b64encode(PDF_BYTES).decode("ascii")
PAGE_TOKENS = 4784
MB = 1024 * 1024
ALLOWED = {"enabled": True, "page_tokens": PAGE_TOKENS, "max_pages": 100,
           "max_request_bytes": 20 * MB, "max_files": 20}


@pytest.fixture(autouse=True)
def _no_file_kept_between_tests():
    document_objects.clear_cache()
    yield
    document_objects.clear_cache()


class Taker:
    """A provider that takes files, with the window it reports."""

    takes_files = True
    files_refused = False

    def __init__(self, window: int | None = None):
        self.window = window

    def model_limits(self):
        return {"context_window_tokens": self.window} if self.window else {}


def _offered(doc_id: str = "doc-1", *, pages: int = 3, size: int = 1_000,
             text: str = "Revenue for the year was 4,210 crore.", est: int = 0,
             media_type: str = "application/pdf", **extra) -> dict:
    """A grounding document the plan offers as the file, as genai receives it."""
    return {"doctype_code": "annual_report", "label": f"annual_report:{doc_id}", "text": text,
            "reading": None,
            "file": {"doc_id": doc_id, "case_id": "case-1", "media_type": media_type,
                     "sha256": PDF_SHA, "pages": pages, "bytes": size, "est_tokens": est},
            **extra}


def _fetching(seen: list | None = None, data: str | None = B64):
    def fetch(ref, settings):
        if seen is not None:
            seen.append(ref["doc_id"])
        return data
    return fetch


def _file(*, pages: int = 2, est: int = 100, data: str = B64) -> assembly.FileData:
    return assembly.FileData(media_type="application/pdf", data=data, pages=pages,
                             est_tokens=est, filename="document-1.pdf")


def _upstream(status: int) -> ApiError:
    return reliability.to_api_error(
        reliability.UpstreamFailure("status", status=status, code="invalid_request_error"), 1)


# ============================================================ the plan's rule

def _items(*texts: str, kind: str = "document") -> list[G.Item]:
    return [G.Item(key=f"d{i}", kind=kind, label=f"doc {i}", doctype_code="annual_report",
                   text=t) for i, t in enumerate(texts, start=1)]


def _whole(items: list[G.Item], budget: int = 1_000_000) -> G.Plan:
    plan = G.plan_call(items, budget=budget, max_facts=10, query=G.Query(weights={}, words=()))
    assert {ip.mode for ip in plan.items} == {"whole"}
    return plan


def _choose(items, plan, offers, **kw):
    limits = dict(budget=1_000_000, page_tokens=PAGE_TOKENS, max_pages=100,
                  max_request_bytes=20 * MB, max_files=20)
    limits.update(kw)
    return G.choose_files(items, plan, offers, **limits)


def test_a_file_is_counted_as_its_text_and_its_pages_pictures():
    for n in (0, 1, 2, 3, 4, 1_000, 999_999):
        assert G.base64_len(n) == len(base64.b64encode(b"\0" * n))
    assert G.file_tokens(5, 3_000, PAGE_TOKENS) == 5 * PAGE_TOKENS + 1_000


def test_a_whole_pdf_is_chosen_where_the_budget_has_room_for_its_pictures():
    items = _items("Revenue was 4,210 crore. " * 40)
    text = len(items[0].text)
    pictures = 3 * PAGE_TOKENS * G.CHARS_PER_TOKEN
    offers = {"d1": {"pages": 3, "bytes": 50_000}}
    plan = _whole(items)
    assert _choose(items, plan, offers, budget=int(text + pictures)) == {
        "d1": G.file_tokens(3, text, PAGE_TOKENS)}
    # one character short of the pictures: the text goes, as it always did
    assert _choose(items, plan, offers, budget=int(text + pictures) - 1) == {}


def test_only_a_document_sent_whole_with_its_pages_and_size_known_is_chosen():
    items = _items("Revenue was 4,210 crore.", "Margin was 2.25%.", "Cash was 310 crore.")
    plan = _whole(items)
    # sent in parts or as passages: never the file
    parts = dataclasses.replace(plan, items=[dataclasses.replace(plan.items[0], mode="passages"),
                                             *plan.items[1:]])
    offers = {"d1": {"pages": 2, "bytes": 9_000}, "d2": {"pages": 0, "bytes": 9_000},
              "d3": {"pages": 2, "bytes": 0}}
    assert _choose(items, parts, offers) == {}
    assert set(_choose(items, plan, offers)) == {"d1"}
    # not a document at all
    rac = _items("Criterion one.", kind="rac")
    assert _choose(rac, _whole(rac), {"d1": {"pages": 1, "bytes": 10}}) == {}
    # `only`: a plan made again names only what the call sent
    both = {"d1": {"pages": 2, "bytes": 9_000}, "d3": {"pages": 1, "bytes": 9_000}}
    assert set(_choose(items, plan, both, only={"d3"})) == {"d3"}
    assert _choose(items, plan, both, only=set()) == {}


def test_files_stop_at_the_request_limits_in_the_items_order():
    items = _items("a" * 100, "b" * 100, "c" * 100)
    plan = _whole(items)
    offers = {k: {"pages": 3, "bytes": 1_000} for k in ("d1", "d2", "d3")}
    assert list(_choose(items, plan, offers, max_files=2)) == ["d1", "d2"]
    assert list(_choose(items, plan, offers, max_pages=7)) == ["d1", "d2"]
    # the pictures are paid for out of one budget, the first file first
    room = int(200 * 1 + 300 + 3 * PAGE_TOKENS * G.CHARS_PER_TOKEN * 2)
    assert list(_choose(items, plan, offers, budget=room)) == ["d1", "d2"]


def test_a_file_must_fit_the_request_with_the_text_it_replaces_taken_out():
    items = _items("x" * 10_000)
    plan = _whole(items)
    offers = {"d1": {"pages": 1, "bytes": 30_000}}
    exact = G.FILE_TEXT_BYTES_FIXED + G.base64_len(30_000)
    assert set(_choose(items, plan, offers, max_request_bytes=exact)) == {"d1"}
    assert _choose(items, plan, offers, max_request_bytes=exact - 1) == {}
    # the knowledge block is text the request carries beside its files
    assert _choose(items, plan, offers, max_request_bytes=exact, fixed_chars=10) == {}


# ======================================================== genai: what it sends

def test_the_switch_is_on_by_default_with_limits_every_endpoint_takes():
    s = Settings()
    assert s.document_objects_enabled is True
    assert (s.document_objects_max_request_mb, s.document_objects_max_pages,
            s.document_objects_max_files, s.document_objects_page_tokens) == (20, 100, 20, 4784)


def test_genai_tells_the_plan_its_limits_or_why_no_file_may_go():
    assert document_objects.status(Taker(), Settings()) == ALLOWED
    assert document_objects.status(Taker(), Settings(document_objects_enabled=False)) == {
        "enabled": False, "reason": "switched_off"}
    assert document_objects.status(providers.MockProvider(Settings()), Settings()) == {
        "enabled": False, "reason": "provider"}
    refused = Taker()
    refused.files_refused = True
    assert document_objects.status(refused, Settings()) == {"enabled": False,
                                                            "reason": "refused"}


def test_pages_follow_the_models_window():
    many = Settings(document_objects_max_pages=600)
    assert document_objects.max_pages(Taker(window=200_000), many) == 100
    assert document_objects.max_pages(Taker(window=1_000_000), many) == 600
    assert document_objects.max_pages(Taker(), many) == 600   # no window reported
    assert document_objects.max_pages(Taker(window=1_000_000),
                                      Settings(document_objects_max_pages=900)) == 600
    assert document_objects.max_pages(Taker(window=1_000_000),
                                      Settings(document_objects_max_pages=40)) == 40

    class Broken(Taker):
        def model_limits(self):
            raise RuntimeError("models endpoint unreachable")
    assert document_objects.max_pages(Broken(), many) == 600


def test_an_offered_pdf_goes_as_the_file_under_a_neutral_name():
    docs = [_offered("doc-1", pages=3, size=1_000)]
    out = document_objects.prepare(docs, Taker(), Settings(), fetch=_fetching())
    assert (out.sent, out.pages, out.bytes, out.as_text) == (["doc-1"], 3, 1_000, {})
    file = out.docs[0]["_file"]
    assert isinstance(file, assembly.FileData)
    assert (file.media_type, file.data, file.pages, file.filename) == (
        "application/pdf", B64, 3, "document-1.pdf")
    # counted as its pages' pictures and its text when the plan gave no figure
    assert file.est_tokens == 3 * PAGE_TOKENS + int(len(docs[0]["text"]) / G.CHARS_PER_TOKEN)
    # the request's own documents are left as they came
    assert "_file" not in docs[0]
    assert out.report() == {"sent": ["doc-1"], "pages": 3, "bytes": 1_000}
    # the plan's own figure, when it sent one
    planned = document_objects.prepare([_offered(est=7)], Taker(), Settings(), fetch=_fetching())
    assert planned.docs[0]["_file"].est_tokens == 7


def test_a_call_with_no_file_offered_is_built_as_it_always_was():
    plain = {"doctype_code": "annual_report", "label": "AR", "text": "Revenue 4,210."}
    assert document_objects.prepare([plain], Taker(), Settings()) is None
    assert document_objects.prepare([{**plain, "file": None}], Taker(), Settings()) is None
    assert document_objects.prepare([], Taker(), Settings()) is None


def test_when_no_file_may_go_each_offered_one_goes_as_text_and_says_why():
    seen: list = []
    off = document_objects.prepare([_offered("d1"), _offered("d2")], Taker(),
                                   Settings(document_objects_enabled=False),
                                   fetch=_fetching(seen))
    assert off.sent == [] and off.as_text == {"d1": "switched_off", "d2": "switched_off"}
    assert seen == [] and all("_file" not in d for d in off.docs)
    mock = document_objects.prepare([_offered("d1")], providers.MockProvider(Settings()),
                                    Settings(), fetch=_fetching(seen))
    assert mock.as_text == {"d1": "provider"} and seen == []
    assert mock.report() == {"sent": [], "pages": 0, "bytes": 0,
                             "as_text": {"d1": "provider"}}


def test_a_file_that_cannot_go_whole_goes_as_its_text():
    docs = [_offered("sheet", media_type="application/vnd.ms-excel"),
            _offered("parts", reading={"mode": "passages", "kind": "passages"}),
            _offered("pageless", pages=0),
            _offered("gone")]
    seen: list = []
    out = document_objects.prepare(docs, Taker(), Settings(),
                                   fetch=lambda ref, s: (seen.append(ref["doc_id"]) or None))
    assert out.as_text == {"sheet": "not_pdf", "parts": "not_whole", "pageless": "no_pages",
                           "gone": "unavailable"}
    assert seen == ["gone"] and out.sent == []


def test_files_stop_at_the_request_limits_and_the_rest_go_as_text():
    fetch = _fetching()
    out = document_objects.prepare([_offered("d1"), _offered("d2"), _offered("d3")], Taker(),
                                   Settings(document_objects_max_files=2), fetch=fetch)
    assert out.sent == ["d1", "d2"] and out.as_text == {"d3": "limits"}
    assert [d.get("_file").filename for d in out.docs[:2]] == ["document-1.pdf",
                                                               "document-2.pdf"]
    out = document_objects.prepare([_offered("d1", pages=3), _offered("d2", pages=3),
                                    _offered("d3", pages=2)], Taker(),
                                   Settings(document_objects_max_pages=5), fetch=fetch)
    assert out.sent == ["d1", "d3"] and out.as_text == {"d2": "limits"} and out.pages == 5
    # Claude's 600 pages a request, whatever the setting says
    out = document_objects.prepare([_offered("d1", pages=601)], Taker(),
                                   Settings(document_objects_max_pages=900), fetch=fetch)
    assert out.as_text == {"d1": "limits"}
    # bytes, before the file is fetched: a file too large is never read
    seen: list = []
    out = document_objects.prepare([_offered("big", size=800_000), _offered("small")], Taker(),
                                   Settings(document_objects_max_request_mb=1),
                                   fetch=_fetching(seen))
    assert out.sent == ["small"] and out.as_text == {"big": "limits"} and seen == ["small"]
    # and after it: a file larger than the plan was told is held to the limit too
    out = document_objects.prepare([_offered("d1", size=10)], Taker(),
                                   Settings(document_objects_max_request_mb=1),
                                   fetch=_fetching(data="A" * (2 * MB)))
    assert out.sent == [] and out.as_text == {"d1": "limits"}


def test_after_a_fallback_the_report_says_every_file_went_as_text():
    out = document_objects.prepare([_offered("d1"), _offered("d2", pages=0)], Taker(),
                                   Settings(), fetch=_fetching())
    assert out.report(fallback="refused") == {
        "sent": [], "pages": 0, "bytes": 0, "fallback": "refused",
        "as_text": {"d1": "refused", "d2": "no_pages"}}


def test_only_a_refusal_for_what_the_request_carried_is_sent_again_as_text():
    for status in (400, 415, 422):
        assert document_objects.refusal(_upstream(status)) == "refused", status
    too_long = reliability.to_api_error(reliability.UpstreamFailure(
        "status", status=413, code=reliability.PROMPT_TOO_LONG), 1)
    assert document_objects.refusal(too_long) == "too_long"
    # what the text would meet as well is never sent again
    for status in (401, 403, 404, 429, 500, 503, 529):
        assert document_objects.refusal(_upstream(status)) is None, status
    for failure in (reliability.UpstreamFailure("timeout"),
                    reliability.UpstreamFailure("connection"),
                    reliability.UpstreamFailure("refusal", status=200, code="refusal"),
                    reliability.UpstreamFailure("cut_off", status=200, code="max_tokens")):
        assert document_objects.refusal(reliability.to_api_error(failure, 1)) is None


# ------------------------------------------------- the file, through the gateway

def _gateway(monkeypatch, handler) -> list:
    timeouts: list = []

    def client(settings, timeout=120.0):
        timeouts.append(timeout)
        return httpx.Client(transport=httpx.MockTransport(handler),
                            base_url="http://gateway.invalid")
    monkeypatch.setattr(document_objects, "gateway_client", client)
    return timeouts


def test_genai_reads_the_file_through_the_gateway_pinned_to_its_case(monkeypatch):
    seen: list = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, content=PDF_BYTES,
                              headers={"content-type": "application/pdf"})
    timeouts = _gateway(monkeypatch, handler)
    ref = {"doc_id": "doc-1", "case_id": "case-1", "sha256": PDF_SHA}
    assert document_objects.fetch_file(ref, Settings()) == B64
    [request] = seen
    assert request.method == "GET" and request.url.path == "/api/documents/doc-1/file"
    assert dict(request.url.params) == {"case_id": "case-1"}
    assert request.headers["authorization"].startswith("Bearer ")
    assert timeouts == [document_objects.FETCH_TIMEOUT_SECONDS]
    # the section's later calls read it from memory
    assert document_objects.fetch_file(ref, Settings()) == B64 and len(seen) == 1


def test_a_file_kept_in_memory_for_one_case_is_never_served_for_another(monkeypatch):
    seen: list = []

    def handler(request):
        seen.append(dict(request.url.params))
        if request.url.params.get("case_id") != "case-1":
            return httpx.Response(403, json={"error": {"code": "forbidden"}})
        return httpx.Response(200, content=PDF_BYTES)
    _gateway(monkeypatch, handler)
    ref = {"doc_id": "doc-1", "case_id": "case-1", "sha256": PDF_SHA}
    assert document_objects.fetch_file(ref, Settings()) == B64
    # the same document and hash, named under another case: asked again, and refused
    assert document_objects.fetch_file({**ref, "case_id": "case-2"}, Settings()) is None
    assert seen == [{"case_id": "case-1"}, {"case_id": "case-2"}]


@pytest.mark.parametrize("answer", [
    httpx.Response(404, json={"error": {"code": "not_found"}}),
    httpx.Response(403, json={"error": {"code": "forbidden"}}),
    httpx.Response(200, content=b"<html>not a pdf</html>"),
    httpx.Response(200, content=b"%PDF-1.4\n% another file\n"),   # not the plan's hash
])
def test_a_file_that_is_not_the_one_the_plan_saw_is_not_sent(monkeypatch, answer):
    _gateway(monkeypatch, lambda request: answer)
    assert document_objects.fetch_file(
        {"doc_id": "doc-1", "case_id": "case-1", "sha256": PDF_SHA}, Settings()) is None


def test_a_gateway_that_does_not_answer_means_the_text_goes(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("gateway down")
    _gateway(monkeypatch, handler)
    assert document_objects.fetch_file({"doc_id": "doc-1", "case_id": "case-1",
                                        "sha256": PDF_SHA}, Settings()) is None


def test_an_id_the_document_service_never_made_is_never_put_in_a_path(monkeypatch):
    seen: list = []
    _gateway(monkeypatch, lambda request: seen.append(request) or httpx.Response(200))
    for ref in ({"doc_id": "../cases"}, {"doc_id": "doc-1/../../x"}, {"doc_id": ""},
                {"doc_id": "doc-1", "case_id": "case 1?x=y"}):
        assert document_objects.fetch_file({"case_id": "case-1", "sha256": PDF_SHA, **ref},
                                           Settings()) is None
    assert seen == []


def test_a_read_the_plan_did_not_pin_to_a_case_and_a_hash_is_never_made(monkeypatch):
    # with no case named the id would reach any transaction's file, and with no
    # hash nothing says it is the file the plan saw
    seen: list = []
    _gateway(monkeypatch, lambda request: seen.append(request) or httpx.Response(
        200, content=PDF_BYTES))
    for ref in ({"doc_id": "doc-1", "sha256": PDF_SHA},
                {"doc_id": "doc-1", "case_id": "", "sha256": PDF_SHA},
                {"doc_id": "doc-1", "case_id": "case-1"},
                {"doc_id": "doc-1", "case_id": "case-1", "sha256": "not-a-hash"}):
        assert document_objects.fetch_file(ref, Settings()) is None, ref
    assert seen == []
    # and through the call: such a file goes as its text
    unpinned = _offered()
    unpinned["file"] = {**unpinned["file"], "case_id": ""}
    out = document_objects.prepare([unpinned], Taker(), Settings())
    assert out.sent == [] and out.as_text == {"doc-1": "unavailable"} and seen == []


# ======================================================== genai: the prompt

def test_a_document_without_a_file_is_wrapped_exactly_as_before():
    docs = [{"doctype_code": "annual_report", "label": "AR FY2025",
             "text": "Revenue was 4,210 crore."},
            {"doctype_code": "term_sheet", "label": "TS", "text": "Margin 2.25%.",
             "file": {"doc_id": "doc-2"}}]
    text, spans = assembly._wrap(docs)
    assert spans == []
    assert text == assembly.wrap_grounding_docs(docs) == (
        '<document doctype="annual_report" label="AR FY2025">\nRevenue was 4,210 crore.\n'
        '</document>\n\n<document doctype="term_sheet" label="TS">\nMargin 2.25%.\n</document>')


def test_a_file_takes_the_place_of_its_text_between_the_same_fence_lines():
    docs = [{"doctype_code": "term_sheet", "label": "TS", "text": "Margin 2.25%."},
            {"doctype_code": "annual_report", "label": "AR",
             "text": "Revenue was 4,210 crore.", "_file": _file()}]
    text, [(start, end, file)] = assembly._wrap(docs)
    assert text[start:end] == assembly.FILE_PLACEHOLDER and file is docs[1]["_file"]
    assert text[:start].endswith('<document doctype="annual_report" label="AR" form="file">\n')
    assert text[end:] == "\n</document>"
    assert "4,210" not in text and "Margin 2.25%." in text


def test_a_memo_call_attaches_the_file_where_its_placeholder_is():
    docs = [{"doctype_code": "annual_report", "label": "AR", "text": "Revenue was 4,210 crore.",
             "_file": _file()},
            {"doctype_code": "term_sheet", "label": "TS", "text": "Margin 2.25%."}]
    assert assembly.documents_first(docs)   # short as they are: a file has its place
    system, user = assembly.memo_messages("", "Draft the section.", docs,
                                          lambda with_documents: "Write it.")
    assert system.endswith(assembly.MEMO_TASK_LINE)
    assert isinstance(user, assembly.CachedPrompt) and user.startswith(assembly.DOCUMENTS_HEADER)
    [attachment] = user.attachments
    assert user[attachment.start:attachment.end] == assembly.FILE_PLACEHOLDER
    assert attachment.file is docs[0]["_file"]
    assert "4,210" not in user and "Margin 2.25%." in user
    # without the file the call is laid out exactly as before
    plain = [{k: v for k, v in d.items() if k != "_file"} for d in docs]
    assert assembly.memo_messages("", "Draft the section.", plain,
                                  lambda with_documents: "Write it.") == (
        assembly.system_with_knowledge("", "Draft the section."), "Write it.")


def test_a_file_weighs_what_it_is_counted_as_in_the_documents_order():
    long_text = "Margin and covenant terms of the facility. " * 120
    docs = [{"doctype_code": "term_sheet", "label": "TS", "text": long_text},
            {"doctype_code": "annual_report", "label": "AR", "text": "short",
             "_file": _file(est=10_000)}]
    text, cuts = assembly.documents_block(docs)
    assert text.index('label="AR" form="file"') < text.index('label="TS"')
    # the first, heaviest document is closed by a cache point
    assert cuts[0] == text.index("</document>") + len("</document>")
    plain = [{k: v for k, v in d.items() if k != "_file"} for d in docs]
    text2, _cuts = assembly.documents_block(plain)
    assert text2.index('label="TS"') < text2.index('label="AR"')


def _old_cut(user, max_cuts: int = 3) -> list:
    """How a prompt was cut into text blocks before files (D-23)."""
    blocks, at = [], 0
    for cut in list(user.cache_cuts)[:max_cuts]:
        blocks.append(("text", str(user[at:cut]), True))
        at = cut
    if at < len(user):
        blocks.append(("text", str(user[at:]), False))
    return blocks


def test_a_prompt_without_files_is_cut_where_it_always_was():
    text = "a" * 50 + "b" * 50 + "c" * 50
    for cuts in ((10,), (10, 20), (10, 20, 30, 40), (50, 100, 150), (150,)):
        user = assembly.CachedPrompt(text, cuts)
        assert assembly.prompt_pieces(user, max_cuts=3) == _old_cut(user), cuts
    assert assembly.prompt_pieces(assembly.CachedPrompt(text, (10, 20)), max_cuts=0) == [
        ("text", text, False)]
    assert assembly.prompt_pieces("plain prompt") == [("text", "plain prompt", False)]


def test_a_file_is_its_own_piece_and_its_placeholder_is_never_sent():
    docs = [{"doctype_code": "annual_report", "label": "AR", "text": "x", "_file": _file()},
            {"doctype_code": "term_sheet", "label": "TS", "text": "Margin 2.25%."}]
    _system, user = assembly.memo_messages("", "Draft.", docs, lambda w: "Write it.")
    pieces = assembly.prompt_pieces(user, max_cuts=3)
    kinds = [kind for kind, _value, _cached in pieces]
    assert kinds.count("file") == 1
    assert not any(assembly.FILE_PLACEHOLDER in value for kind, value, _c in pieces
                   if kind == "text")
    # the pieces are the whole prompt, the file where its placeholder was
    assert "".join(value if kind == "text" else assembly.FILE_PLACEHOLDER
                   for kind, value, _c in pieces) == str(user)
    # the cache point after the first document caches the file with it
    after = pieces[kinds.index("file") + 1]
    assert after == ("text", "\n</document>", True)
    assert sum(1 for *_x, cached in pieces if cached) <= 3


# ================================================== genai: the providers' requests

def _anthropic_ok():
    return _sdk_http().Response(200, headers={"request-id": "req_1"}, json={
        "id": "msg_1", "type": "message", "role": "assistant", "model": "reported-x",
        "stop_reason": "end_turn", "stop_sequence": None,
        "content": [{"type": "text", "text": "drafted"}],
        "usage": {"input_tokens": 9, "output_tokens": 4}})


def _memo_with_file(text_doc: bool = True):
    docs = [{"doctype_code": "annual_report", "label": "AR", "text": "Revenue was 4,210 crore.",
             "_file": _file()}]
    if text_doc:
        docs.append({"doctype_code": "term_sheet", "label": "TS", "text": "Margin 2.25%."})
    return assembly.memo_messages("", "Draft the section.", docs, lambda w: "Write it.")


def test_claude_is_sent_the_pdf_as_a_document_block(monkeypatch):
    seen: list = []

    def handler(request):
        seen.append(json.loads(request.content))
        return _anthropic_ok()
    prov = anthropic_provider(monkeypatch, handler)
    system, user = _memo_with_file()
    prov.generate({}, system, user)
    content = seen[0]["messages"][0]["content"]
    documents = [b for b in content if b["type"] == "document"]
    assert documents == [{"type": "document", "source": {
        "type": "base64", "media_type": "application/pdf", "data": B64}}]
    texts = [b["text"] for b in content if b["type"] == "text"]
    assert not any(assembly.FILE_PLACEHOLDER in t for t in texts)
    assert texts[0].startswith(assembly.DOCUMENTS_HEADER) and texts[0].endswith('form="file">\n')
    # the document's fence is closed in the block after it, which a cache point ends
    after = content[content.index(documents[0]) + 1]
    assert after == {"type": "text", "text": "\n</document>",
                     "cache_control": {"type": "ephemeral"}}
    assert sum("cache_control" in b for b in content) <= 3


def test_an_openai_compatible_endpoint_is_sent_a_file_part(monkeypatch):
    seen: list = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "c1", "model": "m1", "choices": [
            {"message": {"content": "drafted"}, "finish_reason": "stop"}]})
    prov = openai(monkeypatch, handler)
    system, user = _memo_with_file()
    result = prov.generate({}, system, user)
    content = seen[0]["messages"][1]["content"]
    files = [p for p in content if p["type"] == "file"]
    assert files == [{"type": "file", "file": {
        "filename": "document-1.pdf", "file_data": f"data:application/pdf;base64,{B64}"}}]
    assert all(p["type"] in ("text", "file") for p in content)
    assert not any(assembly.FILE_PLACEHOLDER in p.get("text", "") for p in content)
    assert "".join(p.get("text", assembly.FILE_PLACEHOLDER) for p in content) == str(user)
    # with no usage in the reply, the file is counted as the plan counted it
    assert result.usage["input_tokens"] >= _file().est_tokens
    # a prompt without a file is the plain string it always was
    prov.generate({}, "system", "plain prompt")
    assert seen[1]["messages"][1]["content"] == "plain prompt"


# ====================================================== genai: the routes

class FileTaker:
    """A live-like provider double: takes files, and answers or refuses as told."""

    offline = False
    takes_files = True
    files_refused = False

    def __init__(self, refuse: list | None = None, reply: str = "Revenue was 4,210 crore."):
        self.refuse = list(refuse or [])
        self.reply = reply
        self.calls: list[tuple[str, dict, str, str]] = []

    def model_limits(self):
        return {}

    def __getattr__(self, role: str):
        if role.startswith("_"):
            raise AttributeError(role)

        def answer(request: dict, system: str, user: str) -> GenResult:
            self.calls.append((role, request, system, user))
            if self.refuse:
                raise self.refuse.pop(0)
            if role == "edit":
                return GenResult(content=self.reply, model="spy-model", usage={},
                                 rationale="as asked")
            return GenResult(content=self.reply if role != "extract" else '{"facts": []}',
                             model="spy-model", usage={})
        return answer


@pytest.fixture
def live(monkeypatch):
    def use(provider):
        monkeypatch.setattr(genai, "_provider", provider)
        monkeypatch.setattr(genai, "_overrides", None)
        monkeypatch.setattr(genai, "_load_overrides", lambda: {})
        return provider
    fetched: list = []
    monkeypatch.setattr(document_objects, "fetch_file",
                        lambda ref, settings: fetched.append(ref["doc_id"]) or B64)
    use.fetched = fetched
    return use


@pytest.fixture
def genai_client():
    with TestClient(genai.app) as c:
        yield c


FIGURES = "Revenue for the year was 4,210 crore against 3,760 crore before."


def _with_file(body: dict, **file) -> dict:
    ref = {"doc_id": "doc-1", "case_id": "case-1", "media_type": "application/pdf",
           "sha256": PDF_SHA, "pages": 3, "bytes": 1_000, "est_tokens": 20_000, **file}
    return {**body, "grounding_docs": [{"doctype_code": "audited_financials",
                                        "label": "FY2025 audited", "text": FIGURES,
                                        "file": ref}]}


def test_a_drafting_call_sends_the_pdf_and_says_so(live, genai_client, service_headers):
    provider = live(FileTaker())
    r = genai_client.post("/api/genai/generate", json=_with_file(GEN_BODY),
                          headers=service_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["document_objects"] == {"sent": ["doc-1"], "pages": 3, "bytes": 1_000}
    [(_role, _request, _system, user)] = provider.calls
    [attachment] = user.attachments
    assert attachment.file.data == B64 and attachment.file.est_tokens == 20_000
    assert FIGURES not in user and live.fetched == ["doc-1"]
    # the figure checks read the platform's extract, which the request still carries
    assert body["untraceable_numbers"] == []


def test_a_call_with_no_file_answers_as_it_always_did(live, genai_client, service_headers):
    live(FileTaker())
    r = genai_client.post("/api/genai/generate", json=GEN_BODY, headers=service_headers)
    assert r.status_code == 200 and "document_objects" not in r.json()
    assert live.fetched == []


def test_an_endpoint_that_refuses_the_file_is_sent_the_text_and_no_file_again(
        live, genai_client, service_headers):
    provider = live(FileTaker(refuse=[_upstream(400)]))
    r = genai_client.post("/api/genai/generate", json=_with_file(GEN_BODY),
                          headers=service_headers)
    assert r.status_code == 200, r.text
    assert r.json()["document_objects"] == {"sent": [], "pages": 0, "bytes": 0,
                                            "fallback": "refused",
                                            "as_text": {"doc-1": "refused"}}
    first, second = (call[3] for call in provider.calls)
    assert first.attachments and not getattr(second, "attachments", ())
    assert FIGURES in second
    assert provider.files_refused is True
    # the plan hears it, and offers no more files until genai reloads its provider
    cfg = genai_client.get("/api/genai/config", headers=service_headers).json()
    assert cfg["document_objects"] == {"enabled": False, "reason": "refused"}
    r = genai_client.post("/api/genai/generate", json=_with_file(GEN_BODY),
                          headers=service_headers)
    assert r.json()["document_objects"]["as_text"] == {"doc-1": "refused"}
    assert len(provider.calls) == 3 and not getattr(provider.calls[2][3], "attachments", ())


def test_a_prompt_too_long_with_its_files_is_sent_as_text_without_turning_files_off(
        live, genai_client, service_headers):
    too_long = reliability.to_api_error(reliability.UpstreamFailure(
        "status", status=413, code=reliability.PROMPT_TOO_LONG), 1)
    provider = live(FileTaker(refuse=[too_long]))
    r = genai_client.post("/api/genai/extract", json=_with_file(
        {"section_prompt": "Assess financial performance.", "grounding_docs": []}),
        headers=service_headers)
    assert r.status_code == 200, r.text
    assert r.json()["document_objects"]["fallback"] == "too_long"
    assert provider.files_refused is False and len(provider.calls) == 2


def test_a_failure_the_text_would_meet_too_is_not_sent_again(live, genai_client,
                                                              service_headers):
    provider = live(FileTaker(refuse=[_upstream(529)]))
    r = genai_client.post("/api/genai/generate", json=_with_file(GEN_BODY),
                          headers=service_headers)
    assert r.status_code == 502 and r.json()["error"]["code"] == "genai_upstream_error"
    assert len(provider.calls) == 1 and provider.files_refused is False


def test_a_refusal_the_text_meets_too_was_not_the_files(live, genai_client, service_headers):
    provider = live(FileTaker(refuse=[_upstream(400), _upstream(400)]))
    r = genai_client.post("/api/genai/generate", json=_with_file(GEN_BODY),
                          headers=service_headers)
    assert r.status_code == 502
    assert len(provider.calls) == 2 and provider.files_refused is False


def test_a_chat_edit_sends_its_attached_pdf_the_same_way(live, genai_client, service_headers):
    provider = live(FileTaker())
    r = genai_client.post("/api/genai/edit", json=_with_file({
        "current_content": "## Financial Analysis\nRevenue grew.", "instruction": "Add it.",
        "scope": "section", "grounding_docs": []}), headers=service_headers)
    assert r.status_code == 200, r.text
    assert r.json()["document_objects"]["sent"] == ["doc-1"]
    assert provider.calls[0][3].attachments


def test_the_offline_stand_in_reads_the_text_and_its_reply_does_not_move(
        monkeypatch, genai_client, service_headers):
    monkeypatch.setattr(genai, "_provider", None)
    monkeypatch.setattr(genai, "_overrides", None)
    monkeypatch.setattr(genai, "_load_overrides", lambda: {})
    fetched: list = []
    monkeypatch.setattr(document_objects, "fetch_file",
                        lambda ref, settings: fetched.append(ref) or B64)
    plain = genai_client.post("/api/genai/generate", json=_with_file(GEN_BODY) | {
        "grounding_docs": [{k: v for k, v in _with_file(GEN_BODY)["grounding_docs"][0].items()
                            if k != "file"}]}, headers=service_headers).json()
    offered = genai_client.post("/api/genai/generate", json=_with_file(GEN_BODY),
                                headers=service_headers).json()
    assert offered["document_objects"] == {"sent": [], "pages": 0, "bytes": 0,
                                           "as_text": {"doc-1": "provider"}}
    assert offered["content"] == plain["content"] and fetched == []
    cfg = genai_client.get("/api/genai/config", headers=service_headers).json()
    assert cfg["document_objects"] == {"enabled": False, "reason": "provider"}


def test_the_config_route_gives_the_plan_its_limits(live, genai_client, service_headers):
    live(FileTaker())
    cfg = genai_client.get("/api/genai/config", headers=service_headers).json()
    assert cfg["document_objects"] == ALLOWED


# ================================================= the document service

ANALYST = make_user_headers("analyst1", ["analyst"])
GENAI_SERVICE = make_service_headers("genai")


@pytest.fixture
def doc_client(monkeypatch):
    monkeypatch.setattr(vaf, "classify_document", lambda filename, text, parties=None: None)
    with TestClient(doc_main.app) as c:
        yield c


def _pdf(bodies: list[str]) -> bytes:
    from fpdf import FPDF
    pdf = FPDF()
    pdf.set_font("helvetica", size=12)
    for body in bodies:
        pdf.add_page()
        if body:
            pdf.cell(text=body)
    return bytes(pdf.output())


def _case(client, borrower: str) -> dict:
    r = client.post("/api/cases", json={"borrower_name": borrower, "segment": "corporate",
                                        "relationship": "etb", "industry_code": "IND-STEEL"},
                    headers=ANALYST)
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, case_id, filename, content, content_type) -> dict:
    r = client.post(f"/api/cases/{case_id}/documents",
                    files={"file": (filename, io.BytesIO(content), content_type)},
                    headers=ANALYST)
    assert r.status_code == 201, r.text
    return r.json()


def test_the_text_route_describes_the_file_never_its_bytes(doc_client):
    case = _case(doc_client, "Filefacts Example Industries Ltd")
    content = _pdf(["Page one: revenue 4,210 crore", "Page two: margin 2.25%",
                    "Page three: cash 310 crore"])
    doc = _upload(doc_client, case["id"], "example-ar.pdf", content, "application/pdf")
    body = doc_client.get(f"/api/documents/{doc['id']}/text",
                          params={"case_id": case["id"]}, headers=GENAI_SERVICE).json()
    assert body["file"] == {"media_type": "application/pdf", "size_bytes": len(content),
                            "sha256": hashlib.sha256(content).hexdigest(), "pages": 3}


def test_a_scanned_pdf_has_its_pages_though_it_has_no_text(doc_client):
    case = _case(doc_client, "Scanned Example Holdings Ltd")
    content = _pdf(["", "", "", ""])
    doc = _upload(doc_client, case["id"], "scan.pdf", content, "application/pdf")
    body = doc_client.get(f"/api/documents/{doc['id']}/text", headers=GENAI_SERVICE).json()
    assert doc["status"] == "no_text" and not (body["text"] or "").strip()
    assert body["file"]["pages"] == 4 and body["file"]["media_type"] == "application/pdf"


def test_a_file_that_is_not_a_pdf_has_no_pages(doc_client):
    case = _case(doc_client, "Textfile Example Ltd")
    doc = _upload(doc_client, case["id"], "note.txt", b"Revenue was 4,210 crore.", "text/plain")
    body = doc_client.get(f"/api/documents/{doc['id']}/text", headers=GENAI_SERVICE).json()
    assert body["file"]["media_type"] == "text/plain" and body["file"]["pages"] is None


def test_the_file_route_serves_a_document_only_to_its_own_case(doc_client):
    one = _case(doc_client, "Pinned Example One Ltd")
    two = _case(doc_client, "Pinned Example Two Ltd")
    content = _pdf(["Page one: revenue 4,210 crore"])
    doc = _upload(doc_client, one["id"], "one.pdf", content, "application/pdf")
    r = doc_client.get(f"/api/documents/{doc['id']}/file", params={"case_id": two["id"]},
                       headers=GENAI_SERVICE)
    assert r.status_code == 403
    r = doc_client.get(f"/api/documents/{doc['id']}/file", params={"case_id": one["id"]},
                       headers=GENAI_SERVICE)
    assert r.status_code == 200 and r.content == content
    # and as it always did, with no case named
    assert doc_client.get(f"/api/documents/{doc['id']}/file",
                          headers=GENAI_SERVICE).content == content


# ===================================================== orchestration: genai's word

def test_genais_word_on_files_is_kept_only_in_its_shape():
    shaped = resolver._document_objects
    assert shaped(ALLOWED) == ALLOWED
    assert shaped({**ALLOWED, "extra": "x"}) == ALLOWED
    assert shaped({"enabled": False, "reason": "refused"}) == {"enabled": False,
                                                               "reason": "refused"}
    assert shaped({"enabled": False, "reason": 7}) == {"enabled": False, "reason": ""}
    for bad in (None, [], "on", {"enabled": "yes"}, {**ALLOWED, "max_pages": 0},
                {**ALLOWED, "page_tokens": True}, {**ALLOWED, "max_files": "20"},
                {k: v for k, v in ALLOWED.items() if k != "max_request_bytes"}):
        assert shaped(bad) == {}, bad


def test_the_extract_read_carries_the_file_facts(monkeypatch):
    def get(path, what):
        return {"text": "Revenue 4,210.", "page_map": [], "text_chars": 14,
                "extract_cuts": [], "empty_pages": [], "sha256": "s", "no_text_reason": None,
                "file": {"media_type": "application/pdf", "size_bytes": 9, "sha256": PDF_SHA,
                         "pages": 2, "bytes_b64": "never kept"}}
    monkeypatch.setattr(resolver, "_get", get)
    assert REAL_FETCH_EXTRACT("doc-1")["file"] == {
        "media_type": "application/pdf", "size_bytes": 9, "sha256": PDF_SHA, "pages": 2}
    # a document service older than the file facts: no file is offered
    monkeypatch.setattr(resolver, "_get", lambda path, what: {"text": "t"})
    assert REAL_FETCH_EXTRACT("doc-1")["file"] == {}


def _listed(status="no_text", reason="no_text_layer", **over) -> dict:
    doc = {"id": "doc-scan", "filename": "scan.pdf", "content_type": "application/pdf",
           "size_bytes": 50_000, "status": status, "no_text_reason": reason,
           "sha256": "s1", "page_map": [],
           "empty_pages": [{"page": n, "reason": "no_text_layer"} for n in (1, 2, 3)],
           "tags": [{"doctype_code": "annual_report", "period_label": "FY2025",
                     "seq_order": 0}]}
    doc.update(over)
    return doc


def test_a_scanned_pdf_is_a_document_the_model_may_read_when_files_are_on():
    scan = _listed()
    assert orch._case_tags([scan]) == {}
    assert "annual_report" in orch._unreadable_tags([scan])
    assert "annual_report" in orch._unreadable_refs([scan])
    assert [d["doc_id"] for d in orch._case_tags([scan], scans=True)["annual_report"]] == [
        "doc-scan"]
    assert orch._unreadable_tags([scan], scans=True) == {}
    assert orch._unreadable_refs([scan], scans=True) == {}


@pytest.mark.parametrize("doc", [
    _listed(reason="password"), _listed(reason="parse_error"),
    _listed(filename="scan.tiff", content_type="image/tiff"),
    _listed(empty_pages=[]), _listed(size_bytes=0), _listed(status="quarantined"),
])
def test_a_file_no_model_could_read_stays_unreadable(doc):
    assert orch._case_tags([doc], scans=True) == {}
    assert "annual_report" in orch._unreadable_refs([doc], scans=True)


def test_run_creation_asks_genai_whether_files_are_on(monkeypatch):
    monkeypatch.setattr(resolver, "fetch_genai_config",
                        lambda: {"provider": "anthropic", "document_objects": ALLOWED})
    assert orch._files_on() is True
    for answer in ({}, {"document_objects": {"enabled": False, "reason": "provider"}},
                   {"document_objects": {"enabled": "true"}}):
        monkeypatch.setattr(resolver, "fetch_genai_config", lambda a=answer: a)
        assert orch._files_on() is False

    def down():
        raise RuntimeError("genai unreachable")
    monkeypatch.setattr(resolver, "fetch_genai_config", down)
    assert orch._files_on() is False


# ======================================================== the worker, end to end

PROMPT = dict((c, p) for c, _n, p in SECTION_SPECS)


def _files_on(monkeypatch, allowed=ALLOWED):
    monkeypatch.setattr(resolver, "fetch_genai_config",
                        lambda: {"provider": "mock", "model": "mock-cam-composer-v1",
                                 "embed_provider": "mock", "document_objects": allowed},
                        raising=False)


def _one(recorded, code="financial_analysis"):
    spec = next(s for s in SECTION_SPECS if s[0] == code)
    recorded["template"] = template([section(code, spec[1], spec[2], ["annual_report"], 1)])


def _pdf_doc(recorded, doc_id="doc-ar", *, pages=5, size=120_000, text=None, **add):
    """A PDF on the case with the file facts the document service gives."""
    case = recorded["case"]
    if text is None:
        text, page_map = report(pages, 3_000, facts={2: FACTS["financial_analysis"]})
    else:
        page_map = []
    doc = case.add(doc_id, "annual_report", text, page_map, label="FY2025",
                   filename=f"{doc_id}-fabrikam.pdf", **add)
    doc.update({"content_type": "application/pdf", "size_bytes": size})
    case.extracts[doc_id]["file"] = {"media_type": "application/pdf", "size_bytes": size,
                                     "sha256": PDF_SHA, "pages": pages}
    return text


def _as_genai_would(rec, *, sent=None, extract_sent=None):
    """genai's report on each call: the files it sent, of those offered. `None`
    sends every offered file."""
    def report_for(payload, chosen):
        offered = [d["file"]["doc_id"] for d in payload.get("grounding_docs") or []
                   if isinstance(d.get("file"), dict)]
        if not offered:
            return {}
        went = offered if chosen is None else [d for d in offered if d in chosen]
        refs = {d["file"]["doc_id"]: d["file"] for d in payload["grounding_docs"]
                if isinstance(d.get("file"), dict)}
        out = {"sent": went, "pages": sum(refs[d]["pages"] for d in went),
               "bytes": sum(refs[d]["bytes"] for d in went)}
        rest = {d: "unavailable" for d in offered if d not in went}
        if rest:
            out["as_text"] = rest
        return {"document_objects": out}

    def extract(payload):
        return {"facts": [], "parse_ok": True, "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 40, "output_tokens": 20},
                **report_for(payload, extract_sent)}

    def generate(payload):
        return {"content": "A synthetic draft.", "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 100, "output_tokens": 50},
                "untraceable_numbers": [], **report_for(payload, sent)}
    rec.extract_answer = extract
    rec.generate_answer = generate


def _appendix(recorded) -> str:
    return next(s["content"] for s in recorded["cams"][-1]["sections"]
                if s["section_code"] == "_sources")


def _generate_for(rec, code="financial_analysis"):
    return [p for p in rec.of("generate") if p["layers"]["section_prompt"] == PROMPT[code]]


def _extract_for(rec, code="financial_analysis"):
    return [p for p in rec.of("extraction") if p["section_prompt"] == PROMPT[code]]


def test_a_small_pdf_goes_to_every_drafting_call_as_the_file(recorded, analyst_headers,
                                                              monkeypatch):
    _files_on(monkeypatch)
    _one(recorded)
    text = _pdf_doc(recorded)
    rec = recorded["rec"]
    _as_genai_would(rec)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
    assert job.status == "complete"
    expected = {"doc_id": "doc-ar", "case_id": recorded["case"].id,
                "media_type": "application/pdf", "sha256": PDF_SHA, "pages": 5,
                "bytes": 120_000, "est_tokens": G.file_tokens(5, len(text), PAGE_TOKENS)}
    for payload in _extract_for(rec) + _generate_for(rec):
        [doc] = payload["grounding_docs"]
        # the file is offered and the extract travels with it, for the checks
        assert doc["file"] == expected and doc["text"] == text
    [src] = job.sources
    assert (src["form"], src["file_pages"], src["read"], src["unread"]) == (
        "file", 5, "whole", [])
    assert "unchecked" not in src
    step = extraction_step(job)
    [line] = [r["line"] for r in step["grounding"]]
    assert line.endswith(": sent whole as the PDF file (5 pages)")
    assert step["document_objects"] == {"files_sent": 1, "file_pages": 5}
    drafted = next(t for t in job.agent_trace if t["agent"] == "summarisation")
    assert drafted["document_objects"] == {"files_sent": 1, "file_pages": 5}
    assert step["files_offered"] == 1
    # and the memo's Sources appendix says so, for a reader of the memo alone
    assert "sent whole as the PDF file (5 pages)" in _appendix(recorded)


def test_with_files_off_every_call_is_what_it_was(recorded, analyst_headers):
    _one(recorded)
    _pdf_doc(recorded)
    rec = recorded["rec"]
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
    assert job.status == "complete"
    for payload in _extract_for(rec) + _generate_for(rec):
        assert all("file" not in d for d in payload["grounding_docs"])
    assert "form" not in job.sources[0]
    assert all("document_objects" not in t for t in job.agent_trace)


def test_a_pdf_whose_pictures_the_budget_has_no_room_for_goes_as_text(
        recorded, analyst_headers, monkeypatch):
    _files_on(monkeypatch)
    _one(recorded)
    # 60 pages of pictures is about 860,000 characters of a 200,000 budget
    _pdf_doc(recorded, pages=60, text="Revenue for the year was 4,210 crore. " * 100)
    rec = recorded["rec"]
    _as_genai_would(rec)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
    for payload in _extract_for(rec) + _generate_for(rec):
        assert all("file" not in d for d in payload["grounding_docs"])
    assert "form" not in job.sources[0] and job.sources[0]["read"] == "whole"


def test_when_genai_sends_the_text_the_drafting_call_and_the_sources_say_so(
        recorded, analyst_headers, monkeypatch):
    _files_on(monkeypatch)
    _one(recorded)
    _pdf_doc(recorded)
    rec = recorded["rec"]
    _as_genai_would(rec, extract_sent=[])
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
    assert job.status == "complete"
    [extracted] = _extract_for(rec)
    assert extracted["grounding_docs"][0]["file"]["doc_id"] == "doc-ar"
    # the plan is made again with the files genai sent: none
    for payload in _generate_for(rec):
        assert all("file" not in d for d in payload["grounding_docs"])
    assert "form" not in job.sources[0]
    step = extraction_step(job)
    assert step["document_objects"] == {"files_sent": 0, "file_pages": 0, "files_as_text": 1,
                                        "files_as_text_reasons": ["unavailable"]}
    assert all("sent whole as the PDF file" not in r["line"] for r in step["grounding"])


def test_a_draft_written_from_the_text_is_recorded_as_read_from_the_text(
        recorded, analyst_headers, monkeypatch):
    _files_on(monkeypatch)
    _one(recorded)
    _pdf_doc(recorded)
    rec = recorded["rec"]
    _as_genai_would(rec, sent=[])
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
    assert job.status == "complete"
    assert all(p["grounding_docs"][0].get("file") for p in _generate_for(rec))
    # the kept draft's call sent the text: its sources say what it was sent
    assert "form" not in job.sources[0] and job.sources[0]["read"] == "whole"


def test_a_scanned_pdf_is_read_as_the_file_and_its_figures_are_named_unchecked(
        recorded, analyst_headers, monkeypatch):
    _files_on(monkeypatch)
    _one(recorded)
    empty = [{"page": n, "reason": "no_text_layer"} for n in (1, 2, 3)]
    _pdf_doc(recorded, "doc-scan", pages=3, size=60_000, text="", status="no_text",
             empty_pages=empty, no_text_reason="no_text_layer")
    rec = recorded["rec"]
    _as_genai_would(rec)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
    assert job.status == "complete"
    assert job.input_docs and job.input_docs[0]["doc_id"] == "doc-scan"
    [payload] = _generate_for(rec)
    [doc] = payload["grounding_docs"]
    assert doc["file"]["doc_id"] == "doc-scan" and doc["file"]["pages"] == 3
    assert doc["text"] == ""
    [src] = job.sources
    assert (src["form"], src["file_pages"], src["read"], src["unread"]) == (
        "file", 3, "whole", [])
    [unchecked] = src["unchecked"]
    assert unchecked["reason"] == "no_text_layer"
    assert unchecked["pages"] == G.render_pages([1, 2, 3])
    [line] = [r["line"] for r in extraction_step(job)["grounding"]]
    said = (f"sent whole as the PDF file (3 pages); no text of {G.render_pages([1, 2, 3])} "
            f"to check figures against")
    assert line.endswith(said) and said in _appendix(recorded)
    # read as pictures, so never in the memo's pages not read
    gaps = next(s["content"] for s in recorded["cams"][-1]["sections"]
                if s["section_code"] == "_gaps")
    assert "doc-scan" not in gaps


def test_a_scanned_pdf_is_named_as_not_read_when_files_are_off(recorded, analyst_headers):
    _one(recorded)
    empty = [{"page": n, "reason": "no_text_layer"} for n in (1, 2, 3)]
    _pdf_doc(recorded, "doc-scan", pages=3, size=60_000, text="", status="no_text",
             empty_pages=empty, no_text_reason="no_text_layer")
    rec = recorded["rec"]
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
    assert not job.input_docs
    assert all(not p["grounding_docs"] or all("file" not in d for d in p["grounding_docs"])
               for p in _generate_for(rec))
    assert [s["read"] for s in job.sources] == ["none"]


def test_the_memos_sources_name_a_pdf_sent_as_the_file_and_what_has_no_text():
    src = {"doc_id": "d1", "label": "annual_report:FY2025", "filename": "fabrikam-ar.pdf",
           "doctype_code": "annual_report", "external": False, "read": "whole",
           "locator": "whole document", "form": "file", "file_pages": 12, "unread": [],
           "unchecked": [{"pages": "pp. 3–5", "reason": "no_text_layer",
                          "words": "no text layer"}]}
    assert worker._source_line(src).endswith(
        ", sent whole as the PDF file (12 pages); no text of pp. 3–5 to check figures against")
    assert worker._source_line({**src, "unchecked": [], "file_pages": 1}).endswith(
        ", sent whole as the PDF file (1 page)")
    plain = {k: v for k, v in src.items() if k not in ("form", "file_pages", "unchecked")}
    assert worker._source_line(plain).endswith(", whole document")
