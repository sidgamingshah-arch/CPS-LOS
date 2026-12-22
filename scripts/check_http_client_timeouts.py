#!/usr/bin/env python3
"""Review ENG-03 guard: every outbound HTTP client in src/main is built through HelixRestClients.

helix-common's ``com.helix.common.http.HelixRestClients`` is the ONE place that constructs a ``RestClient``, a
``java.net.http.HttpClient`` or a request factory, so no client is ever built without a connect and a read
timeout (docs/HTTP-CLIENT-INVENTORY.md). This guard scans every ``*/src/main/java/**/*.java`` file of the
repository (comments and string literals removed) and fails on any other construction:

  RestClient.builder( / RestClient.create(          a RestClient with no bound
  HttpClient.newBuilder( / HttpClient.newHttpClient(  a JDK client with no bound
  HttpClient.create(                                 a Reactor Netty client (gateway)
  WebClient.builder( / WebClient.create(             a reactive client
  new RestTemplate( / RestTemplateBuilder            a RestTemplate
  new SimpleClientHttpRequestFactory( / new JdkClientHttpRequestFactory(
                                                     a request factory built by hand
  .openConnection( / .openStream(                    a raw URLConnection
  RestClient.Builder (unless taken straight from HelixRestClients), WebClient.Builder,
  ClientHttpRequestFactoryBuilder / ClientHttpRequestFactories / ClientHttpRequestFactorySettings
                                                     an injected or derived builder
  .mutate( / .clone( on a RestClient / WebClient (builder) variable
  import static ...HttpClient.newBuilder / RestClient.builder / ...  a bare factory call

The source is matched with comments and strings removed and whitespace collapsed (a line map keeps file:line), so
a call split over lines (`RestClient\n    .builder()`) is caught.

except inside ALLOWLIST below, where every entry says why.

Usage:
  python3 scripts/check_http_client_timeouts.py            # scan the tree; exit 1 listing file:line
  python3 scripts/check_http_client_timeouts.py --selftest # inline fixtures; exit 1 when the guard is wrong
Standard library only.
"""
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Matched over the NORMALISED source (comments and strings blanked, whitespace removed except a single space
# between two word characters), so a call split across lines (`RestClient\n    .builder()`) is caught too.
PATTERNS = {
    "RestClient.builder": re.compile(r"\bRestClient\.builder\("),
    "RestClient.create": re.compile(r"\bRestClient\.create\("),
    "HttpClient.newBuilder": re.compile(r"\bHttpClient\.newBuilder\("),
    "HttpClient.newHttpClient": re.compile(r"\bHttpClient\.newHttpClient\("),
    "HttpClient.create": re.compile(r"\bHttpClient\.create\("),
    "WebClient.builder": re.compile(r"\bWebClient\.builder\("),
    "WebClient.create": re.compile(r"\bWebClient\.create\("),
    "new RestTemplate": re.compile(r"\bnew (?:[\w.]+\.)?RestTemplate\("),
    "RestTemplateBuilder": re.compile(r"\bRestTemplateBuilder\b"),
    "new SimpleClientHttpRequestFactory": re.compile(r"\bnew (?:[\w.]+\.)?SimpleClientHttpRequestFactory\("),
    "new JdkClientHttpRequestFactory": re.compile(r"\bnew (?:[\w.]+\.)?JdkClientHttpRequestFactory\("),
    "openConnection": re.compile(r"\.openConnection\("),
    "openStream": re.compile(r"\.openStream\("),
    # an injected / derived builder: a RestClient.Builder that is not taken straight from HelixRestClients, a
    # WebClient.Builder, Boot's request-factory builders
    "RestClient.Builder": re.compile(r"\bRestClient\.Builder\b(?! \w+=HelixRestClients\.)"),
    "WebClient.Builder": re.compile(r"\bWebClient\.Builder\b"),
    "ClientHttpRequestFactoryBuilder": re.compile(r"\bClientHttpRequestFactoryBuilder\b"),
    "ClientHttpRequestFactories": re.compile(r"\bClientHttpRequestFactories\b"),
    "ClientHttpRequestFactorySettings": re.compile(r"\bClientHttpRequestFactorySettings\b"),
    # a static import of a client factory method (`newBuilder()` / `builder()` / `create()` called bare)
    "static-imported client factory": re.compile(
        r"\bimport static (?:java\.net\.http\.HttpClient|org\.springframework\.web\.client\.RestClient|"
        r"org\.springframework\.web\.reactive\.function\.client\.WebClient|reactor\.netty\.http\.client\.HttpClient)"
        r"\.(?:\*|newBuilder|newHttpClient|builder|create)\b"),
}

# `.mutate()` / `.clone()` on a variable declared as one of these types re-derives a client outside the helper.
CLIENT_TYPES = re.compile(r"\b(?:RestClient|WebClient)(?:\.Builder)?(?:<[^>]*>)? (\w+)\b")

# path (relative to the repository root, '/'-separated) -> {pattern name: why it is allowed}
ALLOWLIST = {
    "helix-common/src/main/java/com/helix/common/http/HelixRestClients.java": {
        name: "the one construction site: every client built here carries a resolved connect + read timeout"
        for name in PATTERNS
    },
    "gateway-service/src/main/java/com/helix/gateway/BoundedWebClients.java": {
        "WebClient.builder": "the reactive gateway's one WebClient site (no helix-common): Netty connect + response bound",
        "HttpClient.create": "the Reactor Netty client under that WebClient, carrying CONNECT_TIMEOUT_MILLIS + responseTimeout",
    },
}


def strip_java(text):
    """Blank out comments and string / char literals, keeping line breaks so line numbers stay true."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            j = text.find("\n", i)
            j = n if j < 0 else j
            i = j
        elif c == "/" and nxt == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        elif text.startswith('"""', i):
            j = text.find('"""', i + 3)
            j = n if j < 0 else j + 3
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        elif c in "\"'":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            j = min(n, j + 1)
            out.append(" " * (j - i))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def normalise(code):
    """(text, line_of) — whitespace removed except one space between word characters; line_of[k] is the
    1-based source line of text[k]."""
    out, lines = [], []
    line, pending_space, prev = 1, False, ""
    for c in code:
        if c.isspace():
            if c == "\n":
                line += 1
            pending_space = True
            continue
        if pending_space and prev and (prev.isalnum() or prev == "_") and (c.isalnum() or c == "_"):
            out.append(" ")
            lines.append(line)
        pending_space = False
        out.append(c)
        lines.append(line)
        prev = c
    return "".join(out), lines


def scan_file(path, rel):
    try:
        with open(path, encoding="utf-8") as f:
            code = strip_java(f.read())
    except (OSError, UnicodeDecodeError) as e:
        return [(rel, 0, "unreadable", str(e))]
    allowed = ALLOWLIST.get(rel, {})
    text, line_of = normalise(code)
    src_lines = code.split("\n")
    found = set()
    for name, rx in PATTERNS.items():
        if name in allowed:
            continue
        for m in rx.finditer(text):
            found.add((line_of[m.start()], name))
    if "mutate/clone of a client builder" not in allowed:
        for ident in {m.group(1) for m in CLIENT_TYPES.finditer(text)}:
            for m in re.finditer(r"\b" + re.escape(ident) + r"\.(?:mutate|clone)\(", text):
                found.add((line_of[m.start()], "mutate/clone of a client builder"))
        for m in re.finditer(r"\bRestClient\.builder\(\)\.(?:mutate|clone)\(|HelixRestClients\.[\w.()\"<>-]*?\.builder\(\)\.clone\(", text):
            found.add((line_of[m.start()], "mutate/clone of a client builder"))
    return [(rel, ln, name, src_lines[ln - 1].strip() if 0 < ln <= len(src_lines) else "")
            for ln, name in sorted(found)]


def java_files(root):
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in ("target", "node_modules", ".git", ".claude")]
        rel_dir = os.path.relpath(dp, root).replace(os.sep, "/")
        if "/src/main/java" not in "/" + rel_dir:
            continue
        for f in fn:
            if f.endswith(".java"):
                p = os.path.join(dp, f)
                yield p, os.path.relpath(p, root).replace(os.sep, "/")


def scan(root):
    out = []
    for p, rel in sorted(java_files(root), key=lambda t: t[1]):
        out.extend(scan_file(p, rel))
    return out


def main(argv):
    if "--selftest" in argv:
        return selftest()
    root = ROOT
    for a in argv:
        if a.startswith("--root="):
            root = a.split("=", 1)[1]
    bad = scan(root)
    for rel, line, name, src in bad:
        print(f"{rel}:{line}: {name} outside HelixRestClients: {src}")
    if bad:
        print(f"FAIL: {len(bad)} outbound HTTP client construction(s) bypass HelixRestClients "
              "(build it with HelixRestClients.named(\"<service>.<target>\"), or add a commented ALLOWLIST entry)")
        return 1
    print("OK: every outbound HTTP client in src/main is built through HelixRestClients")
    return 0


FIXTURES = {
    # path -> (source, expected pattern names in order)
    "svc-a/src/main/java/a/Bad.java": ("""
class Bad {
    RestClient a = RestClient.builder().baseUrl(u).build();
    RestClient b = RestClient.create();
    java.net.http.HttpClient c = java.net.http.HttpClient.newBuilder().build();
    Object d = HttpClient.newHttpClient();
    Object e = WebClient.create("http://x");
    Object f = new RestTemplate();
    Object g = new org.springframework.http.client.SimpleClientHttpRequestFactory();
    Object h = new JdkClientHttpRequestFactory(x);
    Object i = url.openConnection();
    Object j = reactor.netty.http.client.HttpClient.create();
}
""", ["RestClient.builder", "RestClient.create", "HttpClient.newBuilder", "HttpClient.newHttpClient",
      "WebClient.create", "new RestTemplate", "new SimpleClientHttpRequestFactory",
      "new JdkClientHttpRequestFactory", "openConnection", "HttpClient.create"]),
    "svc-a/src/main/java/a/Split.java": ("""
class Split {
    RestClient a = RestClient
            .builder()
            .build();
    java.net.http.HttpClient b = java.net.http.HttpClient
        .newBuilder().build();
    Object c = new
        RestTemplate();
}
""", ["RestClient.builder", "HttpClient.newBuilder", "new RestTemplate"]),
    "svc-a/src/main/java/a/Derived.java": ("""
import static java.net.http.HttpClient.newBuilder;
class Derived {
    private final RestClient client;
    Derived(RestClient.Builder injected, WebClient.Builder web) {
        this.client = injected.build();
    }
    Object f = ClientHttpRequestFactoryBuilder.jdk().build();
    Object g = ClientHttpRequestFactories.get(settings);
    RestClient copy(RestClient base) { return base.mutate().build(); }
    Object h = newBuilder().build();
}
""", ["static-imported client factory", "RestClient.Builder", "WebClient.Builder", "ClientHttpRequestFactoryBuilder",
      "ClientHttpRequestFactories", "mutate/clone of a client builder"]),
    "svc-a/src/main/java/a/Exchange.java": ("""
class Exchange {
    Object a(ServerWebExchange exchange) { return exchange.mutate().build(); }
    RestClient.Builder b = HelixRestClients.named("svc.ok").builder();
}
""", []),
    "svc-a/src/main/java/a/Good.java": ("""
/** RestClient.builder() in javadoc is fine; so is HttpClient.newBuilder(). */
class Good {
    // RestClient.create() in a comment
    String s = "RestClient.builder() in a string";
    RestClient a = HelixRestClients.build("svc.target", u);
    RestClient b = HelixRestClients.named("svc.long").readDefault(Duration.ofSeconds(60)).build(u);
    char q = '"'; String t = "after a quote char: WebClient.builder()";
}
""", []),
    "svc-a/src/test/java/a/TestOnly.java": ("""
class TestOnly { RestClient a = RestClient.create(); }
""", []),
    "svc-a/target/classes/a/Gen.java": ("""
class Gen { RestClient a = RestClient.create(); }
""", []),
    "helix-common/src/main/java/com/helix/common/http/HelixRestClients.java": ("""
class HelixRestClients { Object a = RestClient.builder(); Object b = HttpClient.newBuilder(); }
""", []),
    "gateway-service/src/main/java/com/helix/gateway/BoundedWebClients.java": ("""
class BoundedWebClients { Object a = WebClient.builder(); Object b = HttpClient.create(); Object c = new RestTemplate(); }
""", ["new RestTemplate"]),
}


def selftest():
    ok = True
    with tempfile.TemporaryDirectory() as d:
        for rel, (src, _) in FIXTURES.items():
            p = os.path.join(d, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(src)
        got = {}
        for rel, line, name, _ in scan(d):
            got.setdefault(rel, []).append(name)
        for rel, (_, want) in FIXTURES.items():
            have = got.get(rel, [])
            if have != want:
                ok = False
                print(f"SELFTEST FAIL {rel}: expected {want}, got {have}")
        for line_no_rel in [r for r in got if r not in FIXTURES]:
            ok = False
            print(f"SELFTEST FAIL unexpected file {line_no_rel}")
        # line numbers survive comment stripping
        lines = [ln for rel, ln, name, _ in scan(d) if rel.endswith("Bad.java") and name == "RestClient.builder"]
        if lines != [3]:
            ok = False
            print(f"SELFTEST FAIL line numbers: expected [3], got {lines}")
    print("SELFTEST OK" if ok else "SELFTEST FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
