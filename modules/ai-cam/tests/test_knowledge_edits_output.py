"""The output service's half of the knowledge base's third source (build spec
"analysts' edits", sections 1.2 and 2.1): the service-only route that serves,
for a finalised memo, each section an analyst changed with its first draft and
its signed text; the offer to the knowledge base made when a memo is
finalised, which finalise never waits on and never fails because of; and the
flag the finalise dialog reads.

Every cross-service call is a double (D-6). Every name here is invented."""
from __future__ import annotations

import contextvars
import json
import logging
import threading
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from cam.common import correlation
from cam.services.output import main as output_main
from cam.services.output.models import Cam
from tests.conftest import make_service_headers, make_user_headers

ANALYST = make_user_headers("analyst1", ["analyst"])
USERS = [make_user_headers("analyst1", ["analyst"]),
         make_user_headers("reviewer1", ["reviewer"]),
         make_user_headers("auditor1", ["auditor"]),
         make_user_headers("kb-admin", ["business_admin"]),
         make_user_headers("itadmin1", ["it_admin"])]
DOCUMENT = make_service_headers("document")
ORCHESTRATION = make_service_headers("orchestration")
BORROWER = "Contoso Placeholder Ltd"
MARKER = "Placeholder Marker Phrase"
ADDED = (" The order book should be tested against the last two cycles, and the "
         f"{MARKER} with it.")
EDITS_KEYS = {"cam_id", "case_id", "template_key", "status", "finalised_at",
              "sections_total", "sections"}


def _section(code, order, content, *, fixed=False, generated=True, name=None):
    return {"section_code": code, "name": name or code.replace("_", " ").title(),
            "order": order, "part": "PART II", "content": content, "fixed_format": fixed,
            "generated": generated}


SECTIONS = [
    _section("p2_business_profile", 1, "The sponsor has long experience in road works.",
             name="Business Profile"),
    _section("p2_industry", 2, "The sector is cyclical."),
    _section("p2_security", 3, "A charge over plant and machinery."),
    _section("p2_restored", 4, "Revenue grew on volume."),
    _section("p2_regenerated", 5, "The first draft of the terms."),
    _section("p2_typed", 6, "Typed by hand from the start.", generated=False),
    _section("p2_untouched", 7, "Nobody changed this."),
    _section("p2_fixed", 8, "| Rating | [not provided] |", fixed=True),
    _section("_gaps", 99, "No data gaps were identified.", fixed=True),
]


def _quiet_hops(monkeypatch) -> None:
    """The hops finalise makes that a unit test cannot, other than the notice."""
    monkeypatch.setattr(output_main, "update_case_status", lambda case_id, status: None)
    monkeypatch.setattr(output_main, "fetch_standing_rules", lambda: {
        "global_rules": None, "agent_rules": None,
        "global_rules_version": None, "agent_rules_version": None})


@pytest.fixture
def client(monkeypatch):
    """The output service, with the hops a unit test cannot make stood in for.
    The notifier records each offer with the memo's status as it reads it."""
    offers: list[tuple[str, str]] = []

    def notify(cam_id):
        with output_main.SessionLocal() as db:
            offers.append((cam_id, db.get(Cam, cam_id).status))
        return 202

    def edit(payload):
        return {"proposed_content": payload["current_content"] + "\n\nTightened.",
                "rationale": "Tightened the wording.", "model": "capture", "usage": {}}

    monkeypatch.setattr(output_main, "notify_knowledge_edits", notify)
    _quiet_hops(monkeypatch)
    monkeypatch.setattr(output_main, "genai_edit", edit)
    monkeypatch.setattr(output_main, "fetch_section_evidence",
                        lambda settings, run_id, code: None)
    monkeypatch.setattr(output_main.settings, "knowledge_run_inline", True)
    monkeypatch.setattr(output_main.settings, "knowledge_block_enabled", True)
    monkeypatch.setattr(output_main.settings, "knowledge_edits_auto", True)
    with TestClient(output_main.app) as c:
        c.offers = offers
        yield c


def _create(c, sections=SECTIONS) -> dict:
    body = {"case_id": str(uuid.uuid4()), "run_id": str(uuid.uuid4()),
            "title": f"CAM — {BORROWER}", "template_key": "corporate_etb",
            "created_by": "analyst1", "placeholders": {"borrower_name": BORROWER},
            "sections": sections}
    r = c.post("/api/cams", json=body, headers=ORCHESTRATION)
    assert r.status_code == 201, r.text
    return r.json()


def _id(cam: dict, code: str) -> str:
    return next(s["id"] for s in cam["sections"] if s["section_code"] == code)


def _edit(c, cam: dict, code: str, content: str, headers=ANALYST) -> None:
    current = next(s for s in c.get(f"/api/cams/{cam['id']}", headers=headers).json()
                   ["sections"] if s["section_code"] == code)["current_version_no"]
    r = c.put(f"/api/cams/{cam['id']}/sections/{_id(cam, code)}",
              json={"content": content, "base_version_no": current}, headers=headers)
    assert r.status_code == 200, r.text


def _regenerate(c, cam: dict, code: str, content: str) -> None:
    r = c.post(f"/api/cams/{cam['id']}/sections/{_id(cam, code)}/versions",
               json={"content": content}, headers=ORCHESTRATION)
    assert r.status_code == 201, r.text


def _finalise(c, cam: dict, headers=ANALYST) -> dict:
    r = c.post(f"/api/cams/{cam['id']}/finalise", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "final"
    return r.json()


def _edited_memo(c) -> dict:
    """A memo with every kind of section history, finalised."""
    cam = _create(c)
    _edit(c, cam, "p2_business_profile", SECTIONS[0]["content"] + ADDED)
    _regenerate(c, cam, "p2_industry", "The sector is cyclical and capital hungry.")
    _edit(c, cam, "p2_industry", "The sector is cyclical. Say how contractors are paid.")
    chat = c.post(f"/api/cams/{cam['id']}/chat",
                  json={"scope": "section", "section_id": _id(cam, "p2_security"),
                        "message": "Make it crisper"}, headers=ANALYST)
    assert chat.status_code == 200, chat.text
    accepted = c.post(f"/api/cams/{cam['id']}/suggestions/{chat.json()['suggestion']['id']}"
                      "/accept", headers=ANALYST)
    assert accepted.status_code == 200, accepted.text
    _edit(c, cam, "p2_restored", "Revenue grew on price as well as volume.")
    r = c.post(f"/api/cams/{cam['id']}/sections/{_id(cam, 'p2_restored')}/versions/1/restore",
               headers=ANALYST)
    assert r.status_code == 200, r.text
    _regenerate(c, cam, "p2_regenerated", "A second draft of the terms by the model.")
    _edit(c, cam, "p2_typed", "Typed by hand from the start, then typed again.")
    _edit(c, cam, "p2_fixed", "| Rating | BBB |")
    _finalise(c, cam)
    return cam


# ===================================================== the edits route (1.2)
def test_the_route_serves_only_the_sections_an_analyst_changed(client):
    cam = _edited_memo(client)
    r = client.get(f"/api/cams/{cam['id']}/edits", headers=DOCUMENT)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == EDITS_KEYS
    assert (body["cam_id"], body["case_id"], body["template_key"], body["status"]) == \
        (cam["id"], cam["case_id"], "corporate_etb", "final")
    assert body["finalised_at"]
    # the memo's sections less the three generated codes
    assert body["sections_total"] == 8
    assert [s["section_code"] for s in body["sections"]] == \
        ["p2_business_profile", "p2_industry", "p2_security", "p2_fixed"]
    profile, industry, security, fixed = body["sections"]
    assert profile == {
        "section_code": "p2_business_profile", "name": "Business Profile", "part": "PART II",
        "order": 1, "fixed_format": False, "human_versions": 1,
        "draft": {"version_no": 1, "source": "generated", "content": SECTIONS[0]["content"]},
        "final": {"version_no": 2, "source": "manual",
                  "content": SECTIONS[0]["content"] + ADDED}}
    # the first MACHINE version is the draft, though the model wrote it again
    assert (industry["draft"]["version_no"], industry["draft"]["source"],
            industry["draft"]["content"]) == (1, "generated", "The sector is cyclical.")
    assert (industry["final"]["version_no"], industry["final"]["source"],
            industry["human_versions"]) == (3, "manual", 1)
    # a suggestion a person accepted is a person's version
    assert (security["final"]["source"], security["human_versions"]) == ("chat_suggestion", 1)
    assert security["final"]["content"].endswith("Tightened.")
    assert fixed["fixed_format"] is True and fixed["final"]["content"] == "| Rating | BBB |"
    # no title, no usernames, nothing of the chat
    text = json.dumps(body)
    for absent in (BORROWER, "Contoso", "analyst1", "created_by", "title", "Make it crisper",
                   "svc:"):
        assert absent not in text, absent


def test_a_section_the_model_wrote_last_is_left_out(client):
    """A section the model wrote again after an analyst's edit was signed as
    the model's text, with none of the analyst's in it: it is left out. A
    section an analyst edited after the model wrote it again is served, and
    its count of a person's versions starts after its first draft."""
    cam = _create(client)
    # edited, then written again by the model, which is what was signed
    _edit(client, cam, "p2_industry", "The sector is cyclical. Placeholder analyst sentence.")
    _regenerate(client, cam, "p2_industry", "A new model draft of the sector and its cycles.")
    # edited, written again by the model, then edited again
    _edit(client, cam, "p2_business_profile", SECTIONS[0]["content"] + ADDED)
    _regenerate(client, cam, "p2_business_profile", "A second model draft of the profile.")
    _edit(client, cam, "p2_business_profile",
          "A second model draft of the profile. The analyst adds the order book again.")
    # typed by hand at the hand-off, then the model's first draft, then edited
    _regenerate(client, cam, "p2_typed", "The model's draft of the typed section.")
    _edit(client, cam, "p2_typed", "The model's draft of the typed section, checked by hand.")
    _finalise(client, cam)
    body = client.get(f"/api/cams/{cam['id']}/edits", headers=DOCUMENT).json()
    served = {s["section_code"]: s for s in body["sections"]}
    assert list(served) == ["p2_business_profile", "p2_typed"]
    assert "Placeholder analyst sentence" not in json.dumps(body)
    profile, typed = served["p2_business_profile"], served["p2_typed"]
    assert (profile["draft"]["version_no"], profile["final"]["version_no"],
            profile["final"]["source"], profile["human_versions"]) == (1, 4, "manual", 2)
    assert (typed["draft"]["version_no"], typed["draft"]["source"],
            typed["final"]["version_no"], typed["human_versions"]) == \
        (2, "regeneration", 3, 1)


def test_a_memo_nobody_edited_serves_no_sections(client):
    cam = _create(client)
    _finalise(client, cam)
    body = client.get(f"/api/cams/{cam['id']}/edits", headers=DOCUMENT).json()
    assert (body["sections_total"], body["sections"]) == (8, [])


def test_the_route_is_for_services_and_finalised_memos_only(client):
    cam = _create(client)
    _edit(client, cam, "p2_business_profile", SECTIONS[0]["content"] + ADDED)
    for headers in USERS:
        r = client.get(f"/api/cams/{cam['id']}/edits", headers=headers)
        assert r.status_code == 403, r.text
    r = client.get(f"/api/cams/{uuid.uuid4()}/edits", headers=DOCUMENT)
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    # no draft text leaves the service
    r = client.get(f"/api/cams/{cam['id']}/edits", headers=DOCUMENT)
    assert r.status_code == 409 and r.json()["error"]["code"] == "conflict", r.text
    assert MARKER not in r.text


# ================================================= the offer at finalise (2.1)
def test_finalise_offers_the_edits_once_after_the_commit(client, captured_audit):
    cam = _create(client)
    _edit(client, cam, "p2_business_profile", SECTIONS[0]["content"] + ADDED)
    body = _finalise(client, cam)
    # the memo was already final when the knowledge base was told, by its id alone
    assert client.offers == [(cam["id"], "final")]
    assert body["finalised_by"] == "analyst1"
    assert [e["action"] for e in captured_audit if e["action"] == "cam.finalised"] == \
        ["cam.finalised"]
    assert not [e for e in captured_audit if e["action"].startswith("settings.")]
    # a second finalise is refused, as before, and offers nothing
    r = client.post(f"/api/cams/{cam['id']}/finalise", headers=ANALYST)
    assert r.status_code == 409 and client.offers == [(cam["id"], "final")]


def test_finalise_never_waits_for_the_offer(client, monkeypatch):
    monkeypatch.setattr(output_main.settings, "knowledge_run_inline", False)
    release, done = threading.Event(), threading.Event()
    seen: list[str] = []

    def slow(cam_id):
        release.wait(10)
        seen.append(cam_id)
        done.set()
        return 202

    monkeypatch.setattr(output_main, "notify_knowledge_edits", slow)
    cam = _create(client)
    try:
        _finalise(client, cam)
        assert seen == []  # finalise answered while the notice still waits
        waiting = [t for t in threading.enumerate() if t.name == f"kb-edits-{cam['id'][:8]}"]
        assert waiting and waiting[0].daemon
    finally:
        release.set()
    assert done.wait(10) and seen == [cam["id"]]


def test_the_offer_keeps_the_finalise_requests_correlation_id(client, monkeypatch):
    """The notice runs on a thread of its own, and the trail joins it to the
    finalise that made it by the request's correlation id."""
    monkeypatch.setattr(output_main.settings, "knowledge_run_inline", False)
    seen: list[str] = []
    done = threading.Event()

    def notify(cam_id):
        seen.append(correlation.get_correlation_id())
        done.set()
        return 202

    monkeypatch.setattr(output_main, "notify_knowledge_edits", notify)
    cam = _create(client)
    _finalise(client, cam, headers={**ANALYST, "X-Correlation-ID": "corr-example-0001"})
    assert done.wait(10) and seen == ["corr-example-0001"]


def test_an_ordinary_finalise_sends_no_notice(monkeypatch):
    """tests/conftest.py stands in for the notice in every test that sets no
    notifier of its own, so a finalise in any other suite reaches no network."""
    sent: list[str] = []

    def handler(request):
        sent.append(request.url.path)
        raise httpx.ConnectError("no network in unit tests")

    def gateway_client(settings, timeout=120.0):
        return httpx.Client(base_url="http://gateway", transport=httpx.MockTransport(handler))

    monkeypatch.setattr(output_main, "gateway_client", gateway_client)
    _quiet_hops(monkeypatch)
    for name, value in (("knowledge_run_inline", False), ("knowledge_block_enabled", True),
                        ("knowledge_edits_auto", True)):
        monkeypatch.setattr(output_main.settings, name, value)
    with TestClient(output_main.app) as c:
        cam = _create(c)
        _edit(c, cam, "p2_business_profile", SECTIONS[0]["content"] + ADDED)
        _finalise(c, cam)
    for thread in threading.enumerate():
        if thread.name == f"kb-edits-{cam['id'][:8]}":
            thread.join(10)
    assert "/api/knowledge/edits" not in sent


@pytest.mark.parametrize("answer, status", [("raise", None), (503, 503)],
                         ids=["unreachable", "unavailable"])
def test_finalise_never_fails_because_of_the_offer(client, monkeypatch, captured_audit, caplog,
                                                   answer, status):
    def notify(cam_id):
        if answer == "raise":
            raise httpx.ConnectError("refused")
        return answer

    monkeypatch.setattr(output_main, "notify_knowledge_edits", notify)
    caplog.set_level(logging.DEBUG)
    cam = _create(client)
    _edit(client, cam, "p2_business_profile", SECTIONS[0]["content"] + ADDED)
    body = _finalise(client, cam)
    assert body["finalised_at"]
    skips = [e for e in captured_audit if e["action"] == "settings.knowledge_edits_skipped"]
    (event,) = skips
    assert event["detail"] == {"source_cam_id": cam["id"], "trigger": "finalise",
                               "reason": "knowledge_unavailable", "http_status": status}
    assert (event["entity_type"], event["entity_id"], event["entity_label"],
            event["actor"]) == ("cam", cam["id"], "", "svc")
    assert (event["case_id"], event["run_id"], event["cam_id"]) == (None, None, None)
    messages = [record.getMessage() for record in caplog.records]
    assert [m for m in messages if "knowledge edits" in m] == [
        f"knowledge edits for memo {cam['id']} were not offered (status {status})"]
    assert not any(MARKER in m or "order book" in m for m in messages)


@pytest.mark.parametrize("block, auto", [(False, True), (True, False)],
                         ids=["knowledge-base-off", "automatic-path-off"])
def test_no_offer_while_either_switch_is_off(client, monkeypatch, captured_audit, block, auto):
    monkeypatch.setattr(output_main.settings, "knowledge_block_enabled", block)
    monkeypatch.setattr(output_main.settings, "knowledge_edits_auto", auto)
    cam = _create(client)
    _edit(client, cam, "p2_business_profile", SECTIONS[0]["content"] + ADDED)
    _finalise(client, cam)
    assert client.offers == []
    assert not [e for e in captured_audit if e["action"] == "settings.knowledge_edits_skipped"]


@pytest.mark.parametrize("block, auto, offered", [(True, True, True), (False, True, False),
                                                  (True, False, False), (False, False, False)])
def test_pre_finalise_says_whether_the_edits_will_be_offered(client, monkeypatch, block, auto,
                                                             offered):
    monkeypatch.setattr(output_main.settings, "knowledge_block_enabled", block)
    monkeypatch.setattr(output_main.settings, "knowledge_edits_auto", auto)
    cam = _create(client)
    r = client.get(f"/api/cams/{cam['id']}/pre-finalise", headers=ANALYST)
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"cam_id", "status", "pending_suggestions", "blocking_reason",
                             "report", "knowledge_edits"}
    assert r.json()["knowledge_edits"] is offered


def test_the_notice_carries_the_memo_id_alone(monkeypatch, no_knowledge_edits_notice):
    """The real notice, which tests/conftest.py gives as its fixture's value."""
    notify = no_knowledge_edits_notice
    seen: list[httpx.Request] = []
    timeouts: list[float] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(202, json={"outcome": "suggested"})

    def gateway_client(settings, timeout=120.0):
        timeouts.append(timeout)
        return httpx.Client(base_url="http://gateway", transport=httpx.MockTransport(handler))

    monkeypatch.setattr(output_main, "gateway_client", gateway_client)

    def call():
        correlation.set_correlation_id("corr-example-0002")
        return notify("c-123")

    # in a copy of the context, so the id set here reaches no other test
    assert contextvars.copy_context().run(call) == 202
    (request,) = seen
    assert (request.method, request.url.path) == ("POST", "/api/knowledge/edits")
    assert json.loads(request.content) == {"cam_id": "c-123"}
    assert request.headers["authorization"].startswith("Bearer ") and timeouts == [30.0]
    assert request.headers["x-correlation-id"] == "corr-example-0002"
