#!/usr/bin/env python3
"""Build both front-end variants from web/app.template.html.

  web/index.html     LIVE. The placeholder is left as null, so the page fetches the
                     API. This is what `python3 -m api` serves at /.
  web/snapshot.html  STATIC. One case inlined, read-only. Needed because the
                     published artifact runs under a CSP that blocks fetch
                     entirely, and because it opens from disk with no server.

Both come from ONE template, and the snapshot's data comes from the SAME payload
builder the live app uses (api.view.case_payload) via a throwaway in-memory
database. There used to be a second payload builder in scripts/export_case.py; two
builders for one shape is a drift waiting to happen, and the drift showed up
immediately — the snapshot had no identity or web-candidate fields, so the page
would have told a reader the borrower identity was unconfirmed when the live app
said otherwise.
"""
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

PLACEHOLDER = "/*__CASE_DATA__*/ null"
SNAPSHOT_AT = "2026-08-27T09:00:00Z"


def snapshot_payload(with_research: bool = True) -> dict:
    """A complete case, built the way the live app builds one."""
    import web_research as web_fx
    from api import db, research_service, view
    from research import QueryBudget, ScriptedFetcher, ScriptedSearchClient, UrlPolicy
    from seed_db import seed

    conn = db.open_db(":memory:")
    case_id = seed(conn)

    if with_research:
        research_service.resolve_identity(conn, case_id, {
            "legal_name": web_fx.IDENTITY.legal_name,
            "registration_number": web_fx.IDENTITY.registration_number,
            "official_domain": web_fx.IDENTITY.official_domain,
            "registered_city": web_fx.IDENTITY.registered_city,
            "trading_names": list(web_fx.IDENTITY.trading_names),
            "former_names": list(web_fx.IDENTITY.former_names),
            "parent_name": web_fx.IDENTITY.parent_name,
            "director_names": list(web_fx.IDENTITY.director_names),
            "confirm": True,
        }, "analyst.sshah", SNAPSHOT_AT)
        research_service.run_for_parameter(
            conn, case_id, "ADVERSE_DEVELOPMENTS", "analyst.sshah", SNAPSHOT_AT,
            search_client=ScriptedSearchClient(web_fx.SEARCH_RESULTS),
            fetcher=ScriptedFetcher(web_fx.PAGES,
                                    policy=UrlPolicy(resolver=web_fx.resolver)),
            budget=QueryBudget())

    if with_research:
        # Decide two parameters so the coherence rules have something to catch,
        # then adjudicate — otherwise the pane would be empty in the snapshot.
        import acme_case as case_fx
        from api import adjudication_service, service as api_service
        from assessment import ScriptedClient
        api_service.record_decision(conn, case_id, "GOVERNANCE", "modify", "C",
                                    "analyst.sshah", "", SNAPSHOT_AT)
        api_service.record_decision(conn, case_id, "MANAGEMENT_EXPERIENCE",
                                    "modify", "A", "analyst.sshah", "", SNAPSHOT_AT)
        adjudication_service.run(
            conn, case_id, "analyst.sshah", SNAPSHOT_AT,
            client=ScriptedClient({"": case_fx.ADJUDICATION_RESPONSE},
                                  model_id="claude-sonnet-5"))

    payload = view.case_payload(conn, case_id)
    payload["mode"] = "snapshot"
    conn.close()
    return payload


def main(argv):
    template_path = os.path.join(ROOT, "web", "app.template.html")
    with open(template_path, encoding="utf-8") as fh:
        template = fh.read()
    if PLACEHOLDER not in template:
        raise SystemExit("placeholder %r not found in the template" % PLACEHOLDER)

    live = os.path.join(ROOT, "web", "index.html")
    with open(live, "w", encoding="utf-8") as fh:
        fh.write(template)                  # placeholder untouched -> LIVE mode

    payload = snapshot_payload(with_research="--no-research" not in argv)
    data = json.dumps(payload, separators=(",", ":"), sort_keys=True, default=str)
    # </script> inside a JSON string would terminate the script block early.
    html = template.replace(PLACEHOLDER, data.replace("</", "<\\/"))

    snapshot = os.path.join(ROOT, "web", "snapshot.html")
    with open(snapshot, "w", encoding="utf-8") as fh:
        fh.write(html)

    print("wrote %s (%.1f KB, live)" % (live, len(template) / 1024))
    print("wrote %s (%.1f KB, static; data %.1f KB)"
          % (snapshot, len(html) / 1024, len(data) / 1024))
    print("  identity confirmed: %s" % bool((payload.get("identity") or {})
                                            .get("confirmed")))
    print("  web candidates:     %d" % len(payload.get("web_candidates") or []))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
