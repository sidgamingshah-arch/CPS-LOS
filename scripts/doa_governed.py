"""
The DOA_MATRIX shape config-service's DoaMatrixValidator accepts (P0-3a), for the suites that author a
transient DOA_MATRIX and restore the seeded one afterwards (e2e_decisioning, e2e_coi,
e2e_rationale_precedent, e2e_doa_matrix_validation).

A v1-shaped pack (no declared currency; CREDIT_COMMITTEE / BOARD_COMMITTEE declaring no committee) can no
longer be AUTHORED — a draft of it is a 400 — so "restore the seeded pack" now means "re-author it in the
validator's form", which routes every CREDIT DECISION byte-identically:

  * the currency added is the jurisdiction default decision-service already converts into
    (helix.decision.doa.jurisdiction-currency: IN-RBI=INR, AE-CBUAE=AED), so the routed exposure is the same
    figure (only matrixCurrencySource reads PACK instead of JURISDICTION_DEFAULT);
  * the committee-class tiers declare committee + quorum max(2, declared) — exactly what DoaRouter's
    committee-class invariant already enforces for a credit decision (quorum = max(2, declared, default)).

Thresholds, grades, authorities, labels and every other key are left exactly as they were. Idempotent.
"""
import copy

COMMITTEE_CLASS = ("CREDIT_COMMITTEE", "BOARD_COMMITTEE")
JURISDICTION_CURRENCY = {"IN-RBI": "INR", "AE-CBUAE": "AED"}


def governed(payload, jurisdiction="IN-RBI"):
    p = copy.deepcopy(payload or {})
    if not (p.get("currency") or p.get("matrix_currency")):
        p["currency"] = JURISDICTION_CURRENCY.get(jurisdiction, "INR")
    for lv in p.get("levels") or []:
        if str(lv.get("authority")) in COMMITTEE_CLASS:
            lv["committee"] = True
            try:
                declared = int(lv.get("quorum") or 0)
            except (TypeError, ValueError):
                declared = 0
            lv["quorum"] = max(2, declared)
    return p


def routing_keys(payload):
    """The keys a tier routes on, per level — what 'restored' must leave identical."""
    return [(float(lv.get("max_amount")), str(lv.get("min_grade")), str(lv.get("authority")))
            for lv in (payload or {}).get("levels") or []]


def is_restored(active_payload, original_payload, jurisdiction="IN-RBI"):
    """The active pack is the original in the validator's form (or the original itself, pre-validator)."""
    return active_payload == governed(original_payload, jurisdiction) or active_payload == original_payload
