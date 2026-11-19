#!/usr/bin/env python3
"""Load the Acme fixture into the database as a real case.

Running the offline pipeline once and persisting the result is what turns the static
demo into live state: the assessment run, its parameter assessments, the evidence
ledger, the confirmed financial submission and the first rating all become rows.

  python3 scripts/seed_db.py [--db PATH] [--reset]
"""
import argparse
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "fixtures"))

import acme_case as fx
from api import assessment_service, config_service, db, policy_service, repo, service
from assessment import AssessmentMode, ScriptedClient, assess_case
from config.loader import config_hash, freeze
from financials.accounts import ACCOUNTS
from financials.confirm import confirm_submission, numeric_answers
from financials.contract import parse_submission
from financials.gates import GateContext, run_gates
from ledger import (
    DocPage, Document, EvidenceItem, EvidenceKind, LedgerStore, SourceRef, SourceTier,
)
from rating_engine.models import ParameterAnswer, ParamState

SEEDED_AT = "2026-08-27T09:00:00Z"


def _expected_basis(config):
    """Derived from the model, not hardcoded -- see api.service.expected_basis."""
    declared = {p.basis for _, p in config.all_parameters if p.basis}
    return declared.pop() if len(declared) == 1 else None


def _ledger():
    store = LedgerStore()
    case = store.for_case(fx.CASE["case_id"])
    for doc in fx.DOCUMENTS:
        case.add_document(Document(
            doc["id"], fx.CASE["case_id"], fx.CASE["entity_id"], doc["doc_type"],
            doc["filename"], "sha256:%s" % doc["id"],
            reporting_date=doc.get("reporting_date"),
            period_start=doc.get("period_start"), period_end=doc.get("period_end"),
            consolidation=doc.get("consolidation")))
    for doc_id, page_no, ref_id, text in fx.PAGES:
        case.add_page(DocPage("PG-%s-%d" % (doc_id, page_no), doc_id, page_no, text))
        case.add_source_ref(SourceRef(ref_id, fx.CASE["case_id"], "doc",
                                      document_id=doc_id, page_no=page_no))
    for eid, kind, claim, quote, ref, tier, doc_type, observed in fx.EVIDENCE:
        case.add_evidence(EvidenceItem(
            eid, fx.CASE["case_id"], fx.CASE["entity_id"], EvidenceKind(kind),
            claim, quote, ref, SourceTier(tier), doc_type, observed_date=observed,
            extraction_run_id="EXR-0006"))
    return case


def seed(conn) -> str:
    case_id = fx.CASE["case_id"]
    if repo.get_case(conn, case_id):
        return case_id

    cfg_path = os.path.join(ROOT, "config", "models", "corp_v1.json")
    with open(cfg_path, encoding="utf-8") as fh:
        file_config = json.load(fh)

    # Register the file as revision 1 and version 1, then create the case under
    # whatever is EFFECTIVE. On a fresh database that is the file itself, so the
    # config hash is unchanged; once someone publishes a workbook revision or a
    # policy version, a newly seeded case picks it up. Reading the file directly
    # here instead is what would make both editors decorative.
    model_code = file_config["model_code"]
    config_service.seed_from_file(conn, model_code, file_config, SEEDED_AT)
    policy_service.seed_from_file(conn, model_code,
                                  file_config.get("prompt_policy") or {},
                                  SEEDED_AT)
    raw_config = dict(config_service.effective_config(conn, model_code,
                                                      file_config))
    policy = policy_service.effective_policy(
        conn, model_code, raw_config.get("prompt_policy"))
    if policy:
        raw_config["prompt_policy"] = policy
    config = freeze(raw_config, set(ACCOUNTS))
    ledger = _ledger()

    # The config snapshot is copied into the row, not referenced. Editing the file
    # on disk after this point cannot change what this case computes.
    db.insert(conn, "rating_case", {
        "id": case_id, "borrower_name": fx.CASE["borrower_name"],
        "reg_no": fx.CASE["entity"]["reg_no"], "entity_id": fx.CASE["entity_id"],
        "assessment_date": fx.CASE["assessment_date"],
        "model_code": config.model_code, "model_version": config.version,
        "config_hash": config.config_hash,
        "config_json": json.dumps(raw_config, sort_keys=True),
        "assessment_mode": "ai_assisted", "status": "in_assessment",
        "created_by": "seed", "created_at": SEEDED_AT,
    })

    for doc in ledger.documents():
        db.insert(conn, "document", {
            "id": doc.id, "case_id": case_id, "entity_id": doc.entity_id,
            "doc_type": doc.doc_type, "filename": doc.filename,
            "content_hash": doc.content_hash, "reporting_date": doc.reporting_date,
            "period_start": doc.period_start, "period_end": doc.period_end,
            "consolidation": doc.consolidation, "created_at": SEEDED_AT,
        })
        for page in ledger.pages(doc.id):
            db.insert(conn, "doc_page", {
                "id": page.id, "document_id": doc.id, "page_no": page.page_no,
                "text": page.text,
            })
    for ref_id in sorted(ledger.source_ref_ids()):
        ref = ledger.source_ref(ref_id)
        db.insert(conn, "source_ref", {
            "id": ref.id, "case_id": case_id, "kind": ref.kind,
            "document_id": ref.document_id, "page_no": ref.page_no,
        })
    for item in ledger.all_evidence():
        db.insert(conn, "evidence_item", {
            "id": item.id, "case_id": case_id, "entity_id": item.entity_id,
            "kind": item.kind.value, "claim_text": item.claim_text,
            "verbatim_quote": item.verbatim_quote,
            "source_ref_id": item.source_ref_id,
            "source_tier": int(item.source_tier), "doc_type": item.doc_type,
            "observed_date": item.observed_date,
            "extraction_run_id": item.extraction_run_id, "created_at": SEEDED_AT,
        })

    # ── financials: extraction proposal -> gates -> confirmation ─────────
    submission = parse_submission(fx.EXTRACTED_PROPOSAL)
    period = submission.latest
    required = set()
    for _, p in config.all_parameters:
        required |= set(p.required_accounts)
    findings = run_gates(GateContext(
        submission=submission, case_entity=fx.CASE["entity"],
        required_accounts=required, expected_basis=_expected_basis(config),
        known_source_refs=ledger.source_ref_ids(),
        assessment_date=fx.CASE["assessment_date"]))
    confirmation = confirm_submission(submission, "analyst.sshah",
                                      fx.ANALYST_CORRECTIONS)

    payload = dict(fx.EXTRACTED_PROPOSAL)
    payload["audit_opinion"] = fx.RULE_VARIABLES["audit_opinion"]
    payload["rule_variables"] = {
        k: v for k, v in fx.RULE_VARIABLES.items() if k != "audit_opinion"}
    sub_id = submission.submission_id
    db.insert(conn, "financial_submission", {
        "id": sub_id, "case_id": case_id, "document_id": submission.document_id,
        "extraction_run_id": submission.extraction_run_id,
        "payload_hash": submission.payload_hash,
        "payload_json": json.dumps(payload, sort_keys=True), "status": "confirmed",
        "validation_report_json": json.dumps([
            {"gate": f.gate, "severity": f.severity.value, "message": f.message,
             "accounts": list(f.accounts)} for f in findings]),
        "confirmed_by": confirmation.confirmed_by, "confirmed_at": SEEDED_AT,
        "created_at": SEEDED_AT,
    })
    for line in confirmation.lines:
        db.insert(conn, "financial_line", {
            "submission_id": sub_id, "case_id": case_id,
            "account_code": line.account_code, "period_start": line.period_start,
            "period_end": line.period_end, "period_type": line.period_type.value,
            "basis": line.basis.value, "audit_status": line.audit_status.value,
            "canonical_value": line.canonical_value,
            "canonical_currency": line.canonical_currency,
            "declared_scale": line.declared_scale,
            "declaration_kind": line.declaration_source.kind.value,
            "declaration_ref": line.declaration_source.source_ref_id,
            "source_ref_id": line.source_ref_id,
            "not_reported_reason": line.not_reported_reason,
            "proposed_value": line.proposed_value, "corrected_by": line.corrected_by,
        })

    # ── assessment run ───────────────────────────────────────────────────
    values = confirmation.values(period.period_end)
    params = [p for _, p in config.all_parameters]
    rule_vars = service.rule_variables(conn, case_id)
    analyst = {c: ParameterAnswer(ParamState.ANSWERED, o)
               for c, o in fx.ANALYST_ANSWERS.items()}
    client = ScriptedClient(fx.MODEL_RESPONSES, model_id="claude-sonnet-5")
    assessments = assess_case(
        config=config, raw_config=raw_config, case_ledger=ledger,
        borrower_name=fx.CASE["borrower_name"],
        assessment_date=fx.CASE["assessment_date"], client=client,
        mode=AssessmentMode.AI_ASSISTED,
        numeric_answers=numeric_answers(params, values),
        analyst_answers=analyst, rule_variables=rule_vars)

    # One copy of the persistence logic, shared with the re-assess endpoint.
    # Keeping a second copy here is how the two payload builders drifted.
    offered_ids = assessment_service._offered_ids(
        ledger, config, raw_config, fx.CASE["assessment_date"])
    run_id = assessment_service.persist_run(
        conn, case_id, config, assessments, offered_ids, "ai_assisted", "seed",
        SEEDED_AT)

    repo.record_audit(conn, case_id, "seed", "case.seeded", "case", case_id,
                      after={"parameters": len(assessments)}, at=SEEDED_AT)
    service.store_rating(conn, case_id, "seed", "seed", SEEDED_AT)
    return case_id


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None)
    ap.add_argument("--reset", action="store_true", help="delete the database first")
    args = ap.parse_args()
    path = args.db or db.DEFAULT_PATH
    if args.reset and path != ":memory:":
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(path + suffix):
                os.remove(path + suffix)
        print("removed %s" % path)
    conn = db.open_db(path)
    case_id = seed(conn)
    rating = repo.latest_rating(conn, case_id)
    print("seeded %s -> %s (publishable=%s)"
          % (case_id, rating["final_grade"], bool(rating["publishable"])))
    print("database: %s" % path)


if __name__ == "__main__":
    main()
