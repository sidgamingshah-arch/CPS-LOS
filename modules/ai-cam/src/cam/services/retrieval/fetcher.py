"""The only way the retrieval service reaches the outside world, and what it will
not do when it gets there.

Spec §5 is a hard boundary: the tool never attempts to get past a login, a
"prove you're human" test, a rate-block, or any other control placed to keep
software out. Getting past one can be unauthorised access in several of the
target markets, and a document obtained that way cannot be defended in a credit
file. A boundary written in a spec is a sentence; this module is where it
becomes a property of the code. Every outbound request in the retrieval package
goes through `PoliteFetcher.get`, and the static guard in
tests/test_retrieval_fetcher.py fails the build if any other module in the
package builds an HTTP client of its own.

WHAT IT WILL NOT DO, each enforced in code rather than left to a caller:

  ONLY GET. There is no method parameter, and a request hook refuses anything
  else at the last moment before the wire, so a later edit that reaches for the
  underlying client directly still cannot submit a form.

  NO COOKIES, EITHER WAY. The jar's policy refuses to store any cookie and the
  same hook refuses any request that carries one. A bot check that sets a cookie
  and redirects to itself, expecting it back, is asking whether the client is a
  browser. The honest answer is no, so the check sees a client that is not one.

  NO COSTUME. A User-Agent that claims to be a browser or a search engine's
  crawler is refused at construction. Sites allow-list those, and wearing one to
  get in is getting past a control.

  NO SECOND ATTEMPT. A barrier is raised the first time it is seen, and its host
  is remembered for the life of the fetcher: a later request to that host raises
  the same barrier without sending anything. The engine stops the entity on a
  barrier anyway. This makes "never retry" true even for a caller that forgets.

  NO INTERNAL TARGETS. Non-http(s) schemes, credentials in a URL, a port other
  than the scheme's own, localhost, single-label names, names under suffixes
  that are never public, and IP literals outside the public range are refused
  before anything is sent, on the first request and on every redirect hop.
  Candidate URLs come from a public search and the pages behind them are not
  ours: a redirect to http://gateway:8080/ or to the cloud metadata address is
  exactly what a hostile page would try. On the real network a NAME is resolved
  as well, just before it is sent to, and refused when any address it resolves
  to is not public: 10.0.0.7.nip.io is a public name for a private address.
  That NARROWS DNS rebinding and does not close it. The connection resolves the
  name again, and a name with a short TTL can answer differently the second
  time. The deployment's egress policy is the real control; this check is what
  still holds where nobody wrote one.

HOW A BARRIER IS RECOGNISED (contract §3), in the order it is decided:

    before sending      a redirect hop, or the URL itself, whose path is a
                        sign-in endpoint is a login; one pointing into a bot
                        vendor's challenge is a human check. Neither is fetched.
    by status           401 / 407 login, 403 / 451 blocked, 429 rate limited,
                        503 with a challenge page or Retry-After rate limited.
    by body             a firewall's block page is blocked; a bot vendor's
                        interstitial is a human check, and so is a captcha
                        widget wherever the answer IS the challenge: on an
                        error page, on any HTML answer to a request for a
                        document or for robots.txt, and on a page asked for as
                        a page that carries no more text than a challenge does.
                        Only that last, a widget guarding a form on a page the
                        caller asked to read, is let through. Read on every 2xx
                        HTML page and on every error page the status table does
                        not already call a barrier. On a 2xx page, a password
                        input, a form posting to a sign-in path or a meta
                        refresh to one is a login.

Where the status table names a barrier, the STATUS decides the kind and the body
only adds to the detail. A 403 that carries a DataDome page is still `blocked`,
as the contract says, and the detail names DataDome so the analyst knows what
they will meet in a browser. Where the status names only an error, the BODY
decides: AWS WAF answers its CAPTCHA with 405, F5's ASM serves its block page
with 200, and either read as "no document here" sent the engine on to ask the
same site for its next URL, which is the second attempt this module forbids.

A FetchError is not a barrier: not found, a server error, the network, a
document over the size limit, or a URL refused before anything was sent. The
caller decides what those mean. A barrier means one thing only: stop.

`get` raises nothing else, whatever a site sends: a malformed name, a charset
that is no text encoding, or a failure nobody foresaw costs that URL, never the
lookup it belongs to. A caller's own misuse (a header the fetcher does not send)
is still a ValueError, raised before anything happens.

THE CALLER'S SCREEN. `get(..., screen=...)` asks the caller about every hop,
the URL itself and each redirect target, before anything is sent to it. The
fetcher knows where a redirect leads; only the caller knows whose site it is
and what robots.txt said, and a check made on the requested URL alone let a
company's link redirect into an exchange that forbids us.

WHAT WAS ASKED FOR. `get(..., expect=...)` says whether the caller asked for a
"page" to read, a "listing" (a page at an address named like a download
section), a "document" or "robots" (robots.txt). The default is "document",
the strict reading, so a caller that forgets to say fails closed. It decides
one thing only: whether a captcha widget on a long 2xx HTML answer is a form
on a readable page or the gate in front of what was asked for.
"""
from __future__ import annotations

import codecs
import hashlib
import html
from html.parser import HTMLParser
import ipaddress
import logging
import re
import socket
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from http.cookiejar import CookieJar, CookiePolicy
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

import httpx
# The library httpx itself encodes hosts with (a dependency of httpx), so a
# name is judged by the same rules that decide whether it can be sent at all.
import idna

_log = logging.getLogger(__name__)

BARRIER_LOGIN, BARRIER_HUMAN_CHECK, BARRIER_BLOCKED, BARRIER_RATE_LIMITED = (
    "login", "human_check", "blocked", "rate_limited")
BARRIER_KINDS = (BARRIER_LOGIN, BARRIER_HUMAN_CHECK, BARRIER_BLOCKED, BARRIER_RATE_LIMITED)

FETCH_NOT_FOUND, FETCH_SERVER_ERROR, FETCH_NETWORK, FETCH_TOO_LARGE, FETCH_REFUSED_URL = (
    "not_found", "server_error", "network", "too_large", "refused_url")
FETCH_ERROR_KINDS = (FETCH_NOT_FOUND, FETCH_SERVER_ERROR, FETCH_NETWORK,
                     FETCH_TOO_LARGE, FETCH_REFUSED_URL)

MAX_REDIRECTS = 5

# The only request headers a caller may add. Accept, so an API can be asked for
# JSON; Authorization, because Companies House authenticates that way. Anything
# else a caller might want (Cookie, Referer, X-Forwarded-For, a User-Agent of
# its own) is a way of looking like something the fetcher is not.
ALLOWED_HEADERS = {"accept": "Accept", "authorization": "Authorization"}

# How much of a refusal's body is read to name what the site put up. The status
# has already decided the outcome; this is only for the detail, so a slow or
# huge error page is never worth waiting for.
ERROR_BODY_BYTES = 256 * 1024

# How much of a successful HTML page is inspected for a login or a human check.
# Challenge pages are small and put their markers early; a 30 MB HTML filing
# needs no deeper look, and scanning all of it would double the work of every
# large download for nothing.
INSPECT_BYTES = 2 * 1024 * 1024

# The most visible text a 2xx page, asked for AS A PAGE, may carry and still BE
# a captcha rather than carry one. A captcha widget (g-recaptcha, h-captcha,
# cf-turnstile) guards a form: an investor page's e-mail-alert signup, a contact
# form. The fetcher never submits a form, so the rest of the page is as readable
# as it was, and reading the widget as a barrier sent readable investor pages to
# an analyst for nothing. A challenge page says one thing (a heading, an
# instruction, a reference number, now and then a paragraph on why): each vendor
# page the tests pin is under 200 characters, and the longest we know of,
# Google's unusual-traffic page, is of the order of a thousand. An investor page
# with its navigation, announcements, report list and footer runs to thousands.
# 2,000 clears the challenges with room for a translated gate. A lean investor
# page that falls under it costs an analyst's look. Counted after scripts,
# styles, comments and tags are removed and runs of whitespace are collapsed: a
# challenge's scripts can be long, and none of that is anything it says.
#
# NEVER weighed for a document or robots.txt (fix list D1). A captcha gate in
# the site's own theme carries the site's navigation, footer and cookie notice,
# and runs past any length a vendor's page has. Weighed by length, the gate in
# front of a report read as "not the document" and the engine asked the same
# site for its next URL; at robots.txt it read as a file with no rules, which
# allows everything. Asked for a file, a page with a captcha on it is the gate.
# Weighed for a listing only when the listing links a document file (below).
INTERSTITIAL_TEXT_CHARS = 2000

# What the caller asked for (get's `expect`). The engine says "page" for HTML
# it requests in order to read it (an investor or listing page, a site's root,
# a terms page), and "listing" for such a page at an address named like a
# download section (/investors/downloads/, /GetFile.aspx?id=...); everything
# else is a document, which is also the default, so a request nobody labelled
# is read the strict way.
#
# A LISTING (fix list T3) is read as a page, except that a captcha widget on a
# long one is a form only when the page links at least one document file. A
# listing names its documents; a download gate in the site's theme names none,
# because the file is what it stands in front of. Read as a page, the gate
# behind /investors/download/geschaeftsbericht-2025 passed as a signup form
# (round-four s3); read as a document, the investor page at
# /investors/downloads/ had its e-mail-alert captcha taken for a human check
# and the entity stopped (round-five t1b). The residual is a gate whose own
# theme links a document file, a PDF of its general terms in the footer: it
# passes as a listing, as every themed gate passed as a page before D1.
EXPECT_PAGE, EXPECT_DOCUMENT, EXPECT_ROBOTS, EXPECT_LISTING = (
    "page", "document", "robots", "listing")
EXPECTS = (EXPECT_PAGE, EXPECT_DOCUMENT, EXPECT_ROBOTS, EXPECT_LISTING)

# A document FILE by its address, as the engine takes links off a page
# (engine.document_links): the formats the platform files. A listing must link
# one for its captcha widget to be a form (above).
DOCUMENT_EXTENSIONS = (".pdf", ".docx", ".xlsx", ".txt", ".csv")

# Query parameters whose VALUES are masked wherever this module records a URL:
# `requests`, `Fetched.url` and friends, every exception, and httpx's own log
# line. SerpApi takes `api_key`, DART `crtfc_key` and EDINET `Subscription-Key`
# as parameters, so for those services the URL itself is the secret (NFR-06).
# A bare `key` is included here although logredact deliberately leaves it out:
# that module guards the platform's own log lines, where `key=` is a master key;
# every URL this module sees belongs to someone else's service.
SECRET_PARAMS = frozenset({
    "api_key", "apikey", "api-key", "key", "crtfc_key", "subscription-key",
    "subscription_key", "access_token", "token", "auth", "auth_token",
    "client_secret", "secret", "password", "passwd", "pwd", "sig", "signature"})

_SECRET_IN_TEXT = re.compile(
    r"([?&](?:" + "|".join(re.escape(p) for p in sorted(SECRET_PARAMS)) + r"))=[^&\s\"'#]+",
    re.IGNORECASE)

# A User-Agent that claims to be a browser, or a crawler that sites allow-list.
# Matched only after a non-alphanumeric character, so a contact address such as
# "risk-operations@bank.example" or a URL ending "/knowledge/" is not mistaken
# for Opera or Edge.
_BROWSER_UA = re.compile(
    r"(?<![a-z0-9])(?:mozilla|chrome|chromium|safari|gecko|applewebkit|edg|edge|edga|"
    r"edgios|firefox|fxios|crios|opr|opera|trident|samsungbrowser|ucbrowser)/"
    r"|(?<![a-z0-9])msie(?![a-z])|like gecko", re.IGNORECASE)
_CRAWLER_UA = re.compile(
    r"(?<![a-z0-9])(?:googlebot|google-inspectiontool|adsbot-google|mediapartners-google|"
    r"bingbot|bingpreview|msnbot|baiduspider|yandex(?:bot)?|duckduckbot|slurp|applebot|"
    r"facebookexternalhit|petalbot|ia_archiver)(?![a-z])", re.IGNORECASE)

# Host suffixes that are never a company's public site. `.internal` catches
# metadata.google.internal; `.local` catches *.svc.cluster.local, where the
# platform's own services live when it runs on Kubernetes, and `.svc` the short
# form the cluster's search domain completes (retrieval.cam.svc). There is no
# public .svc top-level domain.
_INTERNAL_SUFFIXES = ("localhost", "localdomain", "local", "internal", "intranet",
                      "lan", "corp", "home.arpa", "svc")

# Path segments that are a sign-in endpoint. Compared to a WHOLE segment (less a
# script extension), so "/authors/" and "/sso-annual-report-2025.pdf" are not
# logins while "/Account/Login.aspx" and "/users/sign_in" are.
_LOGIN_SEGMENTS = frozenset({
    "login", "log-in", "log_in", "logon", "log-on", "signin", "sign-in", "sign_in",
    "auth", "authenticate", "authentication", "authorize", "authorise", "oauth",
    "oauth2", "sso", "saml", "saml2", "adfs", "idp"})
_LOGIN_SEGMENT_PREFIX = re.compile(r"^(?:wp-)?(?:login|log-in|log_in|logon|signin|sign-in|sign_in)(?:[-_.]|$)")
_SCRIPT_EXTENSIONS = frozenset({"aspx", "asp", "php", "jsp", "jspx", "do", "action", "cgi",
                                "cfm", "html", "htm"})
_LOGIN_HOST_LABELS = frozenset({"login", "signin", "sso", "auth", "idp", "adfs"})
# Identity providers a site may hand a visitor to. A redirect to any of them is
# a sign-in, whatever the path says.
_IDENTITY_PROVIDERS = ("login.microsoftonline.com", "login.live.com", "accounts.google.com",
                       "okta.com", "oktapreview.com", "auth0.com", "onelogin.com",
                       "pingone.com", "b2clogin.com")

# Bot-vendor challenge pages. Pattern, then the name the detail gives, then
# whether the pattern is a captcha WIDGET. Several are narrower than the bare
# word on purpose: Cloudflare injects its JavaScript-detection sensor into
# ORDINARY pages, from /cdn-cgi/challenge-platform/scripts/jsd/ and, today,
# /cdn-cgi/challenge-platform/h/<letter>/scripts/jsd/; and an "Access Denied"
# sentence can occur in any filing. Those match only in the forms a challenge
# page actually uses. Exempting the older sensor path alone read every page on a
# Cloudflare site that loads the current one as a challenge, its missing
# robots.txt included, and stopped the entity on a barrier nobody had put up.
#
# A WIDGET marker on a page the caller asked to read means a captcha guards a
# form somewhere on it, which the fetcher never submits: there it is a barrier
# only when the page IS the challenge, carrying no more text than a challenge
# does (INTERSTITIAL_TEXT_CHARS). Under an error status, or in answer to a
# request for a document or robots.txt, the page is the site's answer and the
# widget a barrier however long the page is. Every other marker is one only an
# interstitial carries, and is a barrier wherever it appears. Narrower here
# means fewer ordinary pages misread as barriers; every vendor page the tests
# pin still matches, each of them a short page.
_HUMAN_CHECKS: tuple[tuple[re.Pattern, str, bool], ...] = tuple(
    (re.compile(pattern), name, widget) for pattern, name, widget in (
        (r"g-recaptcha|recaptcha/api2/anchor|recaptcha/api/fallback", "a reCAPTCHA challenge", True),
        (r"h-captcha|hcaptcha\.com/1/api", "an hCaptcha challenge", True),
        (r"cf-turnstile|challenges\.cloudflare\.com/turnstile", "a Cloudflare Turnstile challenge",
         True),
        (r"challenge-platform(?!(?:/h/[a-z])?/scripts/jsd)|cf-chl|cf_chl_|checking your browser"
         r"|<title>\s*just a moment|<title>[^<]*attention required"
         r"|enable javascript and cookies to continue", "a Cloudflare challenge", False),
        (r"captcha-delivery\.com|please enable js and disable any ad blocker", "a DataDome challenge",
         False),
        (r"px-captcha|access to this page has been denied", "a PerimeterX challenge", False),
        (r"<title>\s*access denied\s*</title>|<h1>\s*access denied\s*</h1>"
         r"|errors\.edgesuite\.net|/_sec/cp_challenge|sec-if-cpt-container", "an Akamai bot-manager page",
         False),
        (r"_incapsula_resource|incapsula incident id", "an Imperva Incapsula challenge", False),
        (r"awswaf\.com|aws-waf-token", "an AWS WAF challenge", False),
        (r"verify (?:that )?you are (?:a )?human|are you a robot"
         r"|i(?:'|&#39;|&rsquo;|’)?m not a robot", "a human check", False),
    ))

# What a browser would not show: scripts, styles and comments, each to its
# close or, unclosed, to the end of the page; then every tag. Written so that
# no position is scanned twice, because the page is somebody else's and a page
# of ten thousand unclosed "<script" must not cost ten thousand scans of it.
_INVISIBLE = re.compile(r"<script\b[^>]*(?:>.*?(?:</script\s*>|\Z)|\Z)"
                        r"|<style\b[^>]*(?:>.*?(?:</style\s*>|\Z)|\Z)"
                        r"|<!--.*?(?:-->|\Z)", re.DOTALL)
_TAG = re.compile(r"</?[a-z!?][^>]*(?:>|\Z)")
# An anchor's opening tag, then its href. Each tag is consumed to its ">" (or,
# unclosed, to the end), so a page of ten thousand unclosed "<a" is scanned
# once, not ten thousand times; "data-href" and its kin are not the href.
_ANCHOR_TAG = re.compile(r"<a\b[^>]*(?:>|\Z)")
_HREF = re.compile(r"""(?<![\w-])href\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")

# Firewall BLOCK pages: the site has refused this client outright, often under a
# 200, so the status alone never shows it. Pattern, then the name the detail
# gives. Each is the vendor's own sentence, not a word an ordinary page uses: a
# filing can say "rejected" or "blocked" anywhere, and only these say it of the
# visitor. Read before the human checks, because Cloudflare's block page carries
# the same "Attention Required!" title as its captcha page and only this
# sentence tells the two apart.
_BLOCK_PAGES: tuple[tuple[re.Pattern, str], ...] = tuple(
    (re.compile(pattern), name) for pattern, name in (
        (r"the\s+requested\s+url\s+was\s+rejected\.?\s+please\s+consult\s+with\s+your\s+administrator",
         "an F5 BIG-IP ASM block page"),
        (r"sorry,?\s+you\s+have\s+been\s+blocked", "a Cloudflare block page"),
        (r"access\s+denied\s*-\s*sucuri\s+website\s+firewall"
         r"|sucuri\s+website\s+firewall\s*-\s*access\s+denied", "a Sucuri firewall block page"),
        (r"request\s+unsuccessful\.?\s+incapsula\s+incident\s+id", "an Imperva Incapsula block page"),
    ))

_CAPTCHA_SEGMENT = re.compile(r"^(?:[a-z0-9]+[-_])?(?:re|h)?captcha(?:[-_](?:challenge|page|check|verify))?$")

_PASSWORD_INPUT = re.compile(r"<input\b[^>]*\btype\s*=\s*[\"']?password\b")
_FORM_ACTION = re.compile(r"<form\b[^>]*\baction\s*=\s*[\"']?([^\"'\s>]+)")
_META_TAG = re.compile(r"<meta\b[^>]*>")
_REFRESH_URL = re.compile(r"url\s*=\s*[\"']?([^\"'>\s]+)")

_TEXTUAL = re.compile(r"^(?:text/[\w.+-]+|application/(?:json|xml|xhtml\+xml|[\w.-]+\+(?:json|xml)))$")
_CHARSET = re.compile(r"charset\s*=\s*[\"']?([\w.:-]+)", re.IGNORECASE)
_DECLARED_ENCODING = re.compile(rb"""(?:<meta[^>]+charset\s*=\s*["']?|<\?xml[^>]+encoding\s*=\s*["'])([\w.:-]+)""",
                                re.IGNORECASE)

# Codecs Python registers as text encodings that no document is written in: the
# label encodings, the escape formats, and one that always fails. A page naming
# one is wrong about itself, and decoding by it either raised out of get() or
# turned the page to nothing, hiding any login or challenge marker it carried.
_NOT_DOCUMENT_CODECS = frozenset({"punycode", "idna", "undefined", "unicode-escape",
                                  "raw-unicode-escape"})

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_DEFAULT_PORTS = {"http": 80, "https": 443}


def mask_secrets(url: str) -> str:
    """`url` with the values of credential-bearing query parameters replaced by
    `***`, and any user:password removed.

    For RECORDING a URL, never for requesting one: a masked URL fetched again
    would send `***` as the key."""
    try:
        parsed = httpx.URL(str(url))
    except Exception:
        return _SECRET_IN_TEXT.sub(r"\1=***", str(url))
    if parsed.userinfo:
        parsed = parsed.copy_with(userinfo=b"")
    query = parsed.query.decode("ascii", "replace")
    if not query:
        return str(parsed)
    pairs = parse_qsl(query, keep_blank_values=True)
    if not any(name.lower() in SECRET_PARAMS for name, _ in pairs):
        return str(parsed)
    masked = [(name, "***" if name.lower() in SECRET_PARAMS else value) for name, value in pairs]
    return str(parsed.copy_with(query=urlencode(masked, safe="*").encode("ascii")))


def product_token(user_agent: str) -> str:
    """The robots.txt product token of a User-Agent:
    "CAM-Retrieval/1.0 (+ops@bank.example)" -> "CAM-Retrieval"."""
    parts = re.split(r"[/\s]", (user_agent or "").strip(), maxsplit=1)
    return parts[0] if parts else ""


class Barrier(Exception):
    """The site declined automated access. Never an invitation to try harder.

    `url` is where it was met, secrets masked so the exception can be logged and
    stored as it is. `status` is the HTTP status that presented it, or None when
    the URL alone gave it away and nothing was sent.
    """

    def __init__(self, kind: str, url: str = "", status: int | None = None, detail: str = ""):
        if kind not in BARRIER_KINDS:
            raise ValueError(f"unknown barrier kind {kind!r}; expected one of {BARRIER_KINDS}")
        self.kind = kind
        self.url = mask_secrets(url) if url else ""
        self.status = status
        self.detail = detail
        super().__init__(_describe(f"{kind} barrier", self.url, status, detail))

    @property
    def reason_code(self) -> str:
        """The contract's reason code for this barrier: barrier_login, ..."""
        return f"barrier_{self.kind}"

    def __reduce__(self):
        # Exception pickles by its message alone, which would rebuild this as
        # Barrier(<message>) and fail on an unknown kind in whatever process
        # received it.
        return (type(self), (self.kind, self.url, self.status, self.detail))


class FetchError(Exception):
    """The request did not produce a document, and no barrier was involved."""

    def __init__(self, kind: str, url: str = "", status: int | None = None, detail: str = ""):
        if kind not in FETCH_ERROR_KINDS:
            raise ValueError(f"unknown fetch error kind {kind!r}; expected one of {FETCH_ERROR_KINDS}")
        self.kind = kind
        self.url = mask_secrets(url) if url else ""
        self.status = status
        self.detail = detail
        super().__init__(_describe(kind, self.url, status, detail))

    def __reduce__(self):
        return (type(self), (self.kind, self.url, self.status, self.detail))


def _describe(what: str, url: str, status: int | None, detail: str) -> str:
    parts = [what]
    if url:
        parts.append(f"at {url}")
    if status is not None:
        parts.append(f"(HTTP {status})")
    text = " ".join(parts)
    return f"{text}: {detail}" if detail else text


@dataclass
class Fetched:
    """One successful GET, after redirects.

    `url` is what was asked for and `final_url` what answered; `redirects` lists
    every URL that answered with a redirect on the way, in order. All three are
    secret-masked records, not URLs to request again. `content_type` is the bare
    media type, lower-cased; the full header is in `headers`, which never
    includes Set-Cookie: a cookie handed back to a caller is a cookie somebody
    will eventually send.
    """
    url: str
    final_url: str
    status: int
    content_type: str
    content: bytes
    headers: dict[str, str] = field(default_factory=dict)
    redirects: list[str] = field(default_factory=list)
    # A FILE answered a page request made with withhold_files: its body was
    # not read (`content` is empty), so nothing of the document was obtained.
    withheld: bool = False

    @property
    def text(self) -> str:
        """The body decoded, for text/*, JSON and XML; "" for anything else, so
        a PDF is never mistaken for a page of mojibake."""
        if not _TEXTUAL.match(self.content_type or ""):
            return ""
        return decode_text(self.content, self.headers.get("content-type", ""))

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()


def decode_text(content: bytes, content_type_header: str = "") -> str:
    """Bytes to text: BOM, then the header's charset, then a charset the
    document declares, then UTF-8. Never raises: an undecodable byte becomes
    U+FFFD rather than losing the page."""
    for bom, codec in ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"),
                       (codecs.BOM_UTF16_BE, "utf-16")):
        if content.startswith(bom):
            return content.decode(codec, "replace")
    candidates = []
    declared = _CHARSET.search(content_type_header or "")
    if declared:
        candidates.append(declared.group(1))
    sniffed = _DECLARED_ENCODING.search(content[:4096])
    if sniffed:
        candidates.append(sniffed.group(1).decode("ascii", "replace"))
    for name in candidates:
        try:
            if codecs.lookup(name).name in _NOT_DOCUMENT_CODECS:
                continue
            return content.decode(name, "replace")
        except (LookupError, ValueError):
            # A label that names no codec, or one of Python's bytes-to-bytes
            # codecs ("base64", "rot13"). The page's claim is wrong, not the
            # page: raised from here it ended the whole lookup.
            continue
    return content.decode("utf-8", "replace")


def _host(url: httpx.URL) -> str:
    try:
        host = url.host or ""
    except UnicodeError:
        # httpx decodes a host that starts "xn--" in order to show it, and a
        # malformed A-label ("xn--a-") fails with idna.IDNAError. Escaping from
        # here it left get() as neither Barrier nor FetchError and failed the
        # lookup; as "" the URL is refused as having no host. No registry lets
        # such a name be registered, so nothing real is lost.
        return ""
    return host.lower().rstrip(".")


def _valid_a_label(label: str) -> bool:
    try:
        idna.decode(label)
    except ValueError:      # idna.IDNAError is a UnicodeError, so a ValueError
        return False
    return True


def _address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """An address as a resolver reports it, IPv4-mapped IPv6 unwrapped, or None."""
    try:
        address = ipaddress.ip_address(str(text))
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def _is_public(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    # is_global alone is not enough: Python counts 224.0.0.0/4 as global.
    return address.is_global and not (
        address.is_private or address.is_loopback or address.is_link_local
        or address.is_reserved or address.is_multicast or address.is_unspecified)


def _system_addresses(name: str) -> list[str]:
    """Every address the system resolver gives for `name`, as text."""
    return [info[4][0] for info in socket.getaddrinfo(name, None, proto=socket.IPPROTO_TCP)]


def _port(url: httpx.URL) -> int | None:
    return url.port or _DEFAULT_PORTS.get(url.scheme)


def _ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The address `host` names, when it is an address and not a name.

    Includes the legacy IPv4 spellings that `ipaddress` rejects but the system
    resolver accepts: "127.1", "2130706433", "0x7f000001". httpx passes those
    through as hostnames and getaddrinfo then turns them into 127.0.0.1, so a
    check that only understood dotted quads would wave a loopback request past.
    """
    bare = host.strip("[]")
    try:
        address = ipaddress.ip_address(bare)
    except ValueError:
        address = None
    if address is None:
        labels = bare.split(".")
        if labels and all(re.fullmatch(r"0x[0-9a-f]*|\d+", label) for label in labels):
            try:
                address = ipaddress.IPv4Address(socket.inet_aton(bare))
            except OSError:
                return ipaddress.IPv4Address("0.0.0.0")   # numeric but invalid: refuse it
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address


def refusal_reason(url: str | httpx.URL) -> str | None:
    """Why the fetcher will not send anything to `url`, or None when it will."""
    try:
        parsed = url if isinstance(url, httpx.URL) else httpx.URL(str(url))
    except Exception as exc:
        return f"is not a URL ({type(exc).__name__})"
    if parsed.scheme not in ("http", "https"):
        return f"uses the {parsed.scheme or 'empty'!r} scheme; only http and https are fetched"
    if parsed.userinfo:
        return "carries credentials in the URL, which would be sent as a login"
    # Checked on the encoded form, label by label: httpx only decodes a host
    # whose FIRST label is an A-label, so "www.xn--a-.example" would otherwise
    # pass where "xn--a-.example" is refused.
    if any(label.startswith("xn--") and not _valid_a_label(label)
           for label in parsed.raw_host.decode("ascii", "replace").lower().split(".")):
        return "is not a valid international domain name"
    host = _host(parsed)
    if not host:
        return "has no host"
    # A company publishes its reports on the scheme's own port. Any other port
    # is where services that were never meant to be public listen, this
    # platform's own among them (8000-8110), and a public name for a private
    # address on one (10.0.0.7.nip.io:8000) is how a page reaches them.
    if parsed.port is not None and parsed.port != _DEFAULT_PORTS[parsed.scheme]:
        return f"names port {parsed.port}; only the scheme's default port is fetched"
    if host in ("localhost", "ip6-localhost", "ip6-loopback") or host.endswith(".localhost"):
        return "is localhost"
    address = _ip_literal(host)
    if address is not None:
        if not _is_public(address):
            return f"is a non-public address ({address})"
        return None
    if ":" in host:
        return "is not a valid address"
    if "." not in host:
        # A single-label name resolves through the local search domain: in this
        # platform's own compose file "gateway", "auth" and "document" are all
        # valid hosts. No company publishes its annual report on one.
        return "is a single-label name, which resolves inside the local network"
    for suffix in _INTERNAL_SUFFIXES:
        if host == suffix or host.endswith("." + suffix):
            return f"is under .{suffix}, which is never a public site"
    return None


def looks_like_login(url: str | httpx.URL) -> bool:
    """Whether `url` is a sign-in endpoint: a sign-in path segment, a sign-in
    host, or an identity provider."""
    try:
        parsed = url if isinstance(url, httpx.URL) else httpx.URL(str(url))
    except Exception:
        return False
    host = _host(parsed)
    if host.split(".")[0] in _LOGIN_HOST_LABELS:
        return True
    if any(host == idp or host.endswith("." + idp) for idp in _IDENTITY_PROVIDERS):
        return True
    for segment in parsed.path.lower().split("/"):
        stem, dot, extension = segment.rpartition(".")
        if not dot or extension not in _SCRIPT_EXTENSIONS:
            stem = segment
        if stem in _LOGIN_SEGMENTS or _LOGIN_SEGMENT_PREFIX.match(stem):
            return True
    return False


def _challenge_url(url: httpx.URL) -> str | None:
    """The vendor whose challenge `url` points into, or None."""
    host, path = _host(url), url.path.lower()
    if "/cdn-cgi/challenge-platform" in path:
        return "a Cloudflare challenge"
    if "/_incapsula_resource" in path:
        return "an Imperva Incapsula challenge"
    if "/_sec/cp_challenge" in path:
        return "an Akamai bot-manager challenge"
    if host == "captcha-delivery.com" or host.endswith(".captcha-delivery.com"):
        return "a DataDome challenge"
    if host == "perfdrive.com" or host.endswith(".perfdrive.com"):
        return "a Radware bot-manager challenge"
    if (host == "google.com" or host.endswith(".google.com")) and path.startswith("/sorry"):
        return "Google's unusual-traffic check"
    # A segment that NAMES a captcha ("/captcha", "/px-captcha", "/recaptcha.html"),
    # not one that merely contains the word: "/captcha-free-access/" is a page.
    for segment in path.split("/"):
        stem, dot, extension = segment.rpartition(".")
        if _CAPTCHA_SEGMENT.match(stem if dot and extension in _SCRIPT_EXTENSIONS else segment):
            return "a captcha"
    return None


def _same_authority(a: httpx.URL, b: httpx.URL) -> bool:
    """Whether Authorization may follow a redirect from `a` to `b`: the same
    host and port, and never from https down to http."""
    if _host(a) != _host(b):
        return False
    if a.scheme == "https" and b.scheme != "https":
        return False
    if a.scheme == b.scheme:
        return _port(a) == _port(b)
    # http -> https on the same host, both on their default ports
    return a.port is None and b.port is None


def _is_html(content_type: str, content: bytes) -> bool:
    """Whether a body is an HTML page, by its header or by its first bytes.

    Sniffed as well as declared because a bot manager answers a request for a
    PDF with its challenge PAGE, and does not always change the content type to
    say so."""
    if "html" in content_type:
        return True
    if "json" in content_type:
        return False
    head = content[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith(b"%pdf"):
        return False
    return head.startswith((b"<!doctype html", b"<html")) or any(
        tag in head for tag in (b"<html", b"<head", b"<body"))


def is_page(fetched: Fetched) -> bool:
    """Whether an answer is an HTML page, judged as `get` judged it when it
    decided whether to read the answer for a login or a human check. A caller
    that asked for a page or a listing and got a file back tells the two apart
    the same way, so it never treats as a page what was never inspected as one."""
    return _is_html(fetched.content_type, fetched.content)


def _human_check(page: str, *, readable: bool) -> str | None:
    """The challenge `page` is, or None. `readable` says the page may be read
    as a page: a 2xx answer to a request for one. Only there does a captcha
    widget count just on a page short enough to be the challenge itself
    (INTERSTITIAL_TEXT_CHARS). Anywhere else, an error page or an answer to a
    request for a document or robots.txt, the page is the site's answer and a
    widget on it is the gate however long it is. An interstitial's own marker
    counts on any page."""
    short: bool | None = None
    for pattern, name, widget in _HUMAN_CHECKS:
        if not pattern.search(page):
            continue
        if widget and readable:
            if short is None:
                short = len(_visible_text(page)) <= INTERSTITIAL_TEXT_CHARS
            if not short:
                continue
        return name
    return None


# Elements whose content a visitor is never offered, whatever their markup
# says: what is inside them is not a link a reader could follow.
_UNOFFERED = frozenset({"script", "style", "noscript", "template"})
# Elements with no closing tag; they never hold an anchor, so they are not
# pushed onto the ancestry.
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
                   "meta", "param", "source", "track", "wbr"})
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)


def _hides(tag: str, attrs: dict[str, str | None]) -> bool:
    if tag in _UNOFFERED or "hidden" in attrs:
        return True
    if (attrs.get("aria-hidden") or "").strip().lower() == "true":
        return True
    return bool(_HIDDEN_STYLE.search(attrs.get("style") or ""))


class _DocumentLinks(HTMLParser):
    """The document links a VISITOR is offered: anchors whose path ends in a
    document extension and that no ancestor hides.

    A parse rather than a pattern because hiding is inherited. The first
    version scanned anchors with a regular expression and so could see only
    the anchor's own markup: a captcha gate carrying
    `<a href='.../geschaeftsbericht-2025.pdf' hidden>` after its form was read
    as a listing, its widget as a signup form's, and the file behind the
    captcha was fetched through the link the site hides from the people it
    makes solve it (closing review, round six, N1). The same hidden link
    inside a `display:none` wrapper, a `<noscript>` or a `<template>` is just as
    hidden, and only an ancestry can say so.

    A link back to the page's own address with a document extension is not a
    listing's link either: that is the gate naming the file it guards.
    """

    def __init__(self, own_path: str) -> None:
        super().__init__(convert_charrefs=True)
        self.own_path = own_path.rstrip("/").lower()
        self.stack: list[tuple[str, bool]] = []
        self.found = False

    def _hidden(self) -> bool:
        return bool(self.stack) and self.stack[-1][1]

    def handle_starttag(self, tag, attrs):  # noqa: D401 - HTMLParser hook
        attributes = {k.lower(): v for k, v in attrs}
        hidden = self._hidden() or _hides(tag, attributes)
        if tag == "a" and not hidden and not self.found:
            href = (attributes.get("href") or "").strip()
            try:
                path = unquote(urlsplit(href).path).lower()
            except ValueError:
                path = ""
            if path.endswith(DOCUMENT_EXTENSIONS):
                stem = path.rsplit(".", 1)[0].rstrip("/")
                if not self.own_path or stem != self.own_path:
                    self.found = True
        if tag not in _VOID:
            self.stack.append((tag, hidden))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID and self.stack and self.stack[-1][0] == tag:
            self.stack.pop()

    def handle_endtag(self, tag):
        # Unwind to the matching element; an end tag with no open match is
        # markup noise and changes nothing. A browser's error recovery would
        # do the same, and an ancestry that drifted would only ever hide MORE
        # (an unclosed hidden element keeps hiding), which errs closed.
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                return


def _links_a_document(page: str, own_path: str = "") -> bool:
    """Whether `page` OFFERS a visitor a link to a document file (see
    `_DocumentLinks`). A file named in a script, a comment, the text, a query
    string, the action of the form the captcha guards, a hidden element, or a
    link back to the page's own address is no such link: a download gate names
    its file in exactly those places, and is not a listing for it."""
    scanner = _DocumentLinks(own_path)
    try:
        scanner.feed(page)
        scanner.close()
    except Exception:  # a page the parser cannot read is no listing: closed
        return False
    return scanner.found


def _visible_text(page: str) -> str:
    """What a reader of the page would see as text, whitespace collapsed."""
    text = _TAG.sub(" ", _INVISIBLE.sub(" ", page))
    return " ".join(html.unescape(text).split())


def _block_page(page: str) -> str | None:
    for pattern, name in _BLOCK_PAGES:
        if pattern.search(page):
            return name
    return None


def _login_on_page(page: str, base: httpx.URL) -> str | None:
    """What on an HTML page makes it a login, or None."""
    if _PASSWORD_INPUT.search(page):
        return "the page asks for a password"
    for action in _FORM_ACTION.findall(page):
        try:
            target = base.join(action)
        except Exception:
            continue
        if looks_like_login(target):
            return f"the page's form posts to a sign-in endpoint ({mask_secrets(str(target))})"
    for target in _refresh_targets(page, base):
        if looks_like_login(target):
            return f"the page refreshes to a sign-in page ({mask_secrets(str(target))})"
    return None


def _refresh_targets(page: str, base: httpx.URL) -> list[httpx.URL]:
    """Where a <meta http-equiv="refresh"> would send a browser. Not followed:
    a refresh is a browser behaviour, and the only reason to read one is to
    notice that it leads to a sign-in or a challenge."""
    targets = []
    for tag in _META_TAG.findall(page):
        if "refresh" not in tag:
            continue
        found = _REFRESH_URL.search(tag)
        if found:
            try:
                targets.append(base.join(found.group(1)))
            except Exception:
                continue
    return targets


def _page_text(content: bytes, content_type_header: str) -> str:
    return decode_text(content[:INSPECT_BYTES], content_type_header).lower()


class _NoCookies(CookiePolicy):
    """A cookie policy that accepts nothing and returns nothing. The jar stays
    empty however many Set-Cookie headers arrive, so there is never a cookie
    for httpx to attach."""
    netscape = True
    rfc2965 = False
    hide_cookie2 = True

    def set_ok(self, cookie, request):
        return False

    def return_ok(self, cookie, request):
        return False

    def domain_return_ok(self, domain, request):
        return False

    def path_return_ok(self, path, request):
        return False


class _MaskSecretsInUrls(logging.Filter):
    """Masks credential query values in httpx's "HTTP Request: GET <url>" line.

    httpx logs the full request URL at INFO, and for SerpApi, DART and EDINET
    the URL carries the key. The platform's redacting formatter covers the
    `cam` logger only, and its list does not name DART's or EDINET's parameter."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - a malformed record is left alone
            return True
        masked = _SECRET_IN_TEXT.sub(r"\1=***", message)
        if masked != message:
            record.msg, record.args = masked, ()
        return True


def _install_log_mask() -> None:
    logger = logging.getLogger("httpx")
    if not any(isinstance(f, _MaskSecretsInUrls) for f in logger.filters):
        logger.addFilter(_MaskSecretsInUrls())


def _checked_user_agent(user_agent: str) -> str:
    value = (user_agent or "").strip()
    if not value:
        raise ValueError("the retrieval fetcher needs a User-Agent that names the operator")
    if any(ch in value for ch in "\r\n\x00"):
        raise ValueError("a User-Agent may not contain control characters")
    if _BROWSER_UA.search(value):
        raise ValueError(f"refused User-Agent {value!r}: it impersonates a browser. The "
                         "fetcher identifies itself as what it is (spec §5).")
    if _CRAWLER_UA.search(value):
        raise ValueError(f"refused User-Agent {value!r}: it impersonates a search engine's "
                         "crawler, which sites allow in on trust (spec §5).")
    return value


def _checked_headers(headers: dict | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in (headers or {}).items():
        canonical = ALLOWED_HEADERS.get(str(name).lower())
        if canonical is None:
            raise ValueError(f"refused request header {name!r}: the fetcher sends only "
                             "Accept and Authorization")
        if not isinstance(value, str) or any(ch in value for ch in "\r\n\x00"):
            raise ValueError(f"refused value for {canonical}: it must be a single-line string")
        out[canonical] = value
    return out


class PoliteFetcher:
    """GET, politely, and stop at the first sign that the site does not want us.

    Meant to live for ONE lookup. The barred-host memory is what makes "never
    retry" hold within a lookup; a fetcher shared across lookups would carry one
    entity's barrier into the next entity's search, and its politeness clock
    would be shared across threads it was not written for.
    """

    def __init__(self, *, user_agent: str, timeout: float = 20.0,
                 max_bytes: int = 60_000_000, min_interval: float = 1.0,
                 transport: httpx.BaseTransport | None = None,
                 sleep=time.sleep, clock=time.monotonic,
                 dns_resolver: Callable[[str], Iterable[str]] | None = None):
        """`dns_resolver(name)` gives the addresses a name resolves to, as text.
        On the real network (no `transport`) it defaults to the system
        resolver, so every name is screened before it is sent to. With an
        injected transport there is no network to reach and nothing is
        resolved, unless a test injects a resolver as well."""
        self.user_agent = _checked_user_agent(user_agent)
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        if min_interval < 0:
            raise ValueError("min_interval may not be negative")
        self.timeout = float(timeout)
        self.max_bytes = int(max_bytes)
        self.min_interval = float(min_interval)
        self._sleep = sleep
        self._clock = clock
        if dns_resolver is None and transport is None:
            dns_resolver = _system_addresses
        self._dns_resolver = dns_resolver
        # (method, url) of every request that reached the transport, URL masked.
        # Recorded by the hook that sits immediately before the wire, so it lists
        # what was SENT, not what was attempted.
        self.requests: list[tuple[str, str]] = []
        self._last_at: dict[str, float] = {}
        self._barred: dict[str, Barrier] = {}
        _install_log_mask()
        self._client = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(self.timeout),
            follow_redirects=False,
            cookies=CookieJar(policy=_NoCookies()),
            headers={"User-Agent": self.user_agent},
            event_hooks={"request": [self._on_wire]},
        )

    @property
    def product_token(self) -> str:
        """This fetcher's robots.txt product token."""
        return product_token(self.user_agent)

    @property
    def barred_hosts(self) -> dict[str, Barrier]:
        """Hosts that presented a barrier, and the barrier each presented."""
        return dict(self._barred)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "PoliteFetcher":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _on_wire(self, request: httpx.Request) -> None:
        """The last thing that runs before a request is sent. Refuses rather
        than corrects: if any of these is ever true, the code that built the
        request is wrong and should fail loudly, not be quietly patched up."""
        if request.method != "GET":
            raise RuntimeError(f"refused to send {request.method}: the retrieval fetcher "
                               "sends GET only (spec §5)")
        if "cookie" in request.headers:
            raise RuntimeError("refused to send a Cookie: the retrieval fetcher never sends one")
        if request.headers.get("user-agent") != self.user_agent:
            raise RuntimeError("refused to send a request under a different User-Agent")
        if request.headers.get("content-length", "0") != "0" or "transfer-encoding" in request.headers:
            raise RuntimeError("refused to send a request body")
        self.requests.append((request.method, mask_secrets(str(request.url))))

    def get(self, url: str, *, params: dict | None = None,
            headers: dict | None = None,
            screen: Callable[[str], str | None] | None = None,
            expect: str = "document", withhold_files: bool = False) -> Fetched:
        """GET `url`, following up to five redirects, each re-checked.

        Raises Barrier when the site declines automated access and FetchError
        when there is simply no document; nothing else, whatever the site
        sends. Returns only a 2xx response that is neither a login, a block
        page nor a human check.

        `expect` is what the caller asked for: "page" for HTML it means to
        read, "listing" for such a page at a download-shaped address,
        "document" for a file (the default), "robots" for robots.txt. It
        decides only how a captcha widget on a 2xx HTML answer is read: asked
        for a page, a widget on a long page guards a form on it and the page is
        returned; asked for a listing, the same only when the page links a
        document file; asked for anything else, the answer is the gate and a
        Barrier. Anything but those four is the caller's bug, a ValueError
        raised before anything is sent.

        `screen(hop_url)` is asked about EVERY hop, the URL itself and each
        redirect target, before anything is sent to it. It sees the URL as
        httpx will send it (host lower-cased, U+3002 and its kin folded to ".",
        IDNA-encoded) and unmasked, because it must judge what is sent, so it
        must not record it. It is asked after the fetcher's own checks, so a
        hop into a sign-in page or a challenge is still the barrier it is. A
        reason refuses the hop: FetchError("refused_url", hop_url, None,
        "refused before sending: <reason>"), and nothing is sent to it. A
        Barrier the screen raises (it may read robots.txt through this
        fetcher) passes through as that barrier; any other failure of the
        screen is a refusal, because a screen that could not decide has not
        said yes.

        `withhold_files` (with "page" or "listing"): when the answer is a FILE,
        its body is not read - the headers and at most the first kilobyte, to
        tell a file from a page mislabelled as one, are all that arrive - and
        the result is `withheld`. For the one request made before a site's four
        checks have been answered, the page its proof is read on: an address
        the search offered as a page that hands out the report itself must not
        deliver the report before its site's terms are read (§4, "before any
        automated download"; closing review, round six, N2)."""
        extra = _checked_headers(headers)
        if expect not in EXPECTS:
            # Refused rather than read as the nearest of the four: a typo
            # quietly taken as "page" would let a document's gate through.
            raise ValueError(f"unknown expectation {expect!r}; expected one of {EXPECTS}")
        try:
            return self._get(url, params, extra, screen, expect, withhold_files)
        except (Barrier, FetchError):
            raise
        except Exception as exc:
            # Whatever went wrong below here, the engine's contract with this
            # module is Barrier or FetchError: anything else ends the lookup,
            # and every kind not yet tried with it. Logged without the
            # traceback, whose frames hold the unmasked URL and its key.
            kind = type(exc).__name__
            _log.warning("retrieval fetch of %s failed unexpectedly: %s: %s", mask_secrets(str(url)),
                         kind, _SECRET_IN_TEXT.sub(r"\1=***", str(exc))[:200])
            raise FetchError(FETCH_SERVER_ERROR, str(url), None,
                             f"the exchange could not be handled ({kind})") from None

    def _get(self, url: str, params: dict | None, extra: dict[str, str],
             screen: Callable[[str], str | None] | None, expect: str,
             withhold: bool = False) -> Fetched:
        try:
            current = httpx.URL(str(url))
            if params:
                current = current.copy_merge_params(params)
            current = current.copy_with(fragment=None)
        except Exception as exc:
            raise FetchError(FETCH_REFUSED_URL, str(url), detail=f"not a URL ({type(exc).__name__})")
        requested = mask_secrets(str(current))
        redirects: list[str] = []
        visited: set[str] = set()
        set_cookie = False
        referrer: httpx.URL | None = None

        for _hop in range(MAX_REDIRECTS + 1):
            self._screen(current, referrer)
            if screen is not None:
                self._ask(screen, current)
            visited.add(str(current))
            host = _host(current)
            self._pace(host)
            # Resolved after the wait, not before it, so the answer judged is
            # as close as it can be to the one the connection will use.
            self._screen_addresses(current)
            try:
                response = self._send(current, extra)
                try:
                    location = self._answer(current, response)
                    if location is None:
                        return self._fetched(requested, current, response, redirects, expect,
                                             withhold)
                    set_cookie = set_cookie or "set-cookie" in response.headers
                finally:
                    response.close()
            except Barrier as barrier:
                self._barred.setdefault(host, barrier)
                raise
            finally:
                self._last_at[host] = self._clock()

            try:
                following = current.join(location).copy_with(fragment=None)
            except Exception:
                raise FetchError(FETCH_REFUSED_URL, str(current), response.status_code,
                                 f"redirects to something that is not a URL ({location[:120]!r})")
            redirects.append(mask_secrets(str(current)))
            if str(following) in visited:
                if set_cookie:
                    # Set a cookie, send the client back where it came from, and
                    # wait for the cookie to return: a test of whether the client
                    # behaves like a browser. Passing it means sending the cookie.
                    raise self._bar(host, Barrier(
                        BARRIER_HUMAN_CHECK, str(current), response.status_code,
                        "the site sets a cookie and redirects back until the cookie is "
                        "returned; the fetcher never sends cookies"))
                raise FetchError(FETCH_SERVER_ERROR, str(current), response.status_code,
                                 "redirect loop")
            if "Authorization" in extra and not _same_authority(current, following):
                # The credential belongs to the host it was issued for. A redirect
                # to anyone else must not carry it, and once dropped it stays
                # dropped even if the chain later comes back.
                extra = {k: v for k, v in extra.items() if k != "Authorization"}
            referrer, current = current, following

        raise FetchError(FETCH_SERVER_ERROR, requested, None,
                         f"more than {MAX_REDIRECTS} redirects")

    def _bar(self, host: str, barrier: Barrier) -> Barrier:
        self._barred.setdefault(host, barrier)
        return barrier

    def _screen(self, url: httpx.URL, referrer: httpx.URL | None) -> None:
        """Everything decided about a URL before a byte is sent to it."""
        reason = refusal_reason(url)
        if reason:
            raise FetchError(FETCH_REFUSED_URL, str(url), None, f"refused before sending: the URL {reason}")
        host = _host(url)
        earlier = self._barred.get(host)
        if earlier is not None:
            raise Barrier(earlier.kind, str(url), None,
                          f"{host} already presented a {earlier.kind} barrier at {earlier.url}; "
                          "the fetcher does not ask again")
        # A redirect INTO a sign-in page or a challenge is the referring site
        # declining us; the page itself is never requested, so nothing is ever
        # offered to it, not even a GET.
        presenter = referrer or url
        presenter_host = _host(presenter)
        if looks_like_login(url):
            what = "redirects to a sign-in page" if referrer else "is a sign-in page"
            raise self._bar(presenter_host, Barrier(
                BARRIER_LOGIN, str(presenter), None, f"{what} ({mask_secrets(str(url))})"))
        vendor = _challenge_url(url)
        if vendor:
            what = "redirects to" if referrer else "is"
            raise self._bar(presenter_host, Barrier(
                BARRIER_HUMAN_CHECK, str(presenter), None,
                f"{what} {vendor} ({mask_secrets(str(url))})"))

    @staticmethod
    def _ask(screen: Callable[[str], str | None], url: httpx.URL) -> None:
        """The caller's verdict on one hop, before anything is sent to it."""
        hop = str(url)
        try:
            reason = screen(hop)
        except Barrier:
            raise
        except FetchError as error:
            reason = f"the screen could not decide ({error})"
        except Exception as exc:
            reason = f"the screen could not decide ({type(exc).__name__})"
        if reason is not None:
            raise FetchError(FETCH_REFUSED_URL, hop, None,
                             f"refused before sending: {reason or 'the screen gave no reason'}")

    def _screen_addresses(self, url: httpx.URL) -> None:
        """Refuse a NAME that resolves to any address outside the public range.

        This narrows DNS rebinding; it does not close it. The connection asks
        the resolver again, and a hostile name with a short TTL can give a
        public address here and a private one there. The deployment's egress
        policy is the real control. What this does stop is the plain case a
        public page can set up with no rebinding at all: a name such as
        10.0.0.7.nip.io, which always resolves to the private address it spells.
        """
        if self._dns_resolver is None:
            return
        name = url.raw_host.decode("ascii", "replace")     # what the connection resolves
        if _ip_literal(name) is not None:
            return          # an address, not a name: refusal_reason has judged it
        try:
            answers = list(self._dns_resolver(name))
        except (OSError, UnicodeError):
            # A name that does not resolve here is not a refusal: the request
            # would fail on its own, and saying so is the network's job.
            return
        except Exception as exc:
            raise FetchError(FETCH_REFUSED_URL, str(url), None,
                             f"refused before sending: the addresses of {name} could not be "
                             f"checked ({type(exc).__name__})")
        for answer in answers:
            address = _address(answer)
            # ANY, not all: the connection may use whichever answer it likes.
            if address is None or not _is_public(address):
                raise FetchError(FETCH_REFUSED_URL, str(url), None,
                                 f"refused before sending: {name} resolves to a non-public "
                                 f"address ({answer})")

    def _pace(self, host: str) -> None:
        last = self._last_at.get(host)
        if last is None or self.min_interval <= 0:
            return
        wait = self.min_interval - (self._clock() - last)
        if wait > 0:
            self._sleep(wait)

    def _send(self, url: httpx.URL, headers: dict[str, str]) -> httpx.Response:
        request = self._client.build_request("GET", url, headers=headers)
        if "cookie" in request.headers:
            del request.headers["cookie"]
        try:
            return self._client.send(request, stream=True, follow_redirects=False)
        except httpx.TimeoutException as exc:
            raise FetchError(FETCH_NETWORK, str(url), None, f"timed out ({type(exc).__name__})")
        except (httpx.InvalidURL, httpx.UnsupportedProtocol) as exc:
            raise FetchError(FETCH_REFUSED_URL, str(url), None, f"{type(exc).__name__}")
        except idna.IDNAError:
            # httpx builds a redirect's next request even when it is told not to
            # follow it, and a Location naming a malformed A-label
            # ("https://xn--a-.example/") fails in there. The site answered; the
            # place it points to is refused, and nothing is sent to it.
            raise FetchError(FETCH_REFUSED_URL, str(url), None,
                             "redirects to a host that is not a valid international domain name")
        except httpx.TransportError as exc:
            # The message can quote the URL, key and all; masked before it is kept.
            message = _SECRET_IN_TEXT.sub(r"\1=***", str(exc))[:200]
            raise FetchError(FETCH_NETWORK, str(url), None, f"{type(exc).__name__}: {message}")

    def _answer(self, url: httpx.URL, response: httpx.Response) -> str | None:
        """Classify a response: the Location to follow, None for a document to
        read, or an exception for everything else."""
        status = response.status_code
        if status in _REDIRECT_STATUSES and response.headers.get("location"):
            return response.headers["location"]
        if 300 <= status < 400:
            raise FetchError(FETCH_SERVER_ERROR, str(url), status, "a redirect with nowhere to go")
        if status in (401, 407):
            scheme = (response.headers.get("www-authenticate")
                      or response.headers.get("proxy-authenticate") or "").split()
            raise Barrier(BARRIER_LOGIN, str(url), status,
                          "the site asks for credentials" + (f" ({scheme[0][:40]})" if scheme else ""))
        if 200 <= status < 300:
            return None
        if status < 400:
            raise FetchError(FETCH_SERVER_ERROR, str(url), status, f"unexpected HTTP {status}")

        # Every remaining status is an error, and its page is read before the
        # status is believed (read once: the body is a stream).
        page = self._error_page(response)
        block = _block_page(page)
        human = None if block else _human_check(page, readable=False)
        named = block or human
        retry_after = response.headers.get("retry-after")
        if status in (403, 451):
            raise Barrier(BARRIER_BLOCKED, str(url), status,
                          _refusal_detail("the site refuses the request", named, retry_after))
        if status == 429:
            raise Barrier(BARRIER_RATE_LIMITED, str(url), status,
                          _refusal_detail("the site is rate limiting this client", named, retry_after))
        if status == 503 and (retry_after or human):
            raise Barrier(BARRIER_RATE_LIMITED, str(url), status,
                          _refusal_detail("the site is shedding automated traffic", named, retry_after))
        # The status says only "error", so the page decides. AWS WAF answers
        # its CAPTCHA with 405 and a bot manager may use any 4xx or 5xx: read
        # as no document, the engine went on to ask the same site for its next
        # URL, and a site that has declined us once is never asked again.
        if block:
            raise Barrier(BARRIER_BLOCKED, str(url), status, f"the page is {block}")
        if human:
            raise Barrier(BARRIER_HUMAN_CHECK, str(url), status, f"the page is {human}")
        if status == 503:
            raise FetchError(FETCH_SERVER_ERROR, str(url), status, "service unavailable")
        if status in (404, 410):
            raise FetchError(FETCH_NOT_FOUND, str(url), status, "no document at this address")
        if status >= 500:
            raise FetchError(FETCH_SERVER_ERROR, str(url), status, "server error")
        raise FetchError(FETCH_SERVER_ERROR, str(url), status, f"unexpected HTTP {status}")

    def _error_page(self, response: httpx.Response) -> str:
        """The start of an error response's HTML page, lower-cased; "" when it
        is not HTML or cannot be read. A body that cannot be read changes
        nothing: the status alone then decides."""
        try:
            body = self._read(response, ERROR_BODY_BYTES, truncate=True)
        except FetchError:
            return ""
        if not _is_html(_media_type(response), body):
            return ""
        return _page_text(body, response.headers.get("content-type", ""))

    def _read(self, response: httpx.Response, limit: int, *, truncate: bool) -> bytes:
        """The body, never more than `limit` bytes of it. Counted chunk by chunk
        as it arrives, so an oversized or endless body is abandoned at the limit
        instead of being read in full and measured afterwards."""
        url = str(response.request.url)
        declared = response.headers.get("content-length", "")
        if not truncate and declared.isdigit() and int(declared) > limit:
            raise FetchError(FETCH_TOO_LARGE, url, response.status_code,
                             f"declares {int(declared):,} bytes; the limit is {limit:,}")
        body = bytearray()
        try:
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > limit:
                    if truncate:
                        return bytes(body[:limit])
                    raise FetchError(FETCH_TOO_LARGE, url, response.status_code,
                                     f"more than {limit:,} bytes")
        except httpx.DecodingError as exc:
            raise FetchError(FETCH_SERVER_ERROR, url, response.status_code,
                             f"the body could not be decoded ({type(exc).__name__})")
        except httpx.TransportError as exc:
            raise FetchError(FETCH_NETWORK, url, response.status_code,
                             f"the connection failed mid-body ({type(exc).__name__})")
        return bytes(body)

    def _read_unless_a_file(self, response: httpx.Response,
                            content_type: str) -> tuple[bytes, bool]:
        """The first kilobyte, then: a file's body is left unread (True), and a
        page - mislabelled, as challenge pages sometimes are, as
        application/pdf - is read to the end like any other (False). One
        iterator throughout, so the page's rest continues where the sniff
        stopped."""
        url = str(response.request.url)
        declared = response.headers.get("content-length", "")
        body = bytearray()
        try:
            chunks = response.iter_bytes()
            for chunk in chunks:
                body += chunk
                if len(body) >= _SNIFF_BYTES:
                    break
            if not _is_html(content_type, bytes(body[:_SNIFF_BYTES])):
                return b"", True
            if declared.isascii() and declared.isdigit() and int(declared) > self.max_bytes:
                raise FetchError(FETCH_TOO_LARGE, url, response.status_code,
                                 f"declares {int(declared):,} bytes; the limit is "
                                 f"{self.max_bytes:,}")
            for chunk in chunks:
                body += chunk
                if len(body) > self.max_bytes:
                    raise FetchError(FETCH_TOO_LARGE, url, response.status_code,
                                     f"more than {self.max_bytes:,} bytes")
        except httpx.DecodingError as exc:
            raise FetchError(FETCH_SERVER_ERROR, url, response.status_code,
                             f"the body could not be decoded ({type(exc).__name__})")
        except httpx.TransportError as exc:
            raise FetchError(FETCH_NETWORK, url, response.status_code,
                             f"the connection failed mid-body ({type(exc).__name__})")
        return bytes(body), False

    def _fetched(self, requested: str, url: httpx.URL, response: httpx.Response,
                 redirects: list[str], expect: str, withhold: bool = False) -> Fetched:
        content_type = _media_type(response)
        if withhold and expect in (EXPECT_PAGE, EXPECT_LISTING) \
                and not _could_be_a_page(content_type):
            content, withheld = self._read_unless_a_file(response, content_type)
            if withheld:
                return Fetched(
                    url=requested, final_url=mask_secrets(str(url)),
                    status=response.status_code, content_type=content_type, content=b"",
                    headers={k.lower(): v for k, v in response.headers.items()
                             if k.lower() != "set-cookie"},
                    redirects=list(redirects), withheld=True)
        else:
            content = self._read(response, self.max_bytes, truncate=False)
        if _is_html(content_type, content):
            page = _page_text(content, response.headers.get("content-type", ""))
            login = _login_on_page(page, url)
            if login:
                raise Barrier(BARRIER_LOGIN, str(url), response.status_code, login)
            # F5's ASM and others serve their block page with 200. Read as a
            # document it was "not the report", and the engine asked the same
            # site for its next URL; read as robots.txt it had no rules in it
            # and so allowed everything.
            block = _block_page(page)
            if block:
                raise Barrier(BARRIER_BLOCKED, str(url), response.status_code, f"the page is {block}")
            # Asked for a file and answered with a captcha page, the page is
            # the gate whatever its length; only a page asked for to be read
            # may carry a widget on a form (D1), and a listing only when it
            # links a document file, as a listing does and a gate does not (T3).
            readable = expect == EXPECT_PAGE or (expect == EXPECT_LISTING
                                                 and _links_a_document(page, url.path))
            vendor = _human_check(page, readable=readable)
            if vendor is None:
                vendor = next((_challenge_url(t) for t in _refresh_targets(page, url)
                               if _challenge_url(t)), None)
            if vendor:
                raise Barrier(BARRIER_HUMAN_CHECK, str(url), response.status_code,
                              f"the page is {vendor}")
        return Fetched(
            url=requested,
            final_url=mask_secrets(str(url)),
            status=response.status_code,
            content_type=content_type,
            content=content,
            headers={k.lower(): v for k, v in response.headers.items() if k.lower() != "set-cookie"},
            redirects=list(redirects),
        )


def _refusal_detail(base: str, named: str | None, retry_after: str | None) -> str:
    detail = f"{base}; the page is {named}" if named else base
    if retry_after:
        detail += f"; Retry-After {retry_after[:40]}, which the fetcher does not act on"
    return detail


# How much of a non-page answer is read to tell a file from a mislabelled page.
_SNIFF_BYTES = 1024


def _could_be_a_page(content_type: str) -> bool:
    """A media type a page may arrive under: text of any kind, (X)HTML, XML,
    JSON, or none declared. Anything else - application/pdf, octet-stream, an
    office or archive type - is a file unless its first kilobyte says page."""
    if not content_type:
        return True
    return (content_type.startswith("text/") or "html" in content_type
            or "xml" in content_type or "json" in content_type)


def _media_type(response: httpx.Response) -> str:
    return response.headers.get("content-type", "").split(";")[0].strip().lower()
