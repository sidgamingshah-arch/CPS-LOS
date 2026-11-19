"""The doubles the long-document tests share (D-19).

A case whose documents are synthetic and long, a template whose sections use
them, and a recording double of every genai call the worker makes, the reading
call included. The reading double reads a part the way genai's offline
stand-in does: a sentence with a figure goes to every section whose focus
shares a word with it, placed on the page of the nearest marker before it.
Synthetic text and invented names only (Example Fabrikam Holdings, Northwind,
Test Person); no model is called.
"""
from __future__ import annotations

import hashlib
import re
import uuid

import pytest

from cam.common.errors import ApiError
from cam.services.orchestration import resolver, worker

FILLER = ("This placeholder page tells the story of the Example Fabrikam Holdings family "
          "of companies in plain words, with nothing on it that a memo would use. ")

# One sentence per section, each with a figure and a word of that section's focus.
FACTS = {
    "financial_analysis": "Revenue for the year was 4,210 crore against 3,760 crore before.",
    "security": "The facility is secured by a first charge over the Northwind plant worth 1,250 crore.",
    "management": "The board has 9 directors and Test Person has led the management since 2019.",
    "liquidity": "Cash and bank balances stood at 310 crore with a current ratio of 1.4 times.",
    "key_risks": "Litigation of 75 crore is pending and a risk of further claims remains.",
}

SECTION_SPECS = [
    ("financial_analysis", "Financial Analysis",
     "Analyse revenue, EBITDA margin, net profit, total debt and interest cover."),
    ("security", "Security and Facilities",
     "Describe the security, the charge and the collateral for the facility."),
    ("management", "Management and Governance",
     "Describe the board, the directors and the management team."),
    ("liquidity", "Liquidity",
     "Assess cash, bank balances, the current ratio and working capital."),
    ("key_risks", "Key Risks", "Set out the key risks, litigation and contingent claims."),
]


def section(code: str, name: str, prompt: str, doctypes: list[str], order: int, **extra) -> dict:
    return {"order": order, "section_code": code, "mandatory": True, "include_if_doctype": None,
            "length_guidance": "", "fixed_format": False, **extra,
            "prompt": {"key": code, "version": 1, "payload": {
                "section_code": code, "section_name": name, "prompt_text": prompt,
                "source_doc_types": doctypes, "uses_industry_kpis": False}}}


def template(sections: list[dict], **settings) -> dict:
    return {"template_key": "long-docs", "template_version": 1,
            "template": {"name": "Long documents", "segment": "corporate",
                         "relationship": "etb", "template_instructions": "",
                         "required_doc_types": []},
            "global_rules": {"prompt_key": "global_standing_rules", "version": 1,
                             "prompt_text": "Never speculate."},
            "sections": sections,
            "doctype_master_versions": {},
            "settings": {"consistency_scope": "per_section", **settings}}


def five_sections(doctypes=("annual_report",)) -> list[dict]:
    return [section(code, name, prompt, list(doctypes), i + 1)
            for i, (code, name, prompt) in enumerate(SECTION_SPECS)]


def report(pages: int, page_chars: int = 3_000, facts: dict[int, str] | None = None,
           filler: str = FILLER, labels: dict[int, str] | None = None
           ) -> tuple[str, list[dict]]:
    """A synthetic paged report and its page map: `pages` pages of filler of
    about `page_chars` characters each, with `facts[n]` opening page n."""
    facts = facts or {}
    labels = labels or {}
    pieces: list[str] = []
    page_map: list[dict] = []
    at = 0
    for n in range(1, pages + 1):
        body = (facts[n] + " ") if n in facts else ""
        while len(body) < page_chars - len(filler):
            body += filler
        body = body.rstrip() + "\n"
        page_map.append({"n": n, "label": labels.get(n, ""), "char_start": at})
        pieces.append(body)
        at += len(body)
    return "".join(pieces), page_map


def plain(chars: int, facts: list[str] | None = None, tag: str = "") -> str:
    """A synthetic document with no pages: paragraphs of filler with the given
    sentences spread through it. `tag` makes two such documents differ."""
    facts = list(facts or [])
    paras: list[str] = [f"Placeholder note {tag}."] if tag else []
    total = len(paras[0]) + 2 if tag else 0
    i = 0
    while total < chars:
        para = FILLER * 6
        if facts and i % 7 == 3:
            para = facts.pop(0) + " " + para
        paras.append(para.strip())
        total += len(paras[-1]) + 2
        i += 1
    return "\n\n".join(paras)[:chars]


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD = re.compile(r"[a-z]{4,}")


def read_like_the_stand_in(payload: dict) -> dict:
    """What genai's reading route answers, the offline way: for each section,
    the sentences of the part with a figure that share a word of at least four
    letters with its focus, each placed on the page (or passage) of the last
    marker at or before it."""
    text = payload["text"]
    marks = sorted(payload.get("marks") or [], key=lambda m: m["offset"])
    limit = int(payload.get("max_facts_per_section") or 12)
    out: dict[str, dict] = {}
    sentences = []
    pos = 0
    for piece in _SENTENCE.split(text):
        start = text.find(piece, pos)
        if start < 0:
            continue
        pos = start + len(piece)
        if 15 <= len(piece) <= 240 and re.search(r"\d", piece):
            sentences.append((start, piece.strip()))
    for sec in payload["sections"]:
        focus = {w for w in _WORD.findall((sec.get("focus") or "").lower())}
        mine = [(s, p) for s, p in sentences
                if focus & set(_WORD.findall(p.lower()))]
        facts, pages = [], {}
        for start, piece in mine[:limit]:
            mark = None
            for m in marks:
                if m["offset"] <= start:
                    mark = m
            fact = {"item": piece[:80], "value": re.search(r"[\d][\d,.]*", piece).group(0),
                    "unit": "", "period": "", "quote": piece[:160], "page": None}
            if mark is not None and mark["kind"] == "page":
                fact["page"] = mark["n"]
                if mark.get("label"):
                    fact["page_label"] = mark["label"]
            elif mark is not None:
                fact["passage"] = mark["n"]
                fact.pop("page")
            facts.append(fact)
            key = fact.get("page") or fact.get("passage")
            if key:
                pages[key] = 1.0
        out[sec["code"]] = {"facts": facts, "more": len(mine) > limit,
                            "pages": [{"page": k, "score": v} for k, v in pages.items()]}
    return {"sections": out, "missing_codes": [], "facts_dropped": 0, "codes_dropped": 0,
            "pages_dropped": 0, "parse_ok": True, "model": "mock-cam-composer-v1",
            "usage": {"input_tokens": len(text) // 4, "output_tokens": 50}, "offline": True}


class Case:
    """The synthetic case: its id, documents and their extracts."""

    def __init__(self):
        self.id = f"case-{uuid.uuid4().hex[:10]}"
        self.docs: list[dict] = []
        self.extracts: dict[str, dict] = {}

    def add(self, doc_id: str, doctype: str, text: str, page_map=None, *, label: str = "",
            filename: str = "", status: str = "ready", listed_chars: bool = True,
            cuts=None, empty_pages=None, no_text_reason=None, party_id: str = "") -> dict:
        digest = sha(text) if text else None
        doc = {"id": doc_id, "filename": filename or f"{doc_id}.pdf", "status": status,
               "sha256": digest or doc_id, "party_id": party_id or None,
               "tags": [{"doctype_code": doctype, "period_label": label or None,
                         "seq_order": len(self.docs)}],
               "text_chars": len(text) if listed_chars else None,
               "extract_sha256": digest, "extract_cuts": list(cuts or []),
               "empty_pages": list(empty_pages or []), "no_text_reason": no_text_reason}
        self.docs.append(doc)
        self.extracts[doc_id] = {"text": text, "page_map": list(page_map or []),
                                 "text_chars": len(text), "extract_cuts": list(cuts or []),
                                 "empty_pages": list(empty_pages or []), "sha256": digest,
                                 "no_text_reason": no_text_reason}
        return doc

    def change(self, doc_id: str, text: str, page_map=None) -> None:
        """The stored extract of a document changes under the same id."""
        self.extracts[doc_id] = {**self.extracts[doc_id], "text": text,
                                 "page_map": list(page_map or []), "text_chars": len(text),
                                 "sha256": sha(text)}
        for doc in self.docs:
            if doc["id"] == doc_id:
                doc.update({"text_chars": len(text), "extract_sha256": sha(text)})


class Recorder:
    """Every genai call the worker makes, in order, and what each answered."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.read_answer = read_like_the_stand_in
        self.extract_facts: list[dict] = []
        self.generate_answer = None
        self.extract_answer = None

    def of(self, agent: str) -> list[dict]:
        return [p for a, p in self.calls if a == agent]

    def agents(self) -> list[str]:
        return [a for a, _p in self.calls]


@pytest.fixture
def recorded(monkeypatch):
    """The recording double: every genai call the worker makes is recorded as
    `(agent, payload)` and answered offline; the case's documents are served
    with their page maps, cuts and image pages."""
    case = Case()
    rec = Recorder()
    state = {"template": template(five_sections()), "case": case, "rec": rec}

    def extract(payload):
        rec.calls.append(("extraction", payload))
        if rec.extract_answer is not None:
            return rec.extract_answer(payload)
        return {"facts": list(rec.extract_facts), "parse_ok": True,
                "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 40, "output_tokens": 20}}

    def generate(payload):
        rec.calls.append(("generate", payload))
        if rec.generate_answer is not None:
            return rec.generate_answer(payload)
        return {"content": "A synthetic draft.", "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 100, "output_tokens": 50},
                "untraceable_numbers": []}

    def materiality(payload):
        rec.calls.append(("materiality", payload))
        return {"passed": True, "omissions": [], "flags": [], "notes": "covered",
                "model": "mock-cam-composer-v1", "usage": {}}

    def consistency(payload):
        rec.calls.append(("consistency", payload))
        return {"passed": True, "inconsistencies": [], "notes": "aligned",
                "model": "mock-cam-composer-v1", "usage": {}}

    def reconcile(payload):
        rec.calls.append(("reconcile", payload))
        return {"sections": [{"section_code": s["section_code"],
                              "subject": s.get("subject_name") or "", "consistent": True,
                              "issues": [], "guidance": ""} for s in payload["sections"]],
                "parse_ok": True, "notes": "aligned", "model": "mock-cam-composer-v1",
                "usage": {}}

    def read_part(payload):
        rec.calls.append(("read", payload))
        return rec.read_answer(payload)

    def document_extract(doc_id):
        if doc_id not in case.extracts:
            raise ApiError(404, "not_found", "document not found")
        return dict(case.extracts[doc_id])

    def document_text(doc_id):
        return document_extract(doc_id)["text"]

    created_cams: list[dict] = []

    def create_cam(payload):
        cam = {"id": f"cam-{uuid.uuid4().hex[:8]}", **payload,
               "sections": [{**s, "id": f"os-{s['section_code']}"} for s in payload["sections"]]}
        created_cams.append(cam)
        return cam

    monkeypatch.setattr(resolver, "genai_extract", extract)
    monkeypatch.setattr(resolver, "genai_generate", generate)
    monkeypatch.setattr(resolver, "genai_materiality", materiality)
    monkeypatch.setattr(resolver, "genai_consistency", consistency)
    monkeypatch.setattr(resolver, "genai_reconcile", reconcile)
    monkeypatch.setattr(resolver, "genai_read_part", read_part, raising=False)
    monkeypatch.setattr(resolver, "fetch_document_extract", document_extract, raising=False)
    monkeypatch.setattr(resolver, "fetch_document_text", document_text)
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_axes: state["template"])
    monkeypatch.setattr(resolver, "fetch_kpi_set", lambda c: {
        "industry": {"industry_code": "steel", "industry_name": "Steel"},
        "kpi_set_version": 1, "kpis": []})
    monkeypatch.setattr(resolver, "fetch_case", lambda c: {
        "id": case.id, "borrower_name": "Example Fabrikam Holdings", "segment": "corporate",
        "relationship": "etb", "industry_code": "steel", "created_by": "analyst1",
        "status": "open"})
    monkeypatch.setattr(resolver, "fetch_case_documents", lambda c: [dict(d) for d in case.docs])
    monkeypatch.setattr(resolver, "retrieve_chunks",
                        lambda ids, q, k, mode="embedding": {"results": []})
    monkeypatch.setattr(resolver, "fetch_settings", lambda: {})
    monkeypatch.setattr(resolver, "fetch_checklist", lambda country, products, industry: {
        "policy_items": [], "rac_criteria": [], "master_versions": {}, "empty": True})
    monkeypatch.setattr(resolver, "fetch_user_preferences", lambda h: {
        "tonality": "crisp", "structure_bias": "paragraphs", "table_usage": "auto",
        "length": "standard", "scope": "user"})
    monkeypatch.setattr(resolver, "create_cam", create_cam)
    monkeypatch.setattr(resolver, "fetch_cam", lambda cid: created_cams[-1])
    monkeypatch.setattr(resolver, "push_section_version", lambda cam_id, sid, content: None)
    monkeypatch.setattr(resolver, "fetch_genai_config",
                        lambda: {"provider": "mock", "model": "mock-cam-composer-v1",
                                 "embed_provider": "mock"}, raising=False)
    worker._runs_cache["value"] = None
    worker._email_cache["value"] = None
    monkeypatch.setattr(worker, "_EMAIL_DISPATCH_SYNC", True)
    state["cams"] = created_cams
    return state


def start_run(client, headers, state) -> dict:
    resp = client.post("/api/runs", json={"case_id": state["case"].id,
                                          "template_key": "long-docs",
                                          "proceed_with_gaps": True}, headers=headers)
    assert resp.status_code == 202, resp.text
    return resp.json()


def jobs_of(run_id: str, kind: str | None = None) -> list:
    from cam.services.orchestration import main as orch
    from cam.services.orchestration.models import SectionJob
    from sqlalchemy import select
    with orch.SessionLocal() as db:
        rows = list(db.scalars(select(SectionJob).where(SectionJob.run_id == run_id)).all())
        for r in rows:
            db.expunge(r)
    return [r for r in rows if kind is None or r.kind == kind]


def job_of(run_id: str, code: str):
    return next(j for j in jobs_of(run_id) if j.section_code == code and j.kind != "reading")


def events(captured, action: str, run_id: str | None = None) -> list[dict]:
    return [e for e in captured if e["action"] == action
            and (run_id is None or e.get("run_id") == run_id)]


def extraction_step(job) -> dict:
    return next(t for t in job.agent_trace if t.get("agent") == "extraction")


def calls_for(rec: Recorder, agent: str, code: str) -> list[dict]:
    """The calls of one agent for one section, by its prompt's section name."""
    name = next(n for c, n, _p in SECTION_SPECS if c == code) if code in FACTS else code
    out = []
    for payload in rec.of(agent):
        layers = payload.get("layers") or {}
        prompt = layers.get("section_prompt") or payload.get("section_prompt") or ""
        if payload.get("section_name") == name or name in str(payload.get("section", "")) \
                or prompt == _prompt_of(code):
            out.append(payload)
    return out


def _prompt_of(code: str) -> str:
    return next((p for c, _n, p in SECTION_SPECS if c == code), "")


def unwrap(err: Exception) -> str:  # pragma: no cover - debugging aid
    return f"{type(err).__name__}: {err}"
