#!/usr/bin/env python3
"""Fixture for frontend/e2e/channel_intake_ui.mjs (Theme I): a run-unique ONLINE API client delivers ONE application
for a new customer and asks once for an instant decision (instant decision off, so the request is recorded and
refused); then the shipped ONLINE policy is restored and the client revoked. Prints one JSON line:
{"applicationRef", "externalRef", "counterpartyRef", "counterpartyId", "legacyRef"}, and one REVOKE line
{"clientId", "ok", "error"} for the client's revocation."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
import e2e_channel_intake as CI  # noqa: E402


def main():
    seeded = (CI.active("CHANNEL_INTAKE_POLICY", "ONLINE") or {}).get("payload")
    try:
        tok = CI.client(CI.ONLINE_ID)
        CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", CI.policy([CI.ONLINE_P]), "ui fixture")
        env = CI.envelope("ONLINE", f"UI-{CI.RUN}", CI.customer(f"Browser Looms {CI.RUN} Pvt Ltd",
                                                                pan=f"AAACU{CI.RUN[-4:]}B"))
        st, a = CI.deliver(env, token=tok)
        if st != 200:
            raise SystemExit(f"delivery failed: {st} {a}")
        ref = a["channelView"]["applicationRef"]
        CI.call("POST", f"/decision/api/channel-decisions/{CI.q(ref)}", None, token=tok)
        app = CI.app_of(ref)
        cp = CI.cp_by_ref(app["counterpartyRef"])
        # A person's deal with no channel (the column reads Not stated for it).
        legacy = H.make_deal(H.make_cp(f"UiNoChannel{CI.RUN[-4:]}", "rm.user", segment="SME"), rated=False)
        print(json.dumps({"applicationRef": ref, "externalRef": f"UI-{CI.RUN}", "counterpartyRef": cp["reference"],
                          "counterpartyId": cp["id"], "legacyRef": legacy}))
    finally:
        try:
            if seeded is not None:
                CI.put_master("CHANNEL_INTAKE_POLICY", "ONLINE", seeded, "ui fixture: restore")
        finally:
            # Review fix a-r4-5: the revocation is checked, and reported on one REVOKE line (not starting with "{", so
            # never taken for the fixture's answer) that the browser suite checks.
            ok, error = False, None
            try:
                ok = CI.revoke(CI.ONLINE_ID)
            except BaseException as e:  # noqa: BLE001 - reported on the REVOKE line
                error = repr(e)
            print("REVOKE " + json.dumps({"clientId": CI.ONLINE_ID, "ok": ok, "error": error}), flush=True)


if __name__ == "__main__":
    main()
