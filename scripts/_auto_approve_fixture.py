#!/usr/bin/env python3
"""
A browser suite's fixture (frontend/e2e/auto_decision_ui.mjs): one AUTOMATED CONDITIONAL_APPROVE on the integrated
stack, made through the gateway with scripts/_auto_decision_harness.py (an APPROVE_AND_DECLINE pack after its
DECLINE_ONLY run, a scheme-scoped ELIGIBILITY_POLICY, a deal every evidence item holds for, routed by credit ops).
The AUTO_DECISION_POLICY is restored to OFF and the eligibility policy retired before it exits. Prints one JSON line:
{"reference": ..., "decisionId": ..., "outcome": ..., "packCode": ...} (or {"error": ...} with exit 1).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
import _auto_decision_harness as A  # noqa: E402

CONDS = [{"code": "STD_INSURANCE", "title": "Insurance of the financed assets", "mandatory": True}]


def main():
    scheme = A.SCHEME + "UI"
    key = None
    try:
        key = A.with_eligibility_policy(scheme)
        A.activate_policy("APPROVE_AND_DECLINE", A.policy("APPROVE_AND_DECLINE",
                                                          schemes=[A.scheme(scheme, conditions=CONDS)]))
        ref = A.make_ready_deal("W3BUI", scheme=scheme)
        d = H.must(*H.call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), "route")
        out = {"reference": ref, "decisionId": d.get("id"), "outcome": d.get("outcome"),
               "decisionMode": d.get("decisionMode"), "packCode": A.CODE}
        print(json.dumps(out), flush=True)
        return 0 if d.get("decisionMode") == "AUTOMATED" else 1
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": f"{type(e).__name__}: {e}"}), flush=True)
        return 1
    finally:
        A.restore_off()
        if key:
            A.retire_eligibility(key)


if __name__ == "__main__":

    sys.exit(main())
