#!/usr/bin/env python3
"""Generate docs/HTTP-CLIENT-INVENTORY.md (review ENG-03) from the source.

Every outbound HTTP client is built through helix-common ``HelixRestClients`` (scripts/check_http_client_timeouts.py
enforces it), so each one is a call ``HelixRestClients.named("<name>")...`` or ``HelixRestClients.build("<name>", url)``.
This script reads those calls statically — the name, the transport, the client's own older timeout property (and its
``@Value`` default), its code default and its stated reason — and renders the table with the value each timeout takes
when nothing overrides it, and where that value comes from. The gateway's proxied routes are read from
gateway-service's application.yml (global httpclient bound + each route's metadata response-timeout).

The live table, with any deployment override applied, is ``GET /<svc>/api/governance/http/clients``.

Usage:
  python3 scripts/gen_http_client_inventory.py          # (re)write docs/HTTP-CLIENT-INVENTORY.md
  python3 scripts/gen_http_client_inventory.py --check  # exit 1 when the document is out of date
Standard library only.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOC = os.path.join(ROOT, "docs", "HTTP-CLIENT-INVENTORY.md")
BUILT_IN_CONNECT_MS = 5000
BUILT_IN_READ_MS = 30000

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_http_client_timeouts import java_files, strip_java  # noqa: E402


def module_of(rel):
    return rel.split("/", 1)[0]


def statement_end(code, i):
    """Index of the ';' ending the statement that starts at i (parentheses balanced)."""
    depth = 0
    while i < len(code):
        c = code[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                return i
        elif c == ";" and depth == 0:
            return i
        i += 1
    return len(code)


def call_args(chain, method):
    """The raw argument text of every `.method(...)` in a chain."""
    out = []
    for m in re.finditer(r"\.\s*" + method + r"\s*\(", chain):
        i, depth = m.end(), 1
        j = i
        while j < len(chain) and depth:
            if chain[j] == "(":
                depth += 1
            elif chain[j] == ")":
                depth -= 1
            j += 1
        out.append(chain[i:j - 1].strip())
    return out


def split_args(s):
    parts, depth, cur = [], 0, ""
    for c in s:
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        if c == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += c
    if cur.strip():
        parts.append(cur.strip())
    return parts


def duration_ms(expr, raw_src):
    """Milliseconds of a Duration expression, resolving a same-file constant; None when not static."""
    expr = expr.strip()
    m = re.fullmatch(r"(?:java\.time\.)?Duration\.of(Millis|Seconds|Minutes)\(\s*([\d_]+)L?\s*\)", expr)
    if m:
        v = int(m.group(2).replace("_", ""))
        return v * {"Millis": 1, "Seconds": 1000, "Minutes": 60000}[m.group(1)]
    m = re.fullmatch(r"(?:java\.time\.)?Duration\.ofMillis\(\s*Math\.min\(\s*\w+\s*,\s*([\d_]+)L?\s*\)\s*\)", expr)
    if m:
        return int(m.group(1).replace("_", ""))
    if re.fullmatch(r"[A-Z_]+", expr):
        c = re.search(r"\b" + expr + r"\s*=\s*([^;]+);", raw_src)
        if c:
            return duration_ms(c.group(1), raw_src)
    return None


def literal(s):
    m = re.fullmatch(r'"([^"]*)"', s.strip())
    return m.group(1) if m else None


def value_default(raw_src, prop):
    """The @Value default of `prop` in this file, as text, or None."""
    m = re.search(r"\$\{" + re.escape(prop) + r":([^}]*)\}", raw_src)
    return m.group(1) if m else None


def legacy(chain, kind, raw_src):
    """(property, default ms) for legacyConnect/legacyRead[Ms]."""
    for meth in (f"legacy{kind}Ms", f"legacy{kind}"):
        for a in call_args(chain, meth):
            parts = split_args(a)
            prop = literal(parts[0]) if parts else None
            if not prop:
                continue
            d = value_default(raw_src, prop)
            ms = None
            if d is not None and re.fullmatch(r"-?\d+", d.strip()):
                ms = int(d) * (1000 if prop.endswith("-seconds") else 1)
            elif d is not None:
                # nested placeholder default, e.g. ${HELIX_LLM_TIMEOUT_MS:20000}
                inner = re.search(r":(\d+)\}?$", d)
                ms = int(inner.group(1)) if inner else None
            if ms is None and prop == "helix.llm.timeout-ms":
                ms = 20000   # LlmProperties.timeoutMs default (config/llm.yml HELIX_LLM_TIMEOUT_MS:20000)
            if ms is None and prop == "helix.dms.scan.timeout-ms":
                ms = 30000   # MalwareScanService's @Value default
            if ms is None and prop == "helix.dms.udin.timeout-ms":
                ms = 5000    # CertificateCheck's @Value default (U2c, HELIX_DMS_UDIN_TIMEOUT_MS:5000)
            return prop, ms
    return None, None


def unit_of(prop):
    if prop.endswith("-ms") or prop.endswith("Ms"):
        return "milliseconds"
    if prop.endswith("-seconds") or prop.endswith("Seconds"):
        return "seconds"
    return "as the property declares"


def describe(name, chain, raw_src, rel, transport_hint=None):
    transport = "JDK"
    if re.search(r"\.\s*urlConnection\s*\(", chain):
        transport = "URL_CONNECTION"
    if transport_hint:
        transport = transport_hint
    code = {"connect": None, "read": None}
    for a in call_args(chain, "defaults"):
        p = split_args(a)
        if len(p) == 2:
            code["connect"], code["read"] = duration_ms(p[0], raw_src), duration_ms(p[1], raw_src)
    for a in call_args(chain, "connectDefault"):
        code["connect"] = duration_ms(a, raw_src)
    for a in call_args(chain, "readDefault"):
        code["read"] = duration_ms(a, raw_src)
    why = " ".join(literal(a) or "" for a in call_args(chain, "why")).strip()
    per_request = " ".join(literal(a) or "" for a in call_args(chain, "readPerRequest")).strip()
    resolved = {}
    label = " ".join(literal(a) or "" for a in call_args(chain, "legacyLabel")).strip()
    for kind, built_in in (("connect", BUILT_IN_CONNECT_MS), ("read", BUILT_IN_READ_MS)):
        prop, ms = legacy(chain, kind.capitalize(), raw_src)
        if prop and ms and ms > 0:
            unit = unit_of(prop)
            resolved[kind] = (ms, f"{label} (default) [{unit}]" if label else f"`{prop}` (default) [{unit}]")
        elif code[kind] and code[kind] > 0:
            resolved[kind] = (code[kind], "client default [code]")
        else:
            resolved[kind] = (built_in, "service default [`helix.http.*`: Duration, bare number = ms]")
    if per_request:
        resolved["read"] = (None, "per request: " + per_request)
    return {
        "name": name, "module": module_of(rel), "file": rel, "transport": transport,
        "connect": resolved["connect"], "read": resolved["read"], "why": why,
    }


def scan():
    sources, all_sources = {}, {}
    for p, rel in java_files(ROOT):
        with open(p, encoding="utf-8") as f:
            raw = f.read()
        all_sources[rel] = raw
        if "HelixRestClients" in raw and not rel.endswith("/http/HelixRestClients.java"):
            sources[rel] = raw
    rows, helpers = [], {}
    for rel, raw in sources.items():
        code = strip_java_keep_strings(raw)
        for m in re.finditer(r"HelixRestClients\s*\.\s*(named|build|builder)\s*\(", code):
            start = m.start()
            end = statement_end(code, start)
            chain = code[start:end]
            args = split_args(call_args("." + chain[len("HelixRestClients"):].lstrip(), m.group(1))[0])
            name_expr = args[0] if args else ""
            hint = None
            var = re.search(r"(\w+)\s*=\s*$", code[max(0, start - 80):start])
            if var and re.search(r"\b" + var.group(1) + r"\s*\.\s*httpClient\s*\(", code):
                hint = "JDK_HTTP_CLIENT"
            if re.search(r"\.\s*httpClient\s*\(\s*\)", chain):
                hint = "JDK_HTTP_CLIENT"
            lit = literal(name_expr)
            if lit:
                rows.append(describe(lit, chain, raw, rel, hint))
                continue
            concat = re.fullmatch(r'"([^"]+)"\s*\+\s*(\w+)', name_expr)
            if concat:
                rows.append(describe(concat.group(1) + "<" + concat.group(2) + ">", chain, raw, rel, hint))
                continue
            # a helper: `static ... method(String name, ...) { return HelixRestClients.named(name)...; }`
            head = code[:start]
            meth = None
            for mm in re.finditer(r"(\w+)\s*\(\s*String\s+" + re.escape(name_expr) + r"\b", head):
                meth = mm.group(1)
            if meth:
                helpers[(meth, rel)] = (chain, raw, hint)
    for (meth, def_rel), (chain, raw, hint) in helpers.items():
        cls = os.path.basename(def_rel)[:-5]
        for rel, src in all_sources.items():
            if meth not in src:
                continue
            code = strip_java_keep_strings(src)
            rx = (r"(?<![\w.])" if rel == def_rel else r"\b" + cls + r"\s*\.\s*") + meth + r'\s*\(\s*"([^"]+)"'
            for cm in re.finditer(rx, code):
                row = describe(cm.group(1), chain, raw, def_rel, hint)
                row["file"] = rel
                row["module"] = module_of(rel)
                rows.append(row)
    rows.sort(key=lambda r: (r["module"], r["name"], r["file"]))
    return rows


def strip_java_keep_strings(text):
    """Comments removed, string literals kept (the names are literals)."""
    out, i, n = [], 0, len(text)
    while i < n:
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        elif text[i] == '"':
            j = i + 1
            while j < n and text[j] != '"' and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def gateway_rows():
    p = os.path.join(ROOT, "gateway-service", "src", "main", "resources", "application.yml")
    with open(p, encoding="utf-8") as f:
        yml = f.read()
    conn = re.search(r"connect-timeout:\s*\$\{(\w+):(\d+)\}", yml)
    resp = re.search(r"response-timeout:\s*\$\{(\w+):([\w.]+)\}", yml)
    rows = []
    for block in re.split(r"\n\s+- id: ", yml)[1:]:
        rid = block.split("\n", 1)[0].strip()
        if "uri: no://op" in block:
            continue
        paths = re.search(r"- Path=(\S+)", block)
        md = re.search(r"metadata:\s*\n(?:\s*#\s*(.*)\n)?\s*response-timeout:\s*(\d+)", block)
        why = ""
        above = re.search(r"((?:[ \t]*#[^\n]*\n)+)[ \t]*- id: " + re.escape(rid) + r"\n", yml)
        if above and "ENG-03" in above.group(1):
            text = " ".join(ln.strip().lstrip("#").strip() for ln in above.group(1).strip().split("\n"))
            why = text.split("ENG-03:", 1)[1].strip()
        if md:
            read = (int(md.group(2)), "route metadata `response-timeout`")
            if md.group(1):
                why = md.group(1).replace("ENG-03:", "").strip()
        else:
            read = (None, f"global `{resp.group(1)}` (default {resp.group(2)})")
        rows.append({"route": rid, "paths": paths.group(1) if paths else "",
                     "connect": f"{conn.group(2)} ms (`{conn.group(1)}`)", "read": read, "why": why})
    return rows, conn, resp


def fmt(v):
    ms, src = v
    if ms is None:
        return src
    s = f"{ms // 1000} s" if ms % 1000 == 0 else f"{ms} ms"
    return f"{s} — {src}"


def render():
    rows = scan()
    gw, conn, resp = gateway_rows()
    names = sorted({r["name"] for r in rows})
    long_rows = [r for r in rows if r["why"] or (r["read"][0] or 0) > BUILT_IN_READ_MS]
    out = []
    w = out.append
    w("# Outbound HTTP client inventory")
    w("")
    w("<!-- GENERATED by scripts/gen_http_client_inventory.py — do not edit by hand. -->")
    w("")
    w("Review ENG-03. Every outbound HTTP client in a Java service is built through helix-common")
    w("`com.helix.common.http.HelixRestClients`, so none is built without a connect and a read timeout;")
    w("`scripts/check_http_client_timeouts.py` (CI, backend job) fails any other construction in `src/main`.")
    w("")
    w("**Regenerate** after adding or changing a client: `python3 scripts/gen_http_client_inventory.py`")
    w("(`--check` exits 1 when this file is out of date). The **live** table of a running service, with every")
    w("deployment override applied and the source of each value, is `GET /<svc>/api/governance/http/clients`")
    w("(read-only; no URLs, headers or credentials).")
    w("")
    w("## How a timeout is resolved")
    w("")
    w("Each client has a stable name (`<service>.<target>`). Its connect and read timeouts are resolved")
    w("independently, each from the first of these that holds a **positive** value:")
    w("")
    w("1. `helix.http.clients.<name>.connect-timeout` / `.read-timeout` — the per-client override")
    w("   (env: `HELIX_HTTP_CLIENTS_<NAME>_READ_TIMEOUT`, dots and hyphens as underscores);")
    w("2. the client's **own older property**, where it has one (set, or its declared `@Value` default) — the older")
    w("   property wins over the `helix.http` default, so a deployment that tuned it keeps its value;")
    w("3. the client's **code default** — the bound it carried before ENG-03, or a long-call override with its reason;")
    w("4. `helix.http.connect-timeout` / `helix.http.read-timeout` — the service-wide default;")
    w(f"5. the built-in {BUILT_IN_CONNECT_MS // 1000} s connect / {BUILT_IN_READ_MS // 1000} s read.")
    w("")
    w("Durations take Spring's forms (`5s`, `PT30S`; a bare number is milliseconds). **A zero, negative or")
    w("unparseable value never means \"no timeout\"**: it is skipped, the next source applies, and a WARN names the")
    w("property and the value applied instead (decision recorded here: fall back + WARN, rather than refuse to boot,")
    w("so a mistyped override cannot take a service down, and the table shows what was applied).")
    w("")
    w("**Units.** `helix.http.*` and `helix.http.clients.<name>.*` are Durations; a bare number is **milliseconds**.")
    w("An older property keeps its own unit, named by its suffix (`-ms` milliseconds, `-seconds` seconds). Every value")
    w("below and in the live table is stated in milliseconds, each source with its unit in brackets. A resolved read")
    w("timeout under 1000 ms or connect timeout under 100 ms is applied but WARNed as a likely units mistake.")
    w("")
    w("## What the read timeout bounds, per transport")
    w("")
    w("| Transport | Read timeout bounds | Used for |")
    w("|---|---|---|")
    w("| `URL_CONNECTION` (`HttpURLConnection`) | an **idle** bound on every socket read, headers and body: a peer "
      "that sends its headers and then stalls times out (measured: 4.05 s at a 2 s read timeout, the stalled read "
      "then the close); a large body that keeps arriving is never cut off | every client that moves a document's bytes or a large body "
      "(S3, Graph co-edit, OCR, FinExtract, AI CAM, privacy peers, the export feeds) and the clients that used it "
      "before |")
    w("| `JDK` (`JdkClientHttpRequestFactory`) | the JDK request timeout covers the response **headers only**; "
      "Spring 6.1+ adds its own deadline that closes the body stream, so the read timeout is a **total** deadline "
      "for the exchange, body included (measured: 2.01 s at 2 s with a stalled body). A large transfer would be cut "
      "off however steadily it arrives, hence URL_CONNECTION for large bodies | small JSON service-to-service "
      "reads; the model client |")
    w("| `JDK_HTTP_CLIENT` (a bare `java.net.http.HttpClient`) | `HttpRequest.timeout` covers the headers only; "
      "`HelixRestClients.send` bounds the whole exchange, body included, by it (measured: 2.02 s at 2 s) | the "
      "egress paths that never follow a redirect |")
    w("")
    w("`python3 scripts/e2e_http_timeouts.py` (after a build; free ports only) proves each row against a stub that")
    w("sends its headers and then stalls, and proves the gateway's global and per-route bounds.")
    w("")
    w("A client moved from `JDK` to `URL_CONNECTION` keeps the JDK client's behaviour with `noRedirects()` (Spring's")
    w("factory would follow a redirect on GET) and `noProxy()` (the JDK client used no proxy). Every other transport")
    w("setting (HTTP/1.1 pins, never-follow-redirect egress, proxy selector, TLS context) is kept per client.")
    w("")
    w("A name shared by several classes (e.g. `risk.config`) is one override key for all of them.")
    w("")
    w("## Long-call overrides")
    w("")
    w("| Client | Read timeout | Why |")
    w("|---|---|---|")
    seen = set()
    for r in long_rows:
        key = (r["name"], r["read"])
        if key in seen:
            continue
        seen.add(key)
        w(f"| `{r['name']}` | {fmt(r['read'])} | {r['why'] or 'kept from before ENG-03'} |")
    w("")
    w(f"## Clients ({len(rows)} construction sites, {len(names)} names)")
    w("")
    w("Values are those applied when nothing overrides them (levels 2-5 above).")
    w("")
    w("| Client | Module | File | Transport | Connect | Read |")
    w("|---|---|---|---|---|---|")
    for r in rows:
        w(f"| `{r['name']}` | {r['module']} | `{r['file'].split('/src/main/java/')[-1]}` | {r['transport']} "
          f"| {fmt(r['connect'])} | {fmt(r['read'])} |")
    w("")
    w("## Gateway (reactive)")
    w("")
    w("The gateway does not depend on helix-common. Its proxied routes are bounded by")
    w("`spring.cloud.gateway.server.webflux.httpclient` in `gateway-service/src/main/resources/application.yml`:")
    w(f"connect `{conn.group(1)}` (default {conn.group(2)} ms) and response `{resp.group(1)}` (default")
    w(f"{resp.group(2)}) for every route; a route known to be long carries `metadata: response-timeout` (ms). A long")
    w("service path gets its own `<service>-long` route ahead of the service's catch-all route, with the same URI and")
    w("filters. It is a route id of its own, so a path moved there leaves the catch-all's rate bucket and its")
    w("`helix.gateway.limits.rate.routes.<service>` / `size.routes.<service>` overrides and, with no `<service>-long`")
    w("entry, takes the global limits or a configured tier's (docs/API-PLATFORM.md): a deployment that sets a")
    w("per-route override for `<service>` sets it for `<service>-long` as well. Its refusals are counted under that")
    w("id too (`helix_gateway_refusals_total{reason,route}`, `route=\"<service>-long\"`), not under `<service>`: an")
    w("alert on `route=\"<service>\"` must name the `-long` route as well (`route=~\"<service>(-long)?\"`). Before")
    w("ENG-03 no proxied call was bounded.")
    w("")
    w("**Rule: a gateway route's response timeout must be at least the called service's worst-case chain** — the sum")
    w("of the bounded calls (model calls, module calls, service-to-service reads) one request can make in sequence. A")
    w("new endpoint that calls a model or a module more than once per request, or fans out over a book, goes on its")
    w("service's `-long` route.")
    w("")
    w("| Route | Paths | Connect | Response | Why |")
    w("|---|---|---|---|---|")
    for g in gw:
        w(f"| `{g['route']}` | `{g['paths']}` | {g['connect']} | {fmt(g['read'])} | {g['why']} |")
    w("")
    w("**Counted and left on the default route.** Two helix-common doors on all nine services that embed helix-common")
    w("run a whole pass in the request thread with no cap, and stay on each service's catch-all route:")
    w("")
    w("- `POST /<svc>/api/notifications/lifecycle-notices/sweep` (`LifecycleNoticeController`, then")
    w("  `LifecycleNoticeService.sweep()`) delivers every due PENDING lifecycle notice. A master copy is kept 10 s")
    w("  from when its read finished and a failed read is not cached, so while config-service fails at its bounds")
    w("  (a stale copy served) every use reads again. Per notice, before transport: the service's enrichers (below),")
    w("  each reason code's customer text (`DECLINE_REASON`, 2 s + 5 s a code), the route's applicant flag")
    w("  (2 s + 5 s), the route's roles and the internal template (35 s each), the roles again when the route and the")
    w("  act name none (35 s), and the route again for the reminder policy (35 s): about 112 s with no reason code,")
    w("  about 147 s when no role is named. The enrichers read first, per service:")
    w("  - decision-service (`DecisionNoticeEnricher`, every `Application` notice): the application (35 s, only when")
    w("    the row names no counterparty), then the counterparty for the RM of record (35 s): about 182 s, about")
    w("    189 s with one reason code, about 224 s when no role is named as well;")
    w("  - origination-service (`ChannelNoticeEnricher`, `CHANNEL_DUPLICATE` only): the counterparty (35 s) and, when")
    w("    it has no RM of record, the route for the roles told of an unowned prospect (2 s + 5 s): about 154 s, about")
    w("    189 s when no role is named;")
    w("  - the other seven services hold no enricher: about 112 s, about 147 s when no role is named.")
    w("")
    w("  A notice addressed to the applicant adds: the preference read (2 s + 5 s); on decision-service, for an")
    w("  automated decision's notice, the hold gate's route flag (2 s + 5 s); the default-language read when the")
    w("  preference names no language (2 s + 5 s); for a language other than the shipped one, its `LANGUAGE` read")
    w("  (2 s + 5 s), its template (35 s) and each reason code's text in it (2 s + 5 s), or, when the legs go in the")
    w("  shipped language, the check that its applicant template is held (35 s); and, per leg, its template and")
    w("  reminder-policy reads (35 s each). One shipped-language leg adds about 119 s. A single notice can therefore")
    w("  pass 120 s: a decision-service notice, an origination `CHANNEL_DUPLICATE`, one with no role named, and any")
    w("  notice with an applicant leg.")
    w("- `POST /<svc>/api/notifications/sweep` (`NotificationController`) dispatches every due SCHEDULED notification")
    w("  (its transport), creates every due reminder (its template, 35 s on a miss, the route's roles when the parent")
    w("  named none, then its transport) and releases every due SCHEDULED query thread (an external one's RFI notice")
    w("  reads its template, its route's roles and, when the route read failed, the reminder policy, 35 s each on a")
    w("  miss). Four reminders pass 120 s while config-service fails.")
    w("")
    w("Both stay because the pass does not depend on the door: each service's own schedule runs it")
    w("(`helix.notify.lifecycle.sweep-interval-ms`, default 20 s; `helix.notify.sweep-interval-ms`, default 60 s),")
    w("the door only runs it now, and a 504 ends the answer, not the pass. config-service and workflow-service have")
    w("no `-long` route, so moving the door would add one to each service. The fix that bounds the answer is a pass")
    w("budget or cap in the sweep itself.")
    w("")
    w("decision-service's commodity Murabaha and e-sign doors were counted door by door (each upstream read at")
    w("35 s, the broker and the e-sign provider at 3 s + 10 s, the e-sign registry at 3 s + 8 s a read, the egress")
    w("master at 35 s unless the host is on the channel's boot list, the S3 store at 5 s + 60 s a stored answer).")
    w("Every one whose fixed chain can pass 120 s rides `decision-service-long` by its exact path (the table's")
    w("`decision-service-long` row). These were counted and stay on `decision-service`:")
    w("")
    w("- `POST /decision/api/commodity-murabaha/trades/{id}/cancel`: the person and role checks (2 s + 3 s), the RM")
    w("  of record (the application's credit inputs, then the counterparty, 35 s each), then a local write; Helix")
    w("  does not tell the broker. About 75 s.")
    w("- `GET /decision/api/commodity-murabaha/trades/{id}` and `GET /decision/api/esign/requests/{ref}`: local")
    w("  reads only. (`GET /decision/api/esign/requests`, the request list, is local too; it rides the long route")
    w("  because it shares the first send's exact path.)")
    w("- `GET /decision/api/sharia/{reference}`, the Sharia verdict, and the board's doors on the same prefix")
    w("  (`POST .../convene`, `.../opinions`, `.../rereview`, `.../amendments/{id}/convene`, and")
    w("  `GET .../amendments/{id}` for a PROPOSED amendment). The verdict alone is eight reads at 35 s, about 280 s")
    w("  (a decision-local round adds the review policy, a Musharaka its terms), and each act reads it at least once")
    w("  (an opinion before its vote and after it), so every one of them can pass 120 s. They stay because only the")
    w("  verdict's own reads were counted here, as a step of the commodity doors; each door moves by its exact path")
    w("  once its whole chain is counted.")
    w("")
    w("The gateway's own WebClients are built in `BoundedWebClients` (the guard's only `WebClient.builder()` site):")
    w("")
    w("| Client | File | Connect | Response |")
    w("|---|---|---|---|")
    w("| config-service revocation list | `RevocationCache.java` | `helix.auth.revocation.timeout-ms` (3000 ms) "
      "| same, plus the caller's `Mono.timeout` |")
    w("| identity-provider probe | `GatewayAuthController.java` | 3 s | 3 s, plus `Mono.timeout(3 s)` |")
    w("")
    w("## Not converted")
    w("")
    w("- `JwtDecoders.fromIssuerLocation` (helix-common `HelixSecurityConfig`, `helix.security.issuer-uri`): Spring")
    w("  Security's issuer discovery builds its own client with no injection point. The `jwk-set-uri` path is bounded")
    w("  (`common.oidc-jwks`); a deployment that needs the key fetch bounded configures `jwk-set-uri`.")
    w("- SMTP (`spring.mail.*`) and LDAP are not HTTP; their timeouts are their own properties.")
    w("- The Python modules (`modules/*`) and the scripts are outside this guard.")
    w("")
    return "\n".join(out)


def main(argv):
    text = render()
    if "--check" in argv:
        try:
            with open(DOC, encoding="utf-8") as f:
                cur = f.read()
        except OSError:
            cur = ""
        if cur != text:
            print("docs/HTTP-CLIENT-INVENTORY.md is out of date: run python3 scripts/gen_http_client_inventory.py")
            return 1
        print("docs/HTTP-CLIENT-INVENTORY.md is up to date")
        return 0
    with open(DOC, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"wrote {os.path.relpath(DOC, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
