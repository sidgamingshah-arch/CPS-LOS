"""A PDF is read page by page (D-19, build spec 8.3 and 8.4). A page with no
usable text layer is read by OCR when OCR is on, and its text stands where the
page stands, citable by its number; when OCR is off, or OCR does not return
it, the page is recorded with its reason. A page that cannot be read is
recorded and the other pages are kept. A file locked by a password is stored
with that reason and never sent to OCR. Synthetic files only; every name is
invented."""
from __future__ import annotations

import io

import httpx
import pytest
from fastapi.testclient import TestClient
from fpdf import FPDF
from PIL import Image
from pypdf import PageObject, PdfReader, PdfWriter
from tests.conftest import make_service_headers, make_user_headers

from cam.services.document import extraction, ocr, vaf
from cam.services.document import main as doc_main

ANALYST = make_user_headers("analyst1", ["analyst"])
SERVICE = make_service_headers("orchestration")

GARBLE = "GARBLED LAYER"
BROKEN = "BROKEN PAGE"


def make_pdf(pages: list[tuple[str, str]]) -> bytes:
    """One page per entry: ("text", body) is a page with a text layer;
    ("image", footer) is a scanned page, an image with an optional short text
    footer."""
    picture = Image.new("RGB", (60, 60), (120, 120, 120))
    pdf = FPDF()
    pdf.set_font("helvetica", size=12)
    for kind, body in pages:
        pdf.add_page()
        if kind == "image":
            pdf.image(picture, x=10, y=20, w=150)
        if body:
            pdf.cell(text=body)
    return bytes(pdf.output())


def _text_page(n: int) -> tuple[str, str]:
    return ("text", f"Contoso Holdings page {n}: revenue was {n},210.5 million.")


def _eight_pages(scanned=(3, 7)) -> bytes:
    return make_pdf([("image", "") if n in scanned else _text_page(n) for n in range(1, 9)])


@pytest.fixture()
def quiet(monkeypatch):
    monkeypatch.setattr(vaf, "classify_document", lambda filename, text, parties=None: None)
    monkeypatch.setattr(vaf, "fetch_rag_mode", lambda: "off")


@pytest.fixture()
def ocr_on(monkeypatch):
    monkeypatch.setattr(ocr.settings, "ocr_enabled", True)
    monkeypatch.setattr(ocr.settings, "ocr_provider", "mock")


@pytest.fixture()
def ocr_off(monkeypatch):
    monkeypatch.setattr(ocr.settings, "ocr_enabled", False)


@pytest.fixture()
def odd_pages(monkeypatch):
    """A page whose layer text reads as garbled, and one whose reading raises:
    neither can be made with a plain PDF writer, so the reader is wrapped."""
    real = PageObject.extract_text

    def extract_text(self, *args, **kwargs):
        text = real(self, *args, **kwargs)
        if GARBLE in text:
            return "���� ab ����"
        if BROKEN in text:
            raise ValueError("this page cannot be read")
        return text

    monkeypatch.setattr(PageObject, "extract_text", extract_text)


def _upload(c, content: bytes, filename: str = "report.pdf") -> dict:
    case = c.post("/api/cases", json={"borrower_name": "Contoso Holdings",
                                      "segment": "corporate", "relationship": "etb",
                                      "industry_code": "IND-STEEL"}, headers=ANALYST)
    assert case.status_code == 201, case.text
    r = c.post(f"/api/cases/{case.json()['id']}/documents",
               files={"file": (filename, io.BytesIO(content), "application/pdf")},
               headers=ANALYST)
    assert r.status_code == 201, r.text
    return r.json()


def _text(c, doc: dict) -> dict:
    r = c.get(f"/api/documents/{doc['id']}/text", headers=SERVICE)
    assert r.status_code == 200, r.text
    return r.json()


def _page_text(body: dict, n: int) -> str:
    entries = sorted(body["page_map"], key=lambda e: e["char_start"])
    at = next(i for i, e in enumerate(entries) if e["n"] == n)
    end = entries[at + 1]["char_start"] if at + 1 < len(entries) else len(body["text"])
    return body["text"][entries[at]["char_start"]:end]


# ------------------------------------------------------------- the reader

def test_each_page_is_read_on_its_own_and_classified(odd_pages):
    content = make_pdf([_text_page(1), ("image", ""), ("image", "Page 3 of 5"),
                        ("text", GARBLE), ("text", BROKEN)])
    pages = extraction.pdf_pages(content)
    assert pages.reason is None
    assert pages.kinds == ["text", "empty", "image_like", "garbled", "failed"]
    assert pages.texts[0].startswith("Contoso Holdings page 1") and pages.texts[4] == ""
    assert extraction.pdf_pages(b"%PDF-1.4 not really").reason == "parse_error"


def test_join_pages_maps_every_page_with_text_and_records_a_cut():
    text, page_map, cuts = extraction.join_pages(["alpha", "", "gamma"], 1_000)
    assert text == "alpha\n\ngamma"
    assert page_map == [{"n": 1, "label": "", "char_start": 0},
                        {"n": 3, "label": "", "char_start": 7}]
    assert cuts == []
    text, page_map, cuts = extraction.join_pages(["a" * 6, "b" * 6, "c" * 6], 10)
    assert text == "aaaaaa\nbbb" and [e["n"] for e in page_map] == [1, 2]
    assert cuts == [{"kind": "chars", "kept": 10, "total": 20, "last_page": 2}]


def test_the_ocr_mock_reads_the_pages_asked_for_or_every_page(ocr_on):
    content = _eight_pages()
    assert ocr.ocr_pages(content, "application/pdf", [3, 7]) == {
        3: "[OCR MOCK] page 3", 7: "[OCR MOCK] page 7"}
    every = ocr.ocr_pages(content, "application/pdf", None)
    assert sorted(every) == list(range(1, 9)) and every[8] == "[OCR MOCK] page 8"


def test_ocr_pages_is_off_when_ocr_is_off(ocr_off):
    assert ocr.ocr_pages(_eight_pages(), "application/pdf", [3]) is None


@pytest.fixture()
def ocr_azure(monkeypatch):
    s = ocr.settings
    monkeypatch.setattr(s, "ocr_enabled", True)
    monkeypatch.setattr(s, "ocr_provider", "azure_document_intelligence")
    monkeypatch.setattr(s, "ocr_endpoint", "https://di.example.invalid")
    monkeypatch.setattr(s, "ocr_api_key_env", "CAM_OCR_KEY_TEST")
    monkeypatch.setenv("CAM_OCR_KEY_TEST", "placeholder-key")
    monkeypatch.setattr(ocr.time, "sleep", lambda *_a, **_k: None)
    seen: list[httpx.Request] = []
    pages = {"value": [{"pageNumber": 1, "lines": [{"content": "Placeholder line one"}]},
                       {"pageNumber": 2, "lines": [{"content": "Placeholder line two"},
                                                   {"content": "and its second line"}]}]}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(202, headers={
                "operation-location": "https://di.example.invalid/op/1"})
        return httpx.Response(200, json={"status": "succeeded", "analyzeResult": {
            "content": "joined", "pages": pages["value"]}})

    real = httpx.Client
    monkeypatch.setattr(ocr.httpx, "Client",
                        lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    return seen


def test_azure_ocr_asks_for_the_pages_and_reads_each_page(ocr_azure):
    got = ocr.ocr_pages(b"%PDF-1.4 scan", "application/pdf", [3, 7, 12, 13, 14])
    assert got == {1: "Placeholder line one", 2: "Placeholder line two\nand its second line"}
    submit = ocr_azure[0]
    assert submit.url.params["pages"] == "3,7,12-14"
    assert ocr.ocr_pages(b"%PDF-1.4 scan", "application/pdf", None) is not None
    assert "pages" not in ocr_azure[2].url.params


# ------------------------------------------------------------- intake

def test_scanned_pages_are_read_by_ocr_where_they_stand(quiet, ocr_on):
    with TestClient(doc_main.app) as c:
        doc = _upload(c, _eight_pages())
        assert (doc["status"], doc["extraction"]) == ("ready", "ocr")
        assert doc["empty_pages"] == [] and doc["no_text_reason"] is None
        body = _text(c, doc)
        assert [e["n"] for e in body["page_map"]] == list(range(1, 9))
        assert _page_text(body, 3).startswith("[OCR MOCK] page 3")
        assert _page_text(body, 7).startswith("[OCR MOCK] page 7")
        assert _page_text(body, 4).startswith("Contoso Holdings page 4")


def test_with_ocr_off_the_scanned_pages_are_named(quiet, ocr_off):
    with TestClient(doc_main.app) as c:
        doc = _upload(c, _eight_pages())
        assert (doc["status"], doc["extraction"]) == ("ready", "ok")
        assert doc["empty_pages"] == [{"page": 3, "reason": "no_text_layer"},
                                      {"page": 7, "reason": "no_text_layer"}]
        body = _text(c, doc)
        assert [e["n"] for e in body["page_map"]] == [1, 2, 4, 5, 6, 8]
        assert body["empty_pages"] == doc["empty_pages"]


def test_pages_ocr_did_not_return_are_named(quiet, ocr_on, monkeypatch):
    monkeypatch.setattr(ocr, "ocr_pages", lambda content, content_type, pages: None)
    with TestClient(doc_main.app) as c:
        doc = _upload(c, _eight_pages())
        assert (doc["status"], doc["extraction"]) == ("ready", "ok")
        assert doc["empty_pages"] == [{"page": 3, "reason": "ocr_failed"},
                                      {"page": 7, "reason": "ocr_failed"}]


def test_thin_and_garbled_pages_are_read_by_ocr_or_named(quiet, odd_pages, monkeypatch):
    content = make_pdf([_text_page(1), ("image", "Page 2 of 3"), ("text", GARBLE)])
    asked = []
    real = ocr.ocr_pages

    def spy(content, content_type, pages):
        asked.append(pages)
        return real(content, content_type, pages)

    monkeypatch.setattr(ocr, "ocr_pages", spy)
    monkeypatch.setattr(ocr.settings, "ocr_provider", "mock")
    monkeypatch.setattr(ocr.settings, "ocr_enabled", True)
    with TestClient(doc_main.app) as c:
        doc = _upload(c, content)
        assert asked == [[2, 3]] and doc["empty_pages"] == []
        body = _text(c, doc)
        assert _page_text(body, 2).startswith("[OCR MOCK] page 2")
        assert _page_text(body, 3).startswith("[OCR MOCK] page 3")
        monkeypatch.setattr(ocr.settings, "ocr_enabled", False)
        doc = _upload(c, content)
        assert doc["empty_pages"] == [{"page": 2, "reason": "low_text"},
                                      {"page": 3, "reason": "low_text"}]
        # every page keeps its layer text when OCR is off
        assert "Page 2 of 3" in _text(c, doc)["text"]


def test_a_page_that_cannot_be_read_is_named_and_the_others_are_kept(quiet, odd_pages,
                                                                       ocr_off):
    content = make_pdf([_text_page(1), ("text", BROKEN), _text_page(3)])
    with TestClient(doc_main.app) as c:
        doc = _upload(c, content)
        assert doc["status"] == "ready"
        assert doc["empty_pages"] == [{"page": 2, "reason": "extract_failed"}]
        body = _text(c, doc)
        assert [e["n"] for e in body["page_map"]] == [1, 3]
        assert "page 3: revenue" in body["text"]


def test_an_all_image_pdf_is_read_by_ocr_with_a_page_map(quiet, ocr_on, monkeypatch):
    asked = []
    real = ocr.ocr_pages
    monkeypatch.setattr(ocr, "ocr_pages", lambda content, content_type, pages: (
        asked.append(pages) or real(content, content_type, pages)))
    with TestClient(doc_main.app) as c:
        doc = _upload(c, make_pdf([("image", "")] * 4))
        assert asked == [None]
        assert (doc["status"], doc["extraction"]) == ("ready", "ocr")
        body = _text(c, doc)
        assert [e["n"] for e in body["page_map"]] == [1, 2, 3, 4]
        assert _page_text(body, 4).startswith("[OCR MOCK] page 4")


def test_ocr_that_returns_2_of_40_pages_names_the_other_38(quiet, ocr_azure):
    with TestClient(doc_main.app) as c:
        doc = _upload(c, make_pdf([("image", "")] * 40))
        assert doc["status"] == "ready" and doc["extraction"] == "ocr"
        assert doc["empty_pages"] == [{"page": n, "reason": "ocr_failed"}
                                      for n in range(3, 41)]
        assert [e["n"] for e in _text(c, doc)["page_map"]] == [1, 2]


def test_a_scan_ocr_cannot_read_is_stored_with_no_text_and_its_reason(quiet, monkeypatch):
    monkeypatch.setattr(ocr.settings, "ocr_enabled", True)
    monkeypatch.setattr(ocr.settings, "ocr_provider", "mock")
    monkeypatch.setattr(ocr, "ocr_pages", lambda content, content_type, pages: {})
    with TestClient(doc_main.app) as c:
        doc = _upload(c, make_pdf([("image", "")] * 2))
        assert (doc["status"], doc["no_text_reason"]) == ("no_text", "ocr_failed")
        monkeypatch.setattr(ocr.settings, "ocr_enabled", False)
        doc = _upload(c, make_pdf([("image", "")] * 2))
        assert (doc["status"], doc["no_text_reason"]) == ("no_text", "no_text_layer")
        assert doc["empty_pages"] == [{"page": 1, "reason": "no_text_layer"},
                                      {"page": 2, "reason": "no_text_layer"}]


def test_a_pdf_locked_by_a_password_is_named_and_never_sent_to_ocr(quiet, ocr_on, monkeypatch):
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(_eight_pages())))
    writer.encrypt(user_password="placeholder-secret", owner_password="placeholder-owner")
    buffer = io.BytesIO()
    writer.write(buffer)
    calls = []
    monkeypatch.setattr(ocr, "ocr_pages", lambda *a: calls.append("pages"))
    monkeypatch.setattr(ocr, "ocr_text", lambda *a: calls.append("text"))
    with TestClient(doc_main.app) as c:
        doc = _upload(c, buffer.getvalue())
        assert (doc["status"], doc["no_text_reason"]) == ("no_text", "password")
        assert calls == []


def test_an_ocr_text_cut_is_recorded(quiet, ocr_on, monkeypatch):
    monkeypatch.setattr(vaf.settings, "max_extract_chars", 10_000)
    monkeypatch.setattr(ocr, "ocr_pages", lambda content, content_type, pages: {
        1: "Placeholder scanned words. " * 230, 2: "More placeholder words. " * 250})
    with TestClient(doc_main.app) as c:
        doc = _upload(c, make_pdf([("image", "")] * 2))
        first = len("Placeholder scanned words. " * 230)
        total = first + 1 + len("More placeholder words. " * 250)
        assert doc["text_chars"] == 10_000
        assert doc["extract_cuts"] == [{"kind": "chars", "kept": 10_000, "total": total,
                                        "last_page": 2}]
        body = _text(c, doc)
        assert len(body["text"]) == 10_000 and [e["n"] for e in body["page_map"]] == [1, 2]
