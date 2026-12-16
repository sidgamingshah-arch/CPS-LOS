"""The retrieval service's place in the platform: settings, capabilities, the
stack, the filing route, the audit families and the document types.

None of it fetches anything. What is pinned is everything the lookup engine
leans on and does not own:

  * every setting the contract names exists with its stated default, and the
    feed credentials are NAMES of environment variables, never values (NFR-06);
  * the four capabilities sit with the roles the contract gives them, and
    business_admin holds nothing that opens the register or the review queue —
    those name the companies the bank is examining (ADR-0016);
  * the service is registered everywhere a service is enumerated;
  * a retrieved document is filed by a SERVICE only, through the same VAF
    pipeline as an upload: stamped `retrieved`, tagged with the type the lookup
    confirmed, attributed to the party, and quarantined exactly as an upload is
    when it carries malware;
  * `retrieval.*` events are case-family and a country decision is
    configuration;
  * every kind the service can retrieve has a document type to be filed as.
"""
from __future__ import annotations

import io
import json
import pathlib
import subprocess
import sys

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from cam.common.config import Settings
from cam.common.rbac import ROLE_CAPABILITIES
from cam.services.document import main as doc_main
from cam.services.document import vaf
from tests.conftest import make_service_headers, make_user_headers

ROOT = pathlib.Path(__file__).resolve().parents[1]

RETRIEVAL_SVC = make_service_headers("retrieval")
OWNER = make_user_headers("rtv-analyst", ["analyst"])
REVIEWER = make_user_headers("rtv-reviewer", ["reviewer"])

# Distinctive, so nothing else in this module's database is mistaken for it.
BORROWER = "Halvorsen Retrieval Holdings ASA"
GUARANTOR = "Brekke Fjordline Guarantee AS"

# Amendment 1 §B: every kind and the document type it is filed as.
KIND_TO_DOCTYPE = {
    "annual_report": "annual_report", "audited_financials": "annual_report",
    "esg_report": "esg_report", "interim_report": "interim_report",
    "results_announcement": "results_announcement",
    "investor_presentation": "investor_presentation",
    "earnings_call": "earnings_call", "governance_report": "governance_report",
    "credit_rating": "credit_rating", "prospectus": "prospectus",
}
ADDED_DOCTYPES = ("interim_report", "results_announcement", "investor_presentation",
                  "earnings_call", "governance_report", "credit_rating", "prospectus",
                  "industry_report")
# Ruling R7: the sections an industry report informs. Filed under a type no
# section reads, the library's report would sit on every case and inform nothing.
INDUSTRY_SECTIONS = ("p2_business_assessment", "p2_key_risks_mitigants", "p2_financial_analysis")


# ================================================================== settings
CONTRACT_DEFAULTS = {
    "retrieval_user_agent_product": "CAM-Retrieval/1.0",
    "retrieval_contact": "",
    "retrieval_timeout_seconds": 20.0,
    "retrieval_max_document_mb": 60,
    "retrieval_min_host_interval_seconds": 1.0,
    "retrieval_terms_reread_days": 365,
    "retrieval_terms_model_floor": 0.8,
    "retrieval_use_terms_model": True,
    "retrieval_lookup_provider": "serpapi",
    "retrieval_companies_house_key_env": "COMPANIES_HOUSE_API_KEY",
    "retrieval_edinet_key_env": "EDINET_API_KEY",
    "retrieval_dart_key_env": "DART_API_KEY",
    # 400, not the contract's 120: a shorter window misses every late-June
    # March-year-end filing from late October on (see config.py)
    "retrieval_edinet_scan_days": 400,
    "retrieval_receipt_retention_days": 0,
    "retrieval_run_inline": False,
    "retrieval_demo_clear_all": None,
    # the industry library (rulings R2, R3, R5)
    "retrieval_industry_min_reports": 3,
    "retrieval_industry_max_age_years": 2,
    "retrieval_industry_queries": 3,
    "retrieval_industry_max_candidates": 8,
}


def test_every_contract_setting_exists_with_its_default():
    fields = Settings.model_fields
    got = {name: fields[name].default for name in CONTRACT_DEFAULTS if name in fields}
    assert got == CONTRACT_DEFAULTS


def test_the_service_adds_no_setting_the_contract_does_not_name():
    """`retrieval_backend` is the RAG index and predates this service; every
    other `retrieval_` setting is one the engine is written against. A setting
    added here and read nowhere is a knob an operator turns to no effect."""
    ours = {n for n in Settings.model_fields if n.startswith("retrieval_")}
    assert ours - set(CONTRACT_DEFAULTS) == {"retrieval_backend"}


def test_a_feed_credential_is_configured_by_name_only():
    """NFR-06. A field that could hold the key itself is a key that ends up in
    a settings dump, a log line or a support ticket."""
    credential_fields = [n for n in Settings.model_fields
                         if n.startswith("retrieval_") and "key" in n]
    assert credential_fields, "the feed credentials are not configurable at all"
    for name in credential_fields:
        assert name.endswith("_key_env"), name
        default = Settings.model_fields[name].default
        # the shape of an environment variable's name, not of a secret
        assert default.isupper() and default.replace("_", "").isalnum(), (name, default)


# ============================================================== capabilities
def _holders(capability: str) -> set[str]:
    return {role for role, caps in ROLE_CAPABILITIES.items() if capability in caps}


def test_the_four_capabilities_sit_with_the_contracts_roles():
    assert _holders("retrieval:run") == {"analyst", "reviewer"}
    assert _holders("retrieval:read") == {"reviewer", "auditor"}
    assert _holders("retrieval:review") == {"reviewer"}
    assert _holders("retrieval:countries") == {"business_admin"}


def test_business_admin_holds_nothing_that_reads_the_register_or_the_queue():
    """Every register row and queue item names a company the bank is examining.
    business_admin reads no case identity (ADR-0016); the per-country counts it
    does read are aggregates. Stated as "nothing but countries" rather than
    "not retrieval:read", so a fifth capability that opens the register cannot
    be handed to it without this failing."""
    retrieval_caps = {c for c in ROLE_CAPABILITIES["business_admin"]
                      if c.startswith("retrieval:")}
    assert retrieval_caps == {"retrieval:countries"}
    # ...nor does it reach either by the case-read route
    assert "case:read" not in ROLE_CAPABILITIES["business_admin"]


def test_neither_the_platform_administrator_nor_a_service_holds_any():
    """it_admin holds no read over credit at all. A service reaches the filing
    route by BEING a service — `require_service` tests the token's type, not a
    capability — so it needs none here, and holding `retrieval:review` would let
    any service token decide sites in the queue as a reviewer does."""
    for role in ("it_admin", "service"):
        assert not {c for c in ROLE_CAPABILITIES[role] if c.startswith("retrieval:")}, role


# ============================================================== registration
def _script(name: str):
    # loaded under a private name: `launch` and `run_stack` are not packages,
    # and a bare `import launch` would claim that name for the whole session
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"_rtv_{name}",
                                                  ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_stack_starts_the_service_on_its_port():
    run_stack, launch = _script("run_stack"), _script("launch")
    assert ("retrieval", "cam.services.retrieval.main:app", 8110) in run_stack.SERVICES
    ports = [p for _n, _m, p in run_stack.SERVICES]
    assert len(ports) == len(set(ports)), "two services on one port"
    # the launcher waits on exactly the ports the stack starts
    assert sorted(launch.SERVICE_PORTS) == sorted(ports)


def test_the_gateway_routes_the_prefix():
    from cam.gateway.main import DEFAULT_ROUTES
    assert DEFAULT_ROUTES["/api/retrieval"] == "http://localhost:8110"
    source = (ROOT / "src" / "cam" / "gateway" / "main.py").read_text()
    assert '"/api/retrieval": "CAM_ROUTE_RETRIEVAL"' in source


def test_compose_runs_the_service_and_routes_to_it():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    services = compose["services"]
    assert services["retrieval"]["environment"]["SERVICE_MODULE"] == \
        "cam.services.retrieval.main:app"
    assert services["gateway"]["environment"]["CAM_ROUTE_RETRIEVAL"] == "http://retrieval:8000"
    # the fetch ceiling and the filing limit are one number, read by both
    for name in ("retrieval", "document"):
        assert "CAM_RETRIEVAL_MAX_DOCUMENT_MB" in services[name]["environment"], name
    # an egress proxy must not swallow the service's own calls to the gateway
    assert "gateway" in services["retrieval"]["environment"]["NO_PROXY"]


def test_the_service_answers_its_health_check():
    import cam.services.retrieval.main as retrieval_main
    with TestClient(retrieval_main.app) as c:
        r = c.get("/healthz")
    assert r.status_code == 200 and r.json()["service"] == "retrieval"


# ================================================= the gateway's half of the gate
@pytest.fixture()
def gateway(monkeypatch):
    """The gateway with its upstream replaced, recording what it forwarded."""
    import cam.gateway.main as gw
    forwarded: list[str] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        forwarded.append(request.url.path)
        return httpx.Response(201, json={"id": "doc-x", "origin": "retrieved"})

    monkeypatch.setattr(gw, "client", httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
    gw._hits.clear()
    with TestClient(gw.app) as c:
        yield c, forwarded


@pytest.mark.parametrize("path", ["/api/cases/c1/documents/retrieved",
                                  "/api/cases/c1/documents/retrieved/"])
def test_the_gateway_refuses_a_person_on_the_filing_route(gateway, path):
    client, forwarded = gateway
    for headers in (OWNER, REVIEWER, make_user_headers("rtv-admin", ["business_admin"])):
        r = client.post(path, files={"file": ("a.txt", b"x", "text/plain")},
                        data={"meta": "{}"}, headers=headers)
        assert r.status_code == 403, (path, r.status_code, r.text)
        assert "retrieval service" in r.text
    assert forwarded == []


def test_the_gateway_forwards_the_service_and_still_serves_people_uploads(gateway):
    client, forwarded = gateway
    r = client.post("/api/cases/c1/documents/retrieved",
                    files={"file": ("a.txt", b"x", "text/plain")}, data={"meta": "{}"},
                    headers=RETRIEVAL_SVC)
    assert r.status_code == 201, r.text
    # the ordinary upload route under the same prefix is untouched
    r = client.post("/api/cases/c1/documents",
                    files={"file": ("a.txt", b"x", "text/plain")}, headers=OWNER)
    assert r.status_code == 201, r.text
    assert forwarded == ["/api/cases/c1/documents/retrieved", "/api/cases/c1/documents"]


# ======================================================= the document service
@pytest.fixture()
def docs(monkeypatch):
    # The classifier stands for the tagging service and guesses something else
    # entirely, so a test can tell the lookup's type from the classifier's.
    calls: list[str] = []

    def classify(filename, text, parties=None):
        calls.append(filename)
        return {"candidates": [], "threshold": 0.55,
                "best": {"doctype_code": "rm_email", "confidence": 0.6,
                         "needs_review": False}}

    monkeypatch.setattr(vaf, "classify_document", classify)
    monkeypatch.setattr(vaf, "fetch_rag_mode", lambda: "off")
    monkeypatch.setattr(doc_main, "fetch_published_doctype_codes",
                        lambda: {"annual_report", "investor_presentation", "rm_email"})
    with TestClient(doc_main.app) as c:
        c.classified = calls
        yield c


def _case(client) -> dict:
    r = client.post("/api/cases", json={
        "borrower_name": BORROWER, "segment": "corporate", "relationship": "ntb",
        "industry_code": "IND-SHIPPING", "has_guarantor": True, "guarantor_count": 1,
        "guarantors": [GUARANTOR]}, headers=OWNER)
    assert r.status_code == 201, r.text
    return r.json()


def _party(case: dict, kind: str) -> str:
    return next(p["id"] for p in case["parties"] if p["kind"] == kind)


def _meta(**over) -> str:
    meta = {"source_url": "https://www.halvorsen.example/investors/ar-2025.pdf",
            "lookup_id": "lkp-halvorsen-1", "kind": "annual_report",
            "doctype_code": "annual_report", "period_label": "FY2025"}
    meta.update(over)
    return json.dumps({k: v for k, v in meta.items() if v is not None})


def _file(client, case_id, filename, content, *, headers=RETRIEVAL_SVC,
          content_type="application/pdf", meta=None):
    return client.post(f"/api/cases/{case_id}/documents/retrieved",
                       files={"file": (filename, io.BytesIO(content), content_type)},
                       data={"meta": meta if meta is not None else _meta()},
                       headers=headers)


def _pdf(text: str) -> bytes:
    from fpdf import FPDF
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("helvetica", size=12)
    pdf.cell(text=text)
    return bytes(pdf.output())


def test_a_service_files_a_pdf_with_its_provenance_type_and_party(docs, captured_audit):
    case = _case(docs)
    guarantor = _party(case, "guarantor")
    content = _pdf(f"{GUARANTOR} Annual Report 2025. Independent auditor's report.")
    r = _file(docs, case["id"], "brekke-annual-report-2025.pdf", content,
              meta=_meta(party_id=guarantor))
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["origin"] == "retrieved"
    assert doc["status"] == "ready" and doc["extraction"] == "ok"
    assert doc["party_id"] == guarantor
    # the lookup's type, as a confirmed tag — and the classifier's guess is NOT
    # a second tag beside it, which would count the file under two types
    assert [(t["doctype_code"], t["source"], t["needs_review"], t["confidence"],
             t["period_label"]) for t in doc["tags"]] == \
        [("annual_report", "auto", False, None, "FY2025")]
    filed = [e for e in captured_audit if e["action"] == "document.retrieved"]
    assert len(filed) == 1 and filed[0]["case_id"] == case["id"]
    assert filed[0]["detail"]["source_url"] == "https://www.halvorsen.example/investors/ar-2025.pdf"
    assert filed[0]["detail"]["lookup_id"] == "lkp-halvorsen-1"
    assert filed[0]["detail"]["kind"] == "annual_report"
    assert filed[0]["detail"]["doctype"] == "annual_report"
    tagged = [e for e in captured_audit if e["action"] == "tag.auto_applied"]
    assert tagged and tagged[-1]["detail"]["method"] == "retrieval"


def test_a_service_files_a_text_rendering(docs):
    """A 10-K or a DART filing is HTML or XML, which VAF does not accept, so the
    engine files a .txt rendering of it. It must arrive as readable text."""
    case = _case(docs)
    rendering = (f"{BORROWER}\nInvestor presentation, first half 2026.\n"
                 "Strategic priorities and outlook.\n").encode()
    r = _file(docs, case["id"], "halvorsen-h1-2026-presentation.txt", rendering,
              content_type="text/plain",
              meta=_meta(kind="investor_presentation", doctype_code="investor_presentation",
                         period_label="H1 2026"))
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["origin"] == "retrieved" and doc["status"] == "ready"
    assert [t["doctype_code"] for t in doc["tags"]] == ["investor_presentation"]
    # no party named: the transaction as a whole, and the classifier's party
    # inference (here: none) still runs
    assert doc["party_id"] is None
    text = docs.get(f"/api/documents/{doc['id']}/text", headers=OWNER).json()["text"]
    assert "Strategic priorities" in text


@pytest.mark.parametrize("who", ["owner", "reviewer", "auditor", "business_admin"])
def test_a_person_is_refused_even_on_their_own_case(docs, who):
    case = _case(docs)
    headers = {"owner": OWNER, "reviewer": REVIEWER,
               "auditor": make_user_headers("rtv-auditor", ["auditor"]),
               "business_admin": make_user_headers("rtv-admin", ["business_admin"])}[who]
    r = _file(docs, case["id"], "ar.pdf", _pdf("Annual report"), headers=headers)
    assert r.status_code == 403, r.text
    listed = docs.get(f"/api/cases/{case['id']}/documents", headers=OWNER).json()
    assert listed == []


def test_an_upload_cannot_claim_to_have_been_retrieved(docs):
    """The provenance is real and not a person's to claim: on an upload it would
    say a permission receipt stands behind a file nobody fetched under one."""
    case = _case(docs)
    r = docs.post(f"/api/cases/{case['id']}/documents",
                  files={"file": ("ar.txt", io.BytesIO(b"Annual report"), "text/plain")},
                  data={"origin": "retrieved"}, headers=OWNER)
    assert r.status_code == 422, r.text
    assert "retrieval service" in r.json()["error"]["message"]


def test_an_infected_file_is_quarantined_exactly_as_an_upload_is(docs, captured_audit):
    case = _case(docs)
    r = _file(docs, case["id"], "halvorsen-ar-2025.txt",
              b"Annual report 2025 " + vaf.EICAR_SIGNATURE, content_type="text/plain")
    assert r.status_code == 201, r.text  # recorded, so the lookup can say why
    doc = r.json()
    assert doc["status"] == "quarantined" and doc["quarantine_reason"]
    assert doc["origin"] == "retrieved"
    assert doc["tags"] == []
    assert docs.classified == [], "a quarantined file reached the classifier"
    assert not (doc_main.settings.blob_dir / f"{doc['id']}.txt").exists()
    assert not (doc_main.settings.extract_dir / f"{doc['id']}.txt").exists()
    assert docs.get(f"/api/documents/{doc['id']}/text",
                    headers=OWNER).json()["error"]["code"] == "quarantined"
    actions = {e["action"] for e in captured_audit if e["entity_id"] == doc["id"]}
    assert actions == {"document.quarantined"}
    # ...and the trail says where the infected file came from
    quarantined = next(e for e in captured_audit if e["action"] == "document.quarantined")
    assert quarantined["detail"]["source_url"].startswith("https://www.halvorsen.example/")


def test_the_filing_limit_is_the_fetch_ceiling_not_the_upload_limit(docs, monkeypatch):
    """A large group's annual report can exceed what a browser may upload. Held to
    the upload limit, a permitted and receipted download would be quarantined
    for its size alone."""
    case = _case(docs)
    monkeypatch.setattr(vaf.settings, "max_upload_mb", 0)
    ok = _file(docs, case["id"], "ar.txt", b"Annual report 2025", content_type="text/plain")
    assert ok.json()["status"] == "ready", ok.text
    monkeypatch.setattr(doc_main.settings, "retrieval_max_document_mb", 0)
    big = _file(docs, case["id"], "ar2.txt", b"Annual report 2024", content_type="text/plain")
    assert big.json()["status"] == "quarantined"
    assert "exceeds 0 MB" in big.json()["quarantine_reason"]


def test_a_type_the_bank_has_not_published_is_not_applied(docs, captured_audit):
    """Tagged anyway, the file would be counted under a type no section reads and
    the completeness panel does not list. Untagged by the lookup, it takes the
    classifier's guess and is reviewed like any upload — and the trail says why."""
    case = _case(docs)
    r = _file(docs, case["id"], "halvorsen-call-q2.txt", b"Operator: welcome to the call.",
              content_type="text/plain",
              meta=_meta(kind="earnings_call", doctype_code="earnings_call"))
    assert r.status_code == 201, r.text
    assert [t["doctype_code"] for t in r.json()["tags"]] == ["rm_email"]
    filed = [e for e in captured_audit if e["action"] == "document.retrieved"]
    assert filed[-1]["detail"]["doctype_not_published"] == "earnings_call"


@pytest.mark.parametrize("meta, fragment", [
    ("not json", "JSON object"),
    ("[1, 2]", "JSON object"),
    (_meta(source_url=None), "source_url"),
    (_meta(source_url="ftp://files.halvorsen.example/ar.pdf"), "source_url"),
    (_meta(source_url="/investors/ar.pdf"), "source_url"),
    (_meta(lookup_id=""), "lookup_id"),
    (_meta(kind="Annual Report!"), "kind"),
    (_meta(period_label="x" * 65), "period_label"),
])
def test_meta_is_validated_before_anything_is_stored(docs, meta, fragment):
    case = _case(docs)
    r = _file(docs, case["id"], "ar.pdf", _pdf("Annual report"), meta=meta)
    assert r.status_code == 422, r.text
    assert fragment in r.json()["error"]["message"]
    assert docs.get(f"/api/cases/{case['id']}/documents", headers=OWNER).json() == []


def test_a_party_from_another_transaction_is_refused(docs):
    case, other = _case(docs), _case(docs)
    r = _file(docs, case["id"], "ar.pdf", _pdf("Annual report"),
              meta=_meta(party_id=_party(other, "guarantor")))
    assert r.status_code == 422, r.text
    assert "party" in r.json()["error"]["message"]


def test_an_unknown_case_is_not_found(docs):
    assert _file(docs, "no-such-case", "ar.pdf", _pdf("x")).status_code == 404


# ======================================================= the audit families
def test_retrieval_is_case_family_and_a_country_decision_is_configuration():
    import cam.services.audit.main as audit_main
    svc = make_service_headers("retrieval")
    auditor = make_user_headers("rtv-auditor", ["auditor"])
    rows = [
        ("retrieval.lookup_completed", "retrieval_lookup", "lkp-halvorsen-audit", "case-halvorsen"),
        ("retrieval.fallback_created", "retrieval_fallback", "fb-halvorsen-audit", "case-halvorsen"),
        ("settings.retrieval_country_updated", "retrieval_country", "NO", None),
    ]
    with TestClient(audit_main.app) as c:
        for action, etype, eid, case_id in rows:
            r = c.post("/api/audit/events", headers=svc, json={
                "action": action, "entity_type": etype, "entity_id": eid,
                "case_id": case_id, "detail": {}})
            assert r.status_code == 201, r.text

        def actions(scope: str) -> set[str]:
            got = c.get(f"/api/audit/events?scope={scope}&limit=500", headers=auditor)
            assert got.status_code == 200, got.text
            return {e["action"] for e in got.json()["events"]}

        case_family, configuration = actions("case"), actions("configuration")
    assert {"retrieval.lookup_completed", "retrieval.fallback_created"} <= case_family
    assert "settings.retrieval_country_updated" not in case_family
    assert "settings.retrieval_country_updated" in configuration
    assert not any(a.startswith("retrieval.") for a in configuration)


# ======================================================== the document types
def _seed_doctypes() -> dict[str, dict]:
    raw = json.loads((ROOT / "seed" / "doctypes.json").read_text())
    return {d["code"]: d for d in raw["doctypes"]}


def test_every_kind_has_a_document_type_to_be_filed_as():
    doctypes = _seed_doctypes()
    missing = sorted({dt for dt in KIND_TO_DOCTYPE.values()} - set(doctypes))
    assert missing == [], missing


def test_the_added_types_follow_the_files_own_shape_and_are_off_the_banks_list():
    """The bank did not name these, so they are not on its list and none is
    critical: a run must never be blocked waiting for an earnings transcript."""
    doctypes = _seed_doctypes()
    shape = list(doctypes["annual_report"])
    for code in ADDED_DOCTYPES:
        entry = doctypes[code]
        assert list(entry) == shape, code
        assert entry["on_bank_list"] is False and entry["critical"] is False, code
        assert entry["name"] and entry["synonyms"] and entry["keywords"], code


def test_the_industry_report_type_reaches_the_three_sections_it_informs():
    """R7. Each list stays sorted, which is how the file is kept and how a
    reviewer reads a diff of it, and the type reaches exactly the three
    sections the ruling names."""
    sections = {s["section_code"]: s
                for s in json.loads((ROOT / "seed" / "sections.json").read_text())}
    reading = sorted(code for code, s in sections.items()
                     if "industry_report" in s.get("source_doc_types", []))
    assert reading == sorted(INDUSTRY_SECTIONS)
    for code in INDUSTRY_SECTIONS:
        types = sections[code]["source_doc_types"]
        assert types == sorted(types), code


def test_the_industry_report_is_evidence_not_external_material():
    """The user's decision 2, amending ADR-0026 for industry reports: the fact
    extractor withholds an `external_` type, so the library's report must not
    be one, or no figure in it could be cited."""
    from cam.common.external_queries import is_external
    from cam.services.retrieval import industry
    assert industry.INDUSTRY_DOCTYPE == "industry_report"
    assert not is_external(industry.INDUSTRY_DOCTYPE)
    assert _seed_doctypes()["industry_report"]["name"] == "Industry Report"


def test_the_shipped_configuration_still_validates():
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_seed.py")],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr


# ================================================== what an operator is told
def test_the_start_script_and_the_service_tell_the_operator_to_name_a_contact(monkeypatch,
                                                                              caplog):
    """No request leaves without the operator named in the User-Agent, and no
    contact is supplied for them: one copied from an example names somebody
    else. So the operator is told, where they will see it, to set their own."""
    run_stack = _script("run_stack")
    notice = run_stack.retrieval_contact_notice({})
    assert notice and "CAM_RETRIEVAL_CONTACT" in notice
    assert run_stack.retrieval_contact_notice({"CAM_RETRIEVAL_CONTACT": "  "}) == notice
    assert run_stack.retrieval_contact_notice({"CAM_RETRIEVAL_CONTACT": "ir-desk@a.example"}) \
        is None

    import logging

    import cam.services.retrieval.main as retrieval_main
    monkeypatch.setattr(retrieval_main.settings, "retrieval_contact", "")
    with caplog.at_level(logging.WARNING, logger="cam.retrieval"):
        retrieval_main.startup()
    assert any("CAM_RETRIEVAL_CONTACT" in r.getMessage() for r in caplog.records)


def test_the_unit_file_counts_the_services_the_stack_starts():
    run_stack = _script("run_stack")
    unit = (ROOT / "deploy" / "systemd" / "cam-platform.service").read_text()
    total = len(run_stack.SERVICES)
    assert f"(gateway + {total - 1} services under one supervisor)" in unit
    assert f"run_stack spawns the {total} uvicorn processes" in unit


RETRIEVAL_OPERATOR_SETTINGS = (
    "CAM_RETRIEVAL_DEMO_CLEAR_ALL", "CAM_RETRIEVAL_CONTACT", "CAM_RETRIEVAL_LOOKUP_PROVIDER",
    "CAM_RETRIEVAL_COMPANIES_HOUSE_KEY_ENV", "CAM_RETRIEVAL_EDINET_KEY_ENV",
    "CAM_RETRIEVAL_DART_KEY_ENV", "CAM_RETRIEVAL_RECEIPT_RETENTION_DAYS")


@pytest.mark.parametrize("rel", ["deploy/systemd/cam-platform.env.example", ".env.example"])
def test_each_env_example_names_the_retrieval_settings_and_supplies_no_contact(rel):
    text = (ROOT / rel).read_text()
    for name in RETRIEVAL_OPERATOR_SETTINGS:
        assert name in text, (rel, name)
    for line in text.splitlines():
        if "CAM_RETRIEVAL_CONTACT=" in line:
            assert line.split("=", 1)[1].strip() == "", (rel, line)
        if "CAM_RETRIEVAL_DEMO_CLEAR_ALL=" in line:
            assert line.split("=", 1)[1].strip() in ("", "false"), (rel, line)
        if "_KEY_ENV=" in line and "RETRIEVAL" in line:
            # a NAME of a variable (NFR-06), never a key
            value = line.split("=", 1)[1].strip()
            assert value.isupper() and value.replace("_", "").isalnum(), (rel, line)
