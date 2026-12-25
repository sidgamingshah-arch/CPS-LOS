"""python3 -m api  [--host H] [--port P] [--db PATH] [--seed] [--cps-embedded]"""
import argparse
import os
import secrets
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import auth, db, server  # noqa: E402


#: Fixed, printed, and in the repository. That is the opposite of what
#: --dev-users does, and the reason it is a SEPARATE flag rather than a change
#: to that one: the old comment there -- "a fixed default password in a
#: repository is how a dev convenience becomes a production credential" -- is
#: still true. What makes this safe is not the password, it is the loopback
#: check below. A demo is a thing you hand to somebody standing next to you.
#:
#: Twelve characters minimum, because api/auth.py enforces that on every
#: account and a demo account is not exempt from the rules the app states.
DEMO_PASSWORD = "demo-workbench"
DEMO_USERS = (
    ("analyst.demo", ["analyst"]),
    ("approver.demo", ["analyst", "approver"]),
    ("admin.demo", ["admin"]),
)

#: Bound here and nowhere else, so "is this loopback" has one answer.
LOOPBACK = {"127.0.0.1", "::1", "localhost"}

_TRUE = ("1", "true", "yes", "on")
_FALSE = ("", "0", "false", "no", "off")


def _env_flag(name: str) -> bool:
    """A boolean environment variable, refused when it is neither.

    `CPS_EMBEDDED=enabled` silently meaning "off" would leave a deployment
    answering 401 to every CPS call with nothing to say why; silently meaning
    "on" would switch on header trust nobody asked for.
    """
    raw = (os.environ.get(name) or "").strip().lower()
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise SystemExit("%s=%r is not a boolean. Use 1 or 0." % (name, raw))


def _csv(raw):
    return [part.strip() for part in str(raw or "").split(",") if part.strip()]


def main():
    ap = argparse.ArgumentParser(prog="api", description="Credit rating workbench")
    ap.add_argument("--host", default="127.0.0.1",
                    help="bind address (default 127.0.0.1; this app has no auth)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--db", default=None, help="sqlite path (default var/workbench.db)")
    ap.add_argument("--seed", action="store_true",
                    help="load the Acme fixture case if the database is empty")
    ap.add_argument("--dev-users", action="store_true",
                    help="create analyst/approver/admin accounts with generated "
                         "passwords, printed once at startup")
    ap.add_argument("--demo-users", action="store_true",
                    help="create analyst.demo / approver.demo / admin.demo, "
                         "all with the FIXED password '%s'. For a demo you "
                         "can hand to somebody; refused unless the server is "
                         "bound to loopback" % DEMO_PASSWORD)
    ap.add_argument("--web-fixtures", action="store_true",
                    help="wire the scripted SEARCH provider, so the research "
                         "endpoints work offline with the fixture pages. This "
                         "no longer touches the assessment client -- see "
                         "--fixture-llm")
    ap.add_argument("--fixture-llm", action="store_true",
                    help="wire the scripted assessment and coherence clients. "
                         "They answer five CORPORATE parameter codes offline "
                         "and NOTHING else, so they cannot score an SME case")
    ap.add_argument("--anthropic", action="store_true",
                    help="wire the LIVE Anthropic client for assessment and "
                         "coherence, reading the key from ANTHROPIC_API_KEY. "
                         "Real calls, real money: one per parameter per run")
    ap.add_argument("--model", default=None,
                    help="model id for --anthropic (default %s)"
                         % "claude-opus-5")
    ap.add_argument("--openrouter", action="store_true",
                    help="wire the LIVE OpenRouter client for assessment and "
                         "coherence, reading the key from OPENROUTER_API_KEY. "
                         "Requires --openrouter-model")
    ap.add_argument("--openrouter-model", default=None,
                    help="model id for --openrouter, e.g. "
                         "'deepseek/deepseek-chat-v3-0324:free'. No default: "
                         "the model has to support TOOL CALLING, and many "
                         "free ones do not")
    ap.add_argument("--openai-compatible", action="store_true",
                    help="wire an OpenAI-compatible chat endpoint the bank runs "
                         "(a local model server) for assessment and coherence. "
                         "Settings from the environment only: "
                         "AUTOSCORING_LLM_BASE_URL, AUTOSCORING_LLM_MODEL and "
                         "AUTOSCORING_LLM_MODEL_LABEL (required); "
                         "AUTOSCORING_LLM_API_KEY, AUTOSCORING_LLM_CA_BUNDLE, "
                         "AUTOSCORING_LLM_TIMEOUT_SECONDS and "
                         "AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS (default "
                         "loopback) optional. Only a listed host is called")
    ap.add_argument("--fixture-ocr", action="store_true",
                    help="wire the SCRIPTED OCR provider, so the scanned-page "
                         "path can be exercised offline. It reads the fixture "
                         "pages and nothing else -- no OCR engine ships with "
                         "this app, and without a provider a scanned page is "
                         "refused by name (which is the default)")
    ap.add_argument("--serpapi", action="store_true",
                    help="wire the LIVE SerpApi provider, reading the key from "
                         "SERPAPI_API_KEY. Real queries, real money, real "
                         "fetches of third-party pages")
    ap.add_argument("--search-budget-per-case", type=int, default=40,
                    help="provider queries one case may spend (default 40)")
    ap.add_argument("--search-budget-per-day", type=int, default=2000,
                    help="provider queries this process may spend (default 2000)")
    ap.add_argument("--cps-embedded", action="store_true",
                    help="run as a built-in CPS service (also CPS_EMBEDDED=1): "
                         "trust the X-Actor header for the acting principal, "
                         "as every CPS service does, with roles from "
                         "X-CPS-Roles; accept the configured CPS host names. "
                         "Requests without X-Actor still need a session")
    ap.add_argument("--allowed-hosts", default=None,
                    help="embedded only: comma-separated Host names to answer "
                         "(also CPS_AUTOSCORING_ALLOWED_HOSTS; default %s)"
                         % ",".join(server.CPS_DEFAULT_HOSTS))
    ap.add_argument("--cps-default-roles", default=None,
                    help="embedded only: roles for an X-Actor principal that "
                         "sends no X-CPS-Roles (also "
                         "CPS_AUTOSCORING_DEFAULT_ROLES; default %s)"
                         % ",".join(server.CPS_DEFAULT_ROLES))
    args = ap.parse_args()

    embedded = args.cps_embedded or _env_flag("CPS_EMBEDDED")
    if not embedded and (args.allowed_hosts or args.cps_default_roles):
        ap.error("--allowed-hosts and --cps-default-roles only apply with "
                 "--cps-embedded (or CPS_EMBEDDED=1). Standalone, the server "
                 "answers to loopback names only and authenticates by session.")
    if embedded:
        # Before the database is opened or seeded, so a bad list fails with
        # no side effect.
        try:
            server.set_cps_embedded(
                _csv(args.allowed_hosts
                     or os.environ.get("CPS_AUTOSCORING_ALLOWED_HOSTS")) or None,
                _csv(args.cps_default_roles
                     or os.environ.get("CPS_AUTOSCORING_DEFAULT_ROLES")) or None)
        except ValueError as exc:
            raise SystemExit("CPS embedded mode: %s" % exc)

    if args.serpapi and args.web_fixtures:
        ap.error("--serpapi and --web-fixtures both wire the search provider. "
                 "Pick one: the fixtures are offline, SerpApi is live.")
    wired = [name for name, on in (("--anthropic", args.anthropic),
                                   ("--openrouter", args.openrouter),
                                   ("--openai-compatible", args.openai_compatible),
                                   ("--fixture-llm", args.fixture_llm)) if on]
    if len(wired) > 1:
        ap.error("%s all wire the assessment client. Pick one: the fixtures "
                 "answer five CORPORATE parameter codes offline and nothing "
                 "else, so they cannot score an SME case; the other two are "
                 "live." % " and ".join(wired))
    if args.openrouter and not args.openrouter_model:
        ap.error("--openrouter needs --openrouter-model. There is no default: "
                 "OpenRouter serves hundreds of models, the assessment needs "
                 "one that supports TOOL CALLING, and picking one here would "
                 "be inventing a house choice.")

    conn = db.open_db(args.db)
    count = conn.execute("SELECT COUNT(*) AS n FROM rating_case").fetchone()["n"]
    if args.seed and count == 0:
        from scripts.seed_db import seed
        case_id = seed(conn)
        print("seeded case %s" % case_id)
    elif count == 0:
        print("database is empty -- run with --seed, or python3 scripts/seed_db.py")
    if args.demo_users and args.host not in LOOPBACK:
        # The whole safety argument for a fixed password is that nobody else
        # can reach it. Refused rather than warned: a warning scrolls past and
        # the credential stays live, and this one is printed in a README.
        conn.close()
        ap.error("--demo-users uses a FIXED password that is written down in "
                 "the repository, so it is only allowed on loopback. This "
                 "server is bound to %s. Use --dev-users, which generates a "
                 "password per run, or bind to 127.0.0.1." % args.host)

    if args.demo_users:
        # Printed EVERY run, not once. A generated password is a secret worth
        # showing once; this one is not a secret, and hiding it after the first
        # run would only mean somebody has to read the source to find it.
        print("\n  demo accounts -- fixed password, loopback only:")
        for username, roles in DEMO_USERS:
            if auth.by_username(conn, username) is None:
                auth.create_user(conn, username, DEMO_PASSWORD, roles,
                                 created_by="startup")
            print("    %-16s %-16s %s"
                  % (username, DEMO_PASSWORD, ",".join(roles)))
        print("    Not a production credential. `--dev-users` generates one "
              "per run instead.")
        print()
        # Shown on the sign-in screen too, so a demo does not start with
        # "now go and read the terminal I started this in".
        server.set_demo_credentials(DEMO_USERS, DEMO_PASSWORD)

    if args.dev_users or (args.seed and not auth.list_users(conn)):
        # Printed once, never stored in plaintext, and regenerated on every run.
        # A fixed default password in a repository is how a dev convenience
        # becomes a production credential.
        print("\n  development accounts (passwords shown once):")
        for username, roles in (("analyst.dev", [auth.ANALYST]),
                                ("approver.dev", [auth.ANALYST, auth.APPROVER]),
                                ("admin.dev", [auth.ADMIN])):
            if auth.by_username(conn, username):
                continue
            password = secrets.token_urlsafe(18)
            auth.create_user(conn, username, password, roles,
                             created_by="startup")
            print("    %-14s %-28s %s" % (username, password, ",".join(roles)))
        print()
    conn.close()

    if args.web_fixtures:
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures"))
        import web_research as web_fx
        from research import (
            QueryBudget, ScriptedFetcher, ScriptedSearchClient, UrlPolicy,
        )
        server.set_search_provider(
            ScriptedSearchClient(web_fx.SEARCH_RESULTS),
            ScriptedFetcher(web_fx.PAGES,
                            policy=UrlPolicy(resolver=web_fx.resolver)),
            QueryBudget())
        print("  search provider: SCRIPTED FIXTURES (no network)")

    # Split out of --web-fixtures, which used to wire this too.
    #
    # The flag said "wire the scripted search provider, so the research
    # endpoints work offline" and then also replaced the assessment and
    # coherence clients. Two consequences, both of which bit:
    #
    #   * the combination somebody actually wants -- offline search, live
    #     scoring -- was refused outright by an argparse error, so there was no
    #     way to test SME scoring without also paying for search;
    #   * --web-fixtures silently beat a configured ANTHROPIC_API_KEY, and the
    #     hint that would have explained it was suppressed under exactly that
    #     flag. The result was 69 calls into a client holding five corporate
    #     codes, 69 empty payloads, and a case that scored nothing.
    #
    # Each flag now wires what its name says, and they compose.
    if args.fixture_llm:
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures"))
        import acme_case as case_fx
        from assessment import GroundedScriptedClient, ScriptedClient
        server.set_adjudication_client(ScriptedClient(
            {"": case_fx.ADJUDICATION_RESPONSE}, model_id="scripted-fixture"))
        # Call B, so the re-assess endpoints work offline against the fixture.
        # Grounded: Call A reads every sentence of a page as evidence, and a
        # scripted citation is resolved to the offered item whose quote holds
        # the scripted words -- so a NEW case answers where its documents carry
        # the fixture's text (fixtures/cps_probe.py), and the seeded case runs
        # exactly as before. No model is called.
        server.set_assessment_client(GroundedScriptedClient(
            case_fx.MODEL_RESPONSES, model_id="scripted-fixture"))
        print("  assessment:      SCRIPTED FIXTURE (%d corporate codes: %s)"
              % (len(case_fx.MODEL_RESPONSES),
                 ", ".join(sorted(case_fx.MODEL_RESPONSES))))
        print("                   Call A extracts sentence-level evidence; "
              "scripted citations are resolved by quote,")
        print("                   so a new case is answered only where its "
              "documents carry the Acme probe text.")
        print("  coherence:       SCRIPTED FIXTURE")
        print("  NOTE: these answer the CORPORATE fixture only. Assessing a "
              "case on any other model is")
        print("        refused up front rather than spending a call per "
              "parameter to discover it.")

    if args.anthropic:
        from assessment.llm import AnthropicClient, DEFAULT_MODEL
        client = AnthropicClient(model_id=args.model or DEFAULT_MODEL)
        if not client.api_key:
            raise SystemExit(
                "--anthropic was passed but ANTHROPIC_API_KEY is not set.\n"
                "  export ANTHROPIC_API_KEY=... and try again.")
        # Call B (assessment) and Call C (coherence) share the client. Both
        # are the same provider and the same key; keeping them separate would
        # only invite one to be configured and the other forgotten.
        server.set_assessment_client(client)
        server.set_adjudication_client(client)
        print("  assessment:      ANTHROPIC LIVE (%s)" % client.model_id)
        print("  coherence:       ANTHROPIC LIVE (%s)" % client.model_id)
        print("  NOTE: one model call per parameter per run. The SME model "
              "has 63 model-scored parameters,")
        print("        so a full case run is 63 calls plus coherence.")
    elif (os.environ.get("OPENROUTER_API_KEY") and not os.environ.get(
            "ANTHROPIC_API_KEY") and not args.openai_compatible
            and not args.openrouter):
        print("  assessment:      %s. OPENROUTER_API_KEY is set -- pass "
              "--openrouter --openrouter-model MODEL to use it."
              % ("SCRIPTED FIXTURE" if args.fixture_llm else "none"))
    elif (os.environ.get("ANTHROPIC_API_KEY") and not args.openai_compatible
            and not args.openrouter):
        # No longer suppressed under --web-fixtures, which is precisely when
        # it was most needed: the key was set, the fixtures had quietly taken
        # the assessment client, and nothing said so.
        print("  assessment:      %s. ANTHROPIC_API_KEY is set -- pass "
              "--anthropic to use it."
              % ("SCRIPTED FIXTURE" if args.fixture_llm else "none"))
    elif (not args.fixture_llm and not args.openai_compatible
            and not args.openrouter):
        print("  assessment:      none. Export ANTHROPIC_API_KEY and pass "
              "--anthropic to score a case;")
        print("                   the assess endpoint returns 501 until then.")

    if args.openai_compatible:
        from assessment.llm import OpenAICompatibleClient, parse_allowed_hosts
        env = os.environ
        try:
            timeout = int(env.get("AUTOSCORING_LLM_TIMEOUT_SECONDS") or 60)
            if timeout <= 0:
                raise ValueError
        except ValueError:
            raise SystemExit("--openai-compatible: AUTOSCORING_LLM_TIMEOUT_SECONDS "
                             "must be a positive whole number of seconds.")
        try:
            client = OpenAICompatibleClient(
                base_url=env.get("AUTOSCORING_LLM_BASE_URL", ""),
                model=env.get("AUTOSCORING_LLM_MODEL", ""),
                label=env.get("AUTOSCORING_LLM_MODEL_LABEL", ""),
                api_key=env.get("AUTOSCORING_LLM_API_KEY") or None,
                allowed_hosts=parse_allowed_hosts(
                    env.get("AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS")),
                ca_bundle=env.get("AUTOSCORING_LLM_CA_BUNDLE") or None,
                timeout=timeout)
        except ValueError as exc:
            raise SystemExit("--openai-compatible refused: %s" % exc)
        import urllib.parse
        host = urllib.parse.urlsplit(client.ENDPOINT).hostname
        server.set_assessment_client(client)
        server.set_adjudication_client(client)
        # The label and the host only: never the model name, never the key.
        print("  assessment:      OPENAI-COMPATIBLE (%s) at %s" % (client.model_id, host))
        print("  coherence:       OPENAI-COMPATIBLE (%s) at %s" % (client.model_id, host))

    if args.openrouter:
        from assessment.llm import OpenRouterClient
        client = OpenRouterClient(model_id=args.openrouter_model)
        if not client.api_key:
            raise SystemExit(
                "--openrouter was passed but OPENROUTER_API_KEY is not set.\n"
                "  export OPENROUTER_API_KEY=... and try again.")
        server.set_assessment_client(client)
        server.set_adjudication_client(client)
        print("  assessment:      OPENROUTER LIVE (%s)" % client.model_id)
        print("  coherence:       OPENROUTER LIVE (%s)" % client.model_id)
        print("  NOTE: one model call per parameter per run, and the model "
              "must support tool calling.")

    if args.fixture_ocr:
        from documents.ocr import ScriptedOcrProvider
        # Deliberately thin: it proves the seam, it does not read anything
        # real. A page it does not know stays unread, which is the same
        # outcome as no provider at all.
        server.set_ocr_provider(ScriptedOcrProvider({}))
        print("  ocr:             SCRIPTED FIXTURE (reads no real image)")
    else:
        print("  ocr:             none. A PDF page with no text layer is "
              "refused by name.")

    if args.serpapi:
        from research import HttpFetcher, QueryBudget, SerpApiClient, UrlPolicy
        client = SerpApiClient()
        if not client.api_key:
            # Fail here rather than serving an app whose research button
            # answers "no provider configured" on every click: the flag was
            # passed, so the intent was live search.
            raise SystemExit(
                "--serpapi was passed but SERPAPI_API_KEY is not set.\n"
                "  export SERPAPI_API_KEY=... and try again, or run with "
                "--web-fixtures for the offline fixtures.")
        # HttpFetcher fetches third-party pages, so it goes through UrlPolicy:
        # https only, no credentials in the URL, no private or link-local
        # address, no internal hostname, and the publisher blocklist. A search
        # result is an attacker-controlled URL as far as this process is
        # concerned.
        server.set_search_provider(
            client, HttpFetcher(policy=UrlPolicy()),
            QueryBudget(per_case=args.search_budget_per_case,
                        per_day=args.search_budget_per_day))
        print("  search provider: SerpApi LIVE (engine %s, country %s)"
              % (client.engine, client.country))
        print("  search budget:   %d queries per case, %d per day"
              % (args.search_budget_per_case, args.search_budget_per_day))
        print("  NOTE: queries cost money and fetch third-party pages.")
    elif os.environ.get("SERPAPI_API_KEY") and not args.web_fixtures:
        print("  search provider: none. SERPAPI_API_KEY is set -- pass "
              "--serpapi to use it.")

    if embedded:
        cps = server.CPS_EMBEDDED
        print("  CPS embedded:    ON -- %s names the acting principal "
              "(no session, no CSRF)" % server.CPS_ACTOR_HEADER)
        print("                   roles from %s, default %s; four-eyes and "
              "role checks unchanged"
              % (server.CPS_ROLES_HEADER, ",".join(cps.default_roles)))
        print("                   hosts: %s"
              % ", ".join(sorted(cps.allowed_hosts)))
        if args.host not in LOOPBACK:
            print("  NOTE: bound to %s. Anything that can reach this port can "
                  "assert any %s, exactly as with the CPS services; keep it "
                  "behind the gateway." % (args.host, server.CPS_ACTOR_HEADER))

    server.serve(args.host, args.port, args.db)


if __name__ == "__main__":
    main()
