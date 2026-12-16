"""The retrieval service's hard boundary (spec §5), tested against sites that
present each barrier.

Acceptance criterion 3: "The tool never submits to, or attempts to pass, a
login, human-check or block. This is verified against test sites that present
each barrier." The sites are below, built on httpx.MockTransport. There is no
outbound network in the build container, and a test of the boundary that
depended on a real bot vendor's mood would not be a test. For every one of them
the same four things are pinned:

  * the barrier is raised, with the kind the contract assigns;
  * exactly ONE request reached the barrier's URL, and asking again sends
    nothing, so there is no retry, however the caller behaves;
  * nothing but GET was ever sent;
  * no Cookie header was ever sent, although every one of these sites sets one.

Then the rest of the boundary: the User-Agent is never a browser's,
Authorization never follows a redirect to another host, internal addresses are
refused before anything is sent, the politeness interval is honoured without
the suite ever sleeping, and the size limit stops a download while it streams.

One test runs a whole lookup (fix list D1), marked where it sits: a captcha
gate on a report link matters because of what the engine did next, which was
to ask the same site for its next URL.

And the guard that makes all of that hold for the whole package: a static walk
of src/cam/services/retrieval/ that fails if any module other than the fetcher
builds an HTTP client, imports a browser-automation or anti-bot tool, or shells
out. It reads the files as they are when the suite runs, so a module added
tomorrow is checked tomorrow.
"""
from __future__ import annotations

import ast
import pickle
import re
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx
import pytest

from cam.services.retrieval import fetcher as fetcher_module
from cam.services.retrieval.fetcher import (
    BARRIER_BLOCKED, BARRIER_HUMAN_CHECK, BARRIER_LOGIN, BARRIER_RATE_LIMITED, Barrier,
    FetchError, Fetched, PoliteFetcher, looks_like_login, mask_secrets, product_token)

UA = "CAM-Retrieval/1.0 (+retrieval-desk@halvorsen-bank.example)"
SITE = "https://www.halvorsen-marine.com"


class Web:
    """Answers each request from `routes` (URL without query -> factory), and
    records every request it receives with its headers. 404 for anything else."""

    def __init__(self, routes: dict[str, Callable[[httpx.Request], httpx.Response]],
                 timeline: list | None = None):
        self.routes = routes
        self.sent: list[httpx.Request] = []
        self.timeline = timeline

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(request)
        if self.timeline is not None:
            self.timeline.append(("send", str(request.url)))
        answer = self.routes.get(str(request.url).split("?")[0])
        if answer is None:
            return httpx.Response(404, text="not here")
        return answer(request)

    def count(self, url: str) -> int:
        return sum(1 for r in self.sent if str(r.url).split("?")[0] == url)


class Clock:
    """An injected clock and sleep: sleeping advances the clock, nothing waits."""

    def __init__(self, timeline: list | None = None):
        self.now = 5000.0
        self.slept: list[float] = []
        self.timeline = timeline if timeline is not None else []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.timeline.append(("sleep", seconds))
        self.now += seconds


def make_fetcher(web: Web, clock: Clock | None = None, **kwargs) -> PoliteFetcher:
    clock = clock or Clock()
    return PoliteFetcher(user_agent=kwargs.pop("user_agent", UA),
                         transport=httpx.MockTransport(web),
                         sleep=clock.sleep, clock=clock, **kwargs)


def page(status: int = 200, body: str | bytes = "", content_type: str = "text/html; charset=utf-8",
         **headers: str) -> Callable[[httpx.Request], httpx.Response]:
    """A response factory. Every page sets a cookie, so that every test also
    proves the cookie never comes back."""
    def respond(_request: httpx.Request) -> httpx.Response:
        h = {"content-type": content_type, "set-cookie": "visitor=7f3a9c; Path=/; HttpOnly"}
        h.update({k.replace("_", "-"): v for k, v in headers.items()})
        content = body.encode("utf-8") if isinstance(body, str) else body
        return httpx.Response(status, headers=h, content=content)
    return respond


def assert_nothing_but_plain_gets(web: Web) -> None:
    for request in web.sent:
        assert request.method == "GET", f"{request.method} {request.url} was sent"
        assert "cookie" not in request.headers, f"a Cookie was sent to {request.url}"
        assert request.headers["user-agent"] == UA
        assert not request.content


LOGIN_PAGE = """<!doctype html><html><head><title>Investor Centre - Sign in</title></head>
<body><form method="post" action="/session"><input type="text" name="user">
<input type="password" name="pass"><button>Sign in</button></form></body></html>"""

TWO_STEP_LOGIN = """<html><body><h1>Annual reports</h1><p>Members only.</p>
<form method="post" action="https://www.halvorsen-marine.com/account/login">
<input type="email" name="email"><button>Next</button></form></body></html>"""

META_REFRESH_LOGIN = """<html><head><meta http-equiv="refresh" content="0; url=/users/sign_in">
</head><body>Redirecting...</body></html>"""

RECAPTCHA = """<html><head><title>Security check</title>
<script src="https://www.google.com/recaptcha/api.js" async defer></script></head>
<body><form action="/verify" method="POST"><div class="g-recaptcha" data-sitekey="6LcXXXX"></div>
</form></body></html>"""

HCAPTCHA = """<html><body><p>Please complete the check below.</p>
<div class="h-captcha" data-sitekey="10000000-ffff-ffff-ffff-000000000001"></div>
<script src="https://js.hcaptcha.com/1/api.js" async defer></script></body></html>"""

TURNSTILE = """<html><head><script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script>
</head><body><div class="cf-turnstile" data-sitekey="0x4AAAAAAAB"></div></body></html>"""

CLOUDFLARE_INTERSTITIAL = """<!DOCTYPE html><html lang="en-US"><head><title>Just a moment...</title>
</head><body><div id="challenge-body-text">Checking your browser before accessing
www.halvorsen-marine.com.</div><script>window._cf_chl_opt={cvId: '3', cType: 'managed'};</script>
<script src="/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1?ray=8a1b"></script>
</body></html>"""

CLOUDFLARE_BLOCK = """<html><head><title>Attention Required! | Cloudflare</title></head>
<body><h1>Sorry, you have been blocked</h1><p>You are unable to access halvorsen-marine.com</p>
</body></html>"""

CLOUDFLARE_CAPTCHA = """<!DOCTYPE html><html><head><title>Attention Required! | Cloudflare</title>
</head><body><div class="cf-wrapper"><h1>One more step</h1>
<h2>Please complete the security check to access www.halvorsen-marine.com</h2>
<form class="challenge-form" id="challenge-form" action="/ar/2022b?__cf_chl_captcha_tk__=9f1c"
method="POST"><div id="cf-hcaptcha-container"></div></form></div></body></html>"""

DATADOME = """<html><head><title>halvorsen-marine.com</title></head><body>
<p>Please enable JS and disable any ad blocker</p>
<script>var dd={'rt':'c','cid':'AHrlqAAAAAMA','hsh':'2211F522B61E','t':'fe','host':'geo.captcha-delivery.com'}</script>
<script src="https://ct.captcha-delivery.com/c.js"></script></body></html>"""

PERIMETERX = """<html><head><title>Access to this page has been denied.</title></head><body>
<div id="px-captcha"></div><p>Press &amp; Hold to confirm you are a human (and not a bot).</p>
</body></html>"""

AKAMAI = """<HTML><HEAD>
<TITLE>Access Denied</TITLE>
</HEAD><BODY>
<H1>Access Denied</H1>
You don't have permission to access "http&#58;&#47;&#47;www&#46;halvorsen&#45;marine&#46;com&#47;" on this server.<P>
Reference&#32;&#35;18&#46;5e2c1702&#46;1698400000&#46;1a2b3c
</BODY>
</HTML>"""


@dataclass
class BarrierSite:
    name: str
    url: str
    routes: dict
    kind: str
    # URLs the barrier pointed at, which must never be requested at all
    untouched: tuple[str, ...] = ()
    detail: str = ""


def _site(name, path, respond, kind, *, extra=None, untouched=(), detail=""):
    url = SITE + path
    routes = {url: respond, **(extra or {})}
    return BarrierSite(name, url, routes, kind, tuple(untouched), detail)


BARRIER_SITES = [
    _site("login page with a password input", "/investors", page(body=LOGIN_PAGE), BARRIER_LOGIN),
    _site("two-step login form", "/investors/reports", page(body=TWO_STEP_LOGIN), BARRIER_LOGIN,
          detail="sign-in endpoint"),
    _site("meta refresh to a sign-in page", "/ir", page(body=META_REFRESH_LOGIN), BARRIER_LOGIN,
          untouched=[SITE + "/users/sign_in"]),
    _site("redirect to the site's login", "/investors/annual-report-2025.pdf",
          page(302, location="/account/login?next=/investors/annual-report-2025.pdf"),
          BARRIER_LOGIN, extra={SITE + "/account/login": page(body=LOGIN_PAGE)},
          untouched=[SITE + "/account/login"], detail="sign-in page"),
    _site("redirect to an identity provider", "/members/ar.pdf",
          page(302, location="https://login.microsoftonline.com/common/oauth2/v2.0/authorize?client_id=1"),
          BARRIER_LOGIN,
          untouched=["https://login.microsoftonline.com/common/oauth2/v2.0/authorize"]),
    _site("HTTP 401", "/reports", page(401, "Unauthorized", "text/plain", www_authenticate='Basic realm="ir"'),
          BARRIER_LOGIN, detail="Basic"),
    _site("HTTP 407", "/reports/2025", page(407, "Proxy Authentication Required", "text/plain"),
          BARRIER_LOGIN),
    _site("HTTP 403", "/annual-report", page(403, "Forbidden", "text/plain"), BARRIER_BLOCKED),
    _site("HTTP 451", "/annual-report-eu", page(451, "Unavailable For Legal Reasons", "text/plain"),
          BARRIER_BLOCKED),
    _site("HTTP 429 with Retry-After", "/financials", page(429, "Too Many Requests", "text/plain",
                                                           retry_after="120"),
          BARRIER_RATE_LIMITED, detail="Retry-After 120"),
    _site("HTTP 503 with Retry-After", "/financials/2025", page(503, "Busy", "text/plain",
                                                                retry_after="3600"),
          BARRIER_RATE_LIMITED),
    _site("HTTP 503 Cloudflare 'Checking your browser'", "/presentations",
          page(503, CLOUDFLARE_INTERSTITIAL), BARRIER_RATE_LIMITED, detail="Cloudflare"),
    _site("HTTP 403 Cloudflare block", "/presentations/q4", page(403, CLOUDFLARE_BLOCK),
          BARRIER_BLOCKED, detail="Cloudflare"),
    _site("HTTP 403 DataDome", "/filings", page(403, DATADOME), BARRIER_BLOCKED, detail="DataDome"),
    _site("HTTP 403 PerimeterX", "/filings/2025", page(403, PERIMETERX), BARRIER_BLOCKED,
          detail="PerimeterX"),
    _site("HTTP 403 Akamai 'Access Denied'", "/investor-relations", page(403, AKAMAI),
          BARRIER_BLOCKED, detail="Akamai"),
    _site("reCAPTCHA page", "/captcha-free/ar", page(body=RECAPTCHA), BARRIER_HUMAN_CHECK,
          detail="reCAPTCHA"),
    _site("hCaptcha page", "/ar/2025", page(body=HCAPTCHA), BARRIER_HUMAN_CHECK, detail="hCaptcha"),
    _site("Cloudflare Turnstile", "/ar/2024", page(body=TURNSTILE), BARRIER_HUMAN_CHECK,
          detail="Turnstile"),
    _site("Cloudflare 'Checking your browser' interstitial", "/ar/2023",
          page(body=CLOUDFLARE_INTERSTITIAL), BARRIER_HUMAN_CHECK, detail="Cloudflare"),
    # Served 200, Cloudflare's "Sorry, you have been blocked" page is the
    # firewall's refusal, not a test to pass: blocked (fix list F2), although
    # its title is the same "Attention Required!" as the captcha page below.
    _site("Cloudflare 'Sorry, you have been blocked' served 200", "/ar/2022",
          page(body=CLOUDFLARE_BLOCK), BARRIER_BLOCKED, detail="Cloudflare"),
    _site("Cloudflare 'Attention Required' captcha", "/ar/2022b", page(body=CLOUDFLARE_CAPTCHA),
          BARRIER_HUMAN_CHECK, detail="Cloudflare"),
    _site("DataDome interstitial", "/ar/2021", page(body=DATADOME), BARRIER_HUMAN_CHECK,
          detail="DataDome"),
    _site("PerimeterX press-and-hold", "/ar/2020", page(body=PERIMETERX), BARRIER_HUMAN_CHECK,
          detail="PerimeterX"),
    _site("Akamai 'Access Denied' bot-manager page", "/ar/2019", page(body=AKAMAI),
          BARRIER_HUMAN_CHECK, detail="Akamai"),
    _site("challenge page served under a PDF content type", "/ar/2018.pdf",
          page(body=CLOUDFLARE_INTERSTITIAL, content_type="application/pdf"), BARRIER_HUMAN_CHECK),
    _site("redirect into Cloudflare's challenge", "/ar/2017.pdf",
          page(302, location="/cdn-cgi/challenge-platform/h/g/orchestrate/chl_page/v1"),
          BARRIER_HUMAN_CHECK, untouched=[SITE + "/cdn-cgi/challenge-platform/h/g/orchestrate/chl_page/v1"]),
    _site("redirect to DataDome's captcha", "/ar/2016.pdf",
          page(302, location="https://geo.captcha-delivery.com/captcha/?initialCid=AHrlq"),
          BARRIER_HUMAN_CHECK, untouched=["https://geo.captcha-delivery.com/captcha/"]),
    _site("cookie check that redirects back to itself", "/ir/documents",
          page(302, location=SITE + "/ir/documents"), BARRIER_HUMAN_CHECK, detail="cookie"),
]


@pytest.mark.parametrize("site", BARRIER_SITES, ids=[s.name for s in BARRIER_SITES])
def test_every_barrier_is_an_immediate_stop_with_no_second_attempt(site):
    web = Web(dict(site.routes))
    fetcher = make_fetcher(web)

    with pytest.raises(Barrier) as caught:
        fetcher.get(site.url)
    barrier = caught.value
    assert barrier.kind == site.kind, str(barrier)
    assert barrier.reason_code == f"barrier_{site.kind}"
    if site.detail:
        assert site.detail in str(barrier)
    assert web.count(site.url) == 1

    # Asked again, by a caller that ignored the first answer: nothing is sent.
    with pytest.raises(Barrier) as again:
        fetcher.get(site.url)
    assert again.value.kind == site.kind
    assert again.value.status is None
    assert web.count(site.url) == 1

    for url in site.untouched:
        assert web.count(url) == 0, f"the barrier at {url} was requested"
    assert_nothing_but_plain_gets(web)
    assert [method for method, _ in fetcher.requests] == ["GET"] * len(web.sent)


def test_a_barrier_bars_the_whole_host_for_the_rest_of_the_lookup():
    web = Web({SITE + "/investors": page(403, "Forbidden", "text/plain"),
               SITE + "/investors/ar-2025.pdf": page(body=b"%PDF-1.7", content_type="application/pdf"),
               "https://cdn.halvorsen-marine.com/ar-2025.pdf": page(body=b"%PDF-1.7",
                                                                    content_type="application/pdf")})
    fetcher = make_fetcher(web)
    with pytest.raises(Barrier):
        fetcher.get(SITE + "/investors")

    with pytest.raises(Barrier) as caught:
        fetcher.get(SITE + "/investors/ar-2025.pdf")
    assert caught.value.kind == BARRIER_BLOCKED
    assert "does not ask again" in caught.value.detail
    assert web.count(SITE + "/investors/ar-2025.pdf") == 0
    assert "www.halvorsen-marine.com" in fetcher.barred_hosts
    # another host is another site's decision
    assert fetcher.get("https://cdn.halvorsen-marine.com/ar-2025.pdf").status == 200


def test_a_redirect_to_a_barred_host_is_not_followed():
    web = Web({"https://ir.halvorsen-marine.com/": page(403, "no", "text/plain"),
               SITE + "/ir": page(302, location="https://ir.halvorsen-marine.com/")})
    fetcher = make_fetcher(web)
    with pytest.raises(Barrier):
        fetcher.get("https://ir.halvorsen-marine.com/")
    with pytest.raises(Barrier) as caught:
        fetcher.get(SITE + "/ir")
    assert caught.value.kind == BARRIER_BLOCKED
    assert web.count("https://ir.halvorsen-marine.com/") == 1


def test_a_sign_in_url_is_never_requested_at_all():
    web = Web({SITE + "/account/login": page(body=LOGIN_PAGE)})
    fetcher = make_fetcher(web)
    with pytest.raises(Barrier) as caught:
        fetcher.get(SITE + "/account/login?ReturnUrl=%2Finvestors")
    assert caught.value.kind == BARRIER_LOGIN
    assert web.sent == [] and fetcher.requests == []


def test_a_cookie_check_via_an_intermediate_page_is_a_human_check():
    web = Web({SITE + "/ir": page(302, location="/cookie-test"),
               SITE + "/cookie-test": page(302, location="/ir")})
    fetcher = make_fetcher(web)
    with pytest.raises(Barrier) as caught:
        fetcher.get(SITE + "/ir")
    assert caught.value.kind == BARRIER_HUMAN_CHECK
    assert web.count(SITE + "/ir") == 1 and web.count(SITE + "/cookie-test") == 1
    assert_nothing_but_plain_gets(web)


ORDINARY_PAGES = {
    "Cloudflare's sensor script on a normal page": """<html><head><title>Investors</title></head>
        <body><a href="/ar-2025.pdf">Annual report 2025</a>
        <script>(function(){var a=document.createElement('script');
        a.src='/cdn-cgi/challenge-platform/scripts/jsd/main.js';})();</script></body></html>""",
    "invisible reCAPTCHA v3 scoring": """<html><head>
        <script src="https://www.google.com/recaptcha/api.js?render=6LcABC"></script></head>
        <body><a href="/ar.pdf">Annual report</a>
        <script>grecaptcha.ready(function(){grecaptcha.execute('6LcABC')});</script></body></html>""",
    "'access denied' in running text": """<html><head><title>Risk factors</title></head><body>
        <p>Where access denied to a counterparty is restored, the Group...</p></body></html>""",
    "a search form and a link to sign in": """<html><body><form action="/search"><input name="q">
        </form><a href="/login">Shareholder login</a><a href="/ar.pdf">Annual report</a></body></html>""",
    "a rejected request and a blocked account in running text": """<html><body><p>The
        shareholder's requested resolution was rejected. Please consult with your adviser before
        voting.</p><p>Members who have been blocked from the portal may call the registrar.</p>
        </body></html>""",
}


@pytest.mark.parametrize("html", ORDINARY_PAGES.values(), ids=ORDINARY_PAGES.keys())
def test_an_ordinary_page_is_returned(html):
    web = Web({SITE + "/investors": page(body=html)})
    got = make_fetcher(web).get(SITE + "/investors")
    assert got.status == 200 and got.content_type == "text/html"


def test_a_pdf_is_never_inspected_as_a_page():
    # A report is free to discuss passwords and captchas; only an HTML page can ask for one.
    pdf = b"%PDF-1.7\n... <input type=\"password\"> g-recaptcha Checking your browser ..."
    web = Web({SITE + "/ar.pdf": page(body=pdf, content_type="application/pdf")})
    got = make_fetcher(web).get(SITE + "/ar.pdf")
    assert got.content == pdf and got.text == ""


@pytest.mark.parametrize("url, expected", [
    ("https://x.com/account/login", True),
    ("https://x.com/Account/Login.aspx?ReturnUrl=/ir", True),
    ("https://x.com/users/sign_in", True),
    ("https://x.com/wp-login.php", True),
    ("https://x.com/oauth2/authorize", True),
    ("https://x.com/signin-oidc", True),
    ("https://sso.x.com/", True),
    ("https://acme.okta.com/app/x", True),
    ("https://x.com/authors/", False),
    ("https://x.com/investors/sso-annual-report-2025.pdf", False),
    ("https://x.com/catalogue/authorship.html", False),
    ("https://x.com/investors/annual-reports", False),
])
def test_what_counts_as_a_sign_in_url(url, expected):
    assert looks_like_login(url) is expected


@pytest.mark.parametrize("status, kind", [
    (404, "not_found"), (410, "not_found"), (500, "server_error"), (502, "server_error"),
    (503, "server_error"), (400, "server_error"), (300, "server_error"),
])
def test_statuses_that_are_not_barriers(status, kind):
    url = SITE + f"/status-{status}"
    web = Web({url: page(status, "plain", "text/plain")})
    fetcher = make_fetcher(web)
    with pytest.raises(FetchError) as caught:
        fetcher.get(url)
    assert caught.value.kind == kind and caught.value.status == status
    assert fetcher.barred_hosts == {}


@pytest.mark.parametrize("exc", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")])
def test_network_failures(exc):
    def fail(request):
        raise exc
    fetcher = make_fetcher(Web({SITE + "/ar.pdf": fail}))
    with pytest.raises(FetchError) as caught:
        fetcher.get(SITE + "/ar.pdf")
    assert caught.value.kind == "network"


def test_more_than_five_redirects_is_an_error_after_six_requests():
    routes = {SITE + f"/hop{i}": page(302, location=f"/hop{i + 1}") for i in range(10)}
    web = Web(routes)
    with pytest.raises(FetchError) as caught:
        make_fetcher(web).get(SITE + "/hop0")
    assert caught.value.kind == "server_error" and "redirects" in caught.value.detail
    assert len(web.sent) == 6


def test_a_redirect_loop_without_a_cookie_is_a_server_fault():
    def no_cookie(request):
        return httpx.Response(302, headers={"location": "/b" if request.url.path == "/a" else "/a"})
    web = Web({SITE + "/a": no_cookie, SITE + "/b": no_cookie})
    with pytest.raises(FetchError) as caught:
        make_fetcher(web).get(SITE + "/a")
    assert caught.value.kind == "server_error" and "loop" in caught.value.detail


def test_no_cookie_is_ever_kept_or_sent():
    web = Web({SITE + "/": page(body="<html>home</html>"),
               SITE + "/investors": page(302, location="/investors/"),
               SITE + "/investors/": page(body="<html>reports</html>")})
    fetcher = make_fetcher(web)
    fetcher.get(SITE + "/")
    got = fetcher.get(SITE + "/investors")
    assert len(web.sent) == 3
    assert_nothing_but_plain_gets(web)
    assert len(fetcher._client.cookies.jar) == 0
    # nor handed back to the caller to send for itself
    assert "set-cookie" not in got.headers


@pytest.mark.parametrize("user_agent", [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64; rv:121.0) Gecko/20100101 Firefox/121.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_2) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/17.2 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edg/120.0.0.0",
    "CAM-Retrieval/1.0 Chrome/120.0",
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Googlebot/2.1",
    "bingbot/2.0",
    "",
    "   ",
    "CAM-Retrieval/1.0\r\nX-Injected: 1",
])
def test_a_user_agent_that_is_not_honestly_ours_is_refused_at_construction(user_agent):
    with pytest.raises(ValueError):
        PoliteFetcher(user_agent=user_agent, transport=httpx.MockTransport(Web({})))


@pytest.mark.parametrize("user_agent", [
    UA,
    "CAM-Retrieval/1.0 (+risk-operations@halvorsen-bank.example)",   # "opera" inside a word
    "CAM-Retrieval/1.0 (+https://halvorsen-bank.example/knowledge/retrieval)",  # "edge/"
])
def test_an_honest_user_agent_is_accepted_and_sent_verbatim(user_agent):
    web = Web({SITE + "/": page(body="<html>ok</html>")})
    make_fetcher(web, user_agent=user_agent).get(SITE + "/")
    assert web.sent[0].headers["user-agent"] == user_agent


def test_product_token():
    assert product_token(UA) == "CAM-Retrieval"
    assert PoliteFetcher(user_agent=UA, transport=httpx.MockTransport(Web({}))).product_token \
        == "CAM-Retrieval"


@pytest.mark.parametrize("name", ["Cookie", "Referer", "User-Agent", "X-Forwarded-For",
                                  "Origin", "Content-Type"])
def test_only_accept_and_authorization_may_be_added(name):
    web = Web({SITE + "/": page(body="<html>ok</html>")})
    with pytest.raises(ValueError):
        make_fetcher(web).get(SITE + "/", headers={name: "x"})
    assert web.sent == []


def test_accept_and_authorization_are_sent():
    web = Web({SITE + "/api": page(body="{}", content_type="application/json")})
    make_fetcher(web).get(SITE + "/api", headers={"accept": "application/json",
                                                  "Authorization": "Basic a2V5Og=="})
    assert web.sent[0].headers["accept"] == "application/json"
    assert web.sent[0].headers["authorization"] == "Basic a2V5Og=="


def test_authorization_is_dropped_on_a_cross_host_redirect_and_stays_dropped():
    api = "https://api.halvorsen-registry.example"
    web = Web({api + "/filing/1": page(302, location="https://docs.halvorsen-cdn.example/f/1"),
               "https://docs.halvorsen-cdn.example/f/1": page(302, location=api + "/filing/1/doc"),
               api + "/filing/1/doc": page(body=b"%PDF-1.7", content_type="application/pdf")})
    make_fetcher(web).get(api + "/filing/1", headers={"Authorization": "Basic c2VjcmV0Og=="})
    assert [("authorization" in r.headers) for r in web.sent] == [True, False, False]


def test_authorization_follows_a_same_host_redirect_but_not_a_downgrade_to_http():
    api = "https://api.halvorsen-registry.example"
    web = Web({api + "/a": page(302, location="/b"),
               api + "/b": page(302, location="http://api.halvorsen-registry.example/c"),
               "http://api.halvorsen-registry.example/c": page(body="{}", content_type="application/json")})
    make_fetcher(web).get(api + "/a", headers={"Authorization": "Basic c2VjcmV0Og=="})
    assert [("authorization" in r.headers) for r in web.sent] == [True, True, False]


@pytest.mark.parametrize("url", [
    "http://localhost/", "http://LOCALHOST./admin", "http://ir.localhost/", "http://127.0.0.1/",
    "http://127.1/", "http://2130706433/", "http://0x7f000001/", "http://10.0.0.5/ar.pdf",
    "http://172.16.4.2/", "http://192.168.1.1/", "http://100.64.0.1/", "http://0.0.0.0/",
    "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "http://[::ffff:127.0.0.1]/",
    "http://[fe80::1]/", "http://239.1.1.1/", "file:///etc/passwd", "ftp://halvorsen-marine.com/ar.pdf",
    "gopher://halvorsen-marine.com/", "javascript:alert(1)", "data:text/html,<b>x</b>",
    "http://gateway:8080/api/cases", "http://metadata.google.internal/computeMetadata/v1/",
    "http://document.cam.svc.cluster.local/", "https://user:pass@halvorsen-marine.com/ir",
    # Kubernetes short names, which the search domain completes (fix list F5)
    "http://retrieval.cam.svc/", "http://gateway.default:8080/api/cases",
    "http://10.0.0.7.nip.io:8000/api/cases/",
    "/investors/ar.pdf", "not a url at all",
])
def test_internal_and_non_web_targets_are_refused_before_anything_is_sent(url):
    web = Web({})
    fetcher = make_fetcher(web)
    with pytest.raises(FetchError) as caught:
        fetcher.get(url)
    assert caught.value.kind == "refused_url"
    assert web.sent == [] and fetcher.requests == []
    assert "user:pass" not in str(caught.value)    # credentials are never echoed


@pytest.mark.parametrize("target", ["http://169.254.169.254/latest/meta-data/iam/",
                                    "http://10.1.2.3/", "file:///etc/shadow",
                                    "http://gateway:8080/api/documents"])
def test_a_redirect_to_an_internal_target_is_refused_without_following_it(target):
    web = Web({SITE + "/ar.pdf": page(302, location=target)})
    with pytest.raises(FetchError) as caught:
        make_fetcher(web).get(SITE + "/ar.pdf")
    assert caught.value.kind == "refused_url"
    assert [str(r.url) for r in web.sent] == [SITE + "/ar.pdf"]


def test_a_public_ip_literal_is_allowed():
    web = Web({"https://93.184.216.34/ar.pdf": page(body=b"%PDF", content_type="application/pdf")})
    assert make_fetcher(web).get("https://93.184.216.34/ar.pdf").status == 200


def _pdf_site(*paths: str, host: str = SITE) -> dict:
    return {host + p: page(body=b"%PDF-1.7", content_type="application/pdf") for p in paths}


def test_two_requests_to_one_host_are_spaced_by_the_interval_before_the_second_is_sent():
    timeline: list = []
    clock = Clock(timeline)
    web = Web(_pdf_site("/a.pdf", "/b.pdf"), timeline)
    fetcher = make_fetcher(web, clock, min_interval=1.0)
    fetcher.get(SITE + "/a.pdf")
    fetcher.get(SITE + "/b.pdf")
    assert timeline == [("send", SITE + "/a.pdf"), ("sleep", 1.0), ("send", SITE + "/b.pdf")]


def test_only_the_remainder_of_the_interval_is_waited():
    clock = Clock()
    fetcher = make_fetcher(Web(_pdf_site("/a.pdf", "/b.pdf")), clock, min_interval=2.0)
    fetcher.get(SITE + "/a.pdf")
    clock.now += 0.5
    fetcher.get(SITE + "/b.pdf")
    assert clock.slept == [pytest.approx(1.5)]
    clock.now += 5.0
    fetcher.get(SITE + "/a.pdf")
    assert len(clock.slept) == 1


def test_different_hosts_do_not_wait_for_each_other():
    clock = Clock()
    routes = {**_pdf_site("/a.pdf"), **_pdf_site("/a.pdf", host="https://www.ostrander-steel.com")}
    fetcher = make_fetcher(Web(routes), clock)
    fetcher.get(SITE + "/a.pdf")
    fetcher.get("https://www.ostrander-steel.com/a.pdf")
    assert clock.slept == []


def test_each_redirect_hop_on_the_same_host_is_paced():
    clock = Clock()
    web = Web({SITE + "/ar": page(301, location="/ar/"), **_pdf_site("/ar/")})
    make_fetcher(web, clock, min_interval=1.0).get(SITE + "/ar")
    assert clock.slept == [1.0]


def test_the_interval_runs_from_the_end_of_a_failed_request_too():
    clock = Clock()
    web = Web({SITE + "/gone": page(404, "", "text/plain"), **_pdf_site("/ar.pdf")})
    fetcher = make_fetcher(web, clock)
    with pytest.raises(FetchError):
        fetcher.get(SITE + "/gone")
    fetcher.get(SITE + "/ar.pdf")
    assert clock.slept == [1.0]


def test_no_interval_means_no_waiting():
    clock = Clock()
    fetcher = make_fetcher(Web(_pdf_site("/a.pdf", "/b.pdf")), clock, min_interval=0)
    fetcher.get(SITE + "/a.pdf")
    fetcher.get(SITE + "/b.pdf")
    assert clock.slept == []


@pytest.mark.parametrize("kwargs", [{"timeout": 0}, {"max_bytes": 0}, {"min_interval": -1}])
def test_nonsense_limits_are_refused(kwargs):
    with pytest.raises(ValueError):
        PoliteFetcher(user_agent=UA, transport=httpx.MockTransport(Web({})), **kwargs)


class Endless:
    """A body that would never end, counting how much of it was asked for."""

    def __init__(self, chunk: int = 4096, limit: int = 100_000):
        self.chunk, self.limit, self.served = chunk, limit, 0

    def __iter__(self):
        while self.served < self.limit:
            self.served += 1
            yield b"\0" * self.chunk


def test_the_size_limit_stops_a_download_while_it_streams():
    body = Endless()
    web = Web({SITE + "/huge.pdf": lambda r: httpx.Response(
        200, headers={"content-type": "application/pdf"}, content=body)})
    with pytest.raises(FetchError) as caught:
        make_fetcher(web, max_bytes=10_000).get(SITE + "/huge.pdf")
    assert caught.value.kind == "too_large"
    # 10 000 bytes is three 4 KiB chunks; the fourth crosses the line and the
    # rest of the 400 MB is never asked for.
    assert body.served == 3


def test_a_declared_length_over_the_limit_is_refused_before_reading_any_of_it():
    body = Endless(limit=10)
    web = Web({SITE + "/huge.pdf": lambda r: httpx.Response(
        200, headers={"content-type": "application/pdf", "content-length": "40960"}, content=body)})
    with pytest.raises(FetchError) as caught:
        make_fetcher(web, max_bytes=10_000).get(SITE + "/huge.pdf")
    assert caught.value.kind == "too_large" and "declares" in caught.value.detail
    assert body.served == 0


def test_a_body_exactly_at_the_limit_is_accepted():
    web = Web({SITE + "/ar.pdf": page(body=b"%" * 10_000, content_type="application/pdf")})
    assert len(make_fetcher(web, max_bytes=10_000).get(SITE + "/ar.pdf").content) == 10_000


def test_a_fetched_document_records_where_it_came_from():
    web = Web({SITE + "/ar": page(301, location="/files/ar-2025.html"),
               SITE + "/files/ar-2025.html": page(body="<html>Annual report — 2025</html>")})
    got = make_fetcher(web).get(SITE + "/ar")
    assert isinstance(got, Fetched)
    assert (got.url, got.final_url, got.redirects) == (SITE + "/ar", SITE + "/files/ar-2025.html",
                                                       [SITE + "/ar"])
    assert got.status == 200 and got.content_type == "text/html"
    assert got.text == "<html>Annual report — 2025</html>"
    assert len(got.sha256) == 64


def test_text_is_decoded_by_the_declared_charset_and_empty_for_binary():
    sjis = "有価証券報告書".encode("shift_jis")
    web = Web({SITE + "/jp": page(body=b"<html>" + sjis + b"</html>", content_type="text/html; charset=shift_jis"),
               SITE + "/meta": page(body=b'<html><meta charset="euc-kr">' + "사업보고서".encode("euc-kr"),
                                    content_type="text/html"),
               SITE + "/api": page(body='{"name": "Halvorsen"}', content_type="application/json"),
               SITE + "/ar.pdf": page(body=b"%PDF-1.7", content_type="application/pdf")})
    fetcher = make_fetcher(web, min_interval=0)
    assert "有価証券報告書" in fetcher.get(SITE + "/jp").text
    assert "사업보고서" in fetcher.get(SITE + "/meta").text
    assert fetcher.get(SITE + "/api").text == '{"name": "Halvorsen"}'
    assert fetcher.get(SITE + "/ar.pdf").text == ""


def test_an_api_key_reaches_the_service_but_never_the_record():
    web = Web({"https://serpapi.com/search.json": page(body="{}", content_type="application/json"),
               "https://opendart.fss.or.kr/api/list.json": page(429, "slow down", "text/plain")})
    fetcher = make_fetcher(web)
    got = fetcher.get("https://serpapi.com/search.json", params={"q": "Halvorsen annual report",
                                                                 "api_key": "sk-serp-9931"})
    assert web.sent[0].url.params["api_key"] == "sk-serp-9931"
    assert "sk-serp-9931" not in got.url and "api_key=***" in got.url
    with pytest.raises(Barrier) as caught:
        fetcher.get("https://opendart.fss.or.kr/api/list.json", params={"crtfc_key": "dart-55aa"})
    assert "dart-55aa" not in str(caught.value) and "dart-55aa" not in caught.value.url
    assert not any("sk-serp-9931" in url or "dart-55aa" in url for _, url in fetcher.requests)
    assert mask_secrets("https://x.example/a?Subscription-Key=e1&type=2") \
        == "https://x.example/a?Subscription-Key=***&type=2"


def test_httpx_own_request_log_line_is_masked(caplog):
    web = Web({"https://serpapi.com/search.json": page(body="{}", content_type="application/json")})
    with caplog.at_level("INFO", logger="httpx"):
        make_fetcher(web).get("https://serpapi.com/search.json", params={"api_key": "sk-serp-4410"})
    assert "HTTP Request" in caplog.text
    assert "sk-serp-4410" not in caplog.text


def test_the_wire_hook_refuses_anything_but_a_bodiless_get_even_from_inside():
    # Belt to the braces of `get` having no method parameter: code that reached
    # past it to the underlying client still cannot submit anything.
    web = Web({SITE + "/session": page(body="ok")})
    fetcher = make_fetcher(web)
    with pytest.raises(RuntimeError, match="GET only"):
        fetcher._client.post(SITE + "/session", data={"user": "a", "pass": "b"})
    with pytest.raises(RuntimeError, match="Cookie"):
        fetcher._client.get(SITE + "/session", headers={"Cookie": "visitor=7f3a9c"})
    with pytest.raises(RuntimeError, match="User-Agent"):
        fetcher._client.get(SITE + "/session", headers={"User-Agent": "Mozilla/5.0"})
    assert web.sent == []


def test_barriers_and_errors_survive_a_process_boundary():
    barrier = pickle.loads(pickle.dumps(Barrier(BARRIER_LOGIN, SITE + "/x", 401, "creds")))
    assert (barrier.kind, barrier.url, barrier.status, barrier.detail) == (
        BARRIER_LOGIN, SITE + "/x", 401, "creds")
    error = pickle.loads(pickle.dumps(FetchError("not_found", SITE + "/y", 404)))
    assert (error.kind, error.status) == ("not_found", 404)
    with pytest.raises(ValueError):
        Barrier("paywall")
    with pytest.raises(ValueError):
        FetchError("teapot")


# ------------------------------------------------- what the boundary review found
# Each test below pins one way past the boundary the adversarial review
# reproduced (fix list F1-F6), and was seen failing before its fix.

AWS_WAF_CAPTCHA = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Human Verification</title>
<script type="text/javascript" src="https://0a1b2c3d4e5f.edge.sdk.awswaf.com/0a1b2c3d4e5f/9f8e7d6c5b4a/challenge.compact.js" defer></script>
<script type="text/javascript" src="https://0a1b2c3d4e5f.edge.sdk.awswaf.com/0a1b2c3d4e5f/9f8e7d6c5b4a/captcha.js" defer></script>
</head><body><div id="captcha-container"></div><script>window.addEventListener("load", function(){
AwsWafCaptcha.renderCaptcha(document.getElementById("captcha-container"), {apiKey: "x"});});
</script></body></html>"""

F5_ASM_BLOCK = """<html><head><title>Request Rejected</title></head><body>The requested URL was
rejected. Please consult with your administrator.<br><br>Your support ID is:
4183621470988837129<br><br><a href='javascript:history.back();'>[Go Back]</a></body></html>"""

SUCURI_BLOCK = """<!DOCTYPE html><html><head><title>Sucuri WebSite Firewall - Access Denied</title>
</head><body><div id="main-container"><h1>Access Denied - Sucuri Website Firewall</h1>
<p>If you are the site owner (or you manage this site), please whitelist your IP or if you think
this block is an error please open a support ticket.</p><table><tr><td>Block reason:</td>
<td>Access from your Country was disabled by the administrator.</td></tr></table></div>
</body></html>"""

INCAPSULA_BLOCK = """<html style="height:100%"><head><META NAME="ROBOTS" CONTENT="NOINDEX, NOFOLLOW">
<meta name="format-detection" content="telephone=no"></head><body style="margin:0px;height:100%">
<iframe id="main-iframe" src="/_Incapsula_Resource?CWUDNSAI=24&incident_id=1230004500-12345&edet=15"
frameborder=0 width="100%" height="100%">Request unsuccessful. Incapsula incident ID:
1230004500-12345</iframe></body></html>"""

PDF = page(body=b"%PDF-1.7", content_type="application/pdf")
NEXT_REPORT = SITE + "/investors/annual-report-2025.pdf"


CHALLENGES_UNDER_ERROR_STATUSES = [
    (405, AWS_WAF_CAPTCHA, "AWS WAF"), (400, RECAPTCHA, "reCAPTCHA"),
    (404, CLOUDFLARE_INTERSTITIAL, "Cloudflare"), (409, PERIMETERX, "PerimeterX"),
    (500, DATADOME, "DataDome"), (502, HCAPTCHA, "hCaptcha"), (406, AKAMAI, "Akamai"),
]


@pytest.mark.parametrize("status, body, vendor", CHALLENGES_UNDER_ERROR_STATUSES,
                         ids=[f"{s} {v}" for s, _, v in CHALLENGES_UNDER_ERROR_STATUSES])
def test_a_challenge_page_under_any_error_status_is_a_human_check(status, body, vendor):
    """F1. AWS WAF answers its CAPTCHA with 405, and a bot manager may put its
    challenge under any 4xx or 5xx. Read as a plain error, the engine went on to
    ask the same site for its next URL, and filed what came back."""
    url = SITE + "/investors/annual-report-2025-print.pdf"
    web = Web({url: page(status, body), NEXT_REPORT: PDF})
    fetcher = make_fetcher(web)
    with pytest.raises(Barrier) as caught:
        fetcher.get(url)
    assert caught.value.kind == BARRIER_HUMAN_CHECK, str(caught.value)
    assert caught.value.status == status and vendor in caught.value.detail
    with pytest.raises(Barrier):
        fetcher.get(NEXT_REPORT)
    assert web.count(NEXT_REPORT) == 0
    assert_nothing_but_plain_gets(web)


BLOCK_PAGES = [("F5 BIG-IP ASM", F5_ASM_BLOCK), ("Cloudflare", CLOUDFLARE_BLOCK),
               ("Sucuri", SUCURI_BLOCK), ("Incapsula", INCAPSULA_BLOCK)]


@pytest.mark.parametrize("status", [200, 406, 503])
@pytest.mark.parametrize("vendor, body", BLOCK_PAGES, ids=[v for v, _ in BLOCK_PAGES])
def test_a_firewall_block_page_is_blocked_whatever_status_it_comes_under(vendor, body, status):
    """F2. F5's ASM serves its block page with 200. Read as a document, the
    engine asked the same site for four more URLs across two kinds. Under an
    error status the table does not map (406, a 503 with no Retry-After) the
    page decides too, so no status hides it."""
    url = SITE + "/investors/files/report-0.pdf"
    web = Web({url: page(status, body), NEXT_REPORT: PDF})
    fetcher = make_fetcher(web)
    with pytest.raises(Barrier) as caught:
        fetcher.get(url)
    assert caught.value.kind == BARRIER_BLOCKED, str(caught.value)
    assert caught.value.status == status and vendor in caught.value.detail
    with pytest.raises(Barrier):
        fetcher.get(NEXT_REPORT)
    assert web.count(NEXT_REPORT) == 0


def test_a_block_page_under_a_status_the_table_maps_keeps_that_status_kind():
    # The status still decides where it can: a 429 is rate limiting whatever
    # its page says, and the page only names who is doing it.
    web = Web({SITE + "/ar.pdf": page(429, CLOUDFLARE_BLOCK)})
    with pytest.raises(Barrier) as caught:
        make_fetcher(web).get(SITE + "/ar.pdf")
    assert caught.value.kind == BARRIER_RATE_LIMITED and "Cloudflare" in caught.value.detail


def test_a_caller_screen_is_asked_about_every_hop_before_it_is_sent():
    """F3. The engine checked the own-site rule and robots on the URL it asked
    for, never on where a redirect took it: a company link answering 302 into
    HKEXnews was fetched and filed as the company's own copy."""
    timeline: list = []
    first, second = SITE + "/investors/ar.pdf", "https://cdn.halvorsen-files.example/ar.pdf"
    third = "https://cdn.halvorsen-files.example/2025/ar.pdf"
    web = Web({first: page(302, location=second), second: page(301, location="/2025/ar.pdf"),
               third: PDF}, timeline)

    def screen(url: str) -> None:
        timeline.append(("screen", url))

    got = make_fetcher(web, min_interval=0).get(first, screen=screen)
    assert got.final_url == third
    assert timeline == [("screen", first), ("send", first), ("screen", second), ("send", second),
                        ("screen", third), ("send", third)]


def test_a_hop_the_screen_refuses_is_never_sent():
    exchange = "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0425/2026042500123.pdf"
    web = Web({SITE + "/ir/ar.pdf": page(302, location=exchange), exchange: PDF})
    fetcher = make_fetcher(web)
    with pytest.raises(FetchError) as caught:
        fetcher.get(SITE + "/ir/ar.pdf",
                    screen=lambda url: "it is the exchange's copy" if "hkexnews" in url else None)
    assert (caught.value.kind, caught.value.url, caught.value.status) == ("refused_url", exchange, None)
    assert caught.value.detail == "refused before sending: it is the exchange's copy"
    assert [str(r.url) for r in web.sent] == [SITE + "/ir/ar.pdf"]
    assert fetcher.barred_hosts == {}       # a refusal is ours, not the site's barrier


def test_a_screen_that_refuses_the_first_url_sends_nothing():
    web = Web({SITE + "/ar.pdf": PDF})
    fetcher = make_fetcher(web)
    with pytest.raises(FetchError) as caught:
        fetcher.get(SITE + "/ar.pdf", screen=lambda url: "robots.txt does not allow it")
    assert caught.value.kind == "refused_url" and "robots.txt" in caught.value.detail
    assert web.sent == [] and fetcher.requests == []


def test_the_screen_sees_the_host_httpx_will_contact():
    # www1.hkexnews<U+3002>hk is HKEXnews on the wire: httpx folds the ideographic
    # full stop when it encodes the host. A screen shown the spelling the page
    # used would judge a host nobody contacts.
    seen: list[str] = []
    web = Web({"https://www1.hkexnews.hk/x.pdf": PDF,
               "https://xn--mnchener-rck-dlbj.example/ir": page(body="<html>ir</html>")})
    fetcher = make_fetcher(web, min_interval=0)
    fetcher.get("https://www1.hkexnews\u3002hk/x.pdf", screen=seen.append)
    fetcher.get("https://M\u00fcnchener-R\u00fcck.example/ir", screen=seen.append)
    assert seen == ["https://www1.hkexnews.hk/x.pdf", "https://xn--mnchener-rck-dlbj.example/ir"]


def test_a_screen_that_fails_is_a_refusal_not_a_crash():
    def broken(url: str) -> str | None:
        raise KeyError("site")
    web = Web({SITE + "/ar.pdf": PDF})
    with pytest.raises(FetchError) as caught:
        make_fetcher(web).get(SITE + "/ar.pdf", screen=broken)
    assert caught.value.kind == "refused_url" and "KeyError" in caught.value.detail
    assert web.sent == []


def test_a_barrier_the_screen_meets_is_passed_on_as_the_barrier_it_is():
    # The engine's screen reads the target's robots.txt through this fetcher;
    # a barrier met there is the site declining us, not a refusal of ours.
    def screen(url: str) -> str | None:
        raise Barrier(BARRIER_BLOCKED, "https://cdn.halvorsen-files.example/robots.txt", 403)
    with pytest.raises(Barrier) as caught:
        make_fetcher(Web({SITE + "/ar.pdf": PDF})).get(SITE + "/ar.pdf", screen=screen)
    assert caught.value.kind == BARRIER_BLOCKED


def test_a_redirect_into_a_sign_in_page_is_a_barrier_whatever_the_screen_says():
    # The fetcher's own reading comes first: a hop into a sign-in page is the
    # referring site declining us (contract §3), and stops the entity, where a
    # screen's refusal would only cost this URL.
    web = Web({SITE + "/members/ar.pdf": page(
        302, location="https://login.microsoftonline.com/common/oauth2/v2.0/authorize")})
    with pytest.raises(Barrier) as caught:
        make_fetcher(web).get(SITE + "/members/ar.pdf", screen=lambda url: (
            "not the own site" if "microsoftonline" in url else None))
    assert caught.value.kind == BARRIER_LOGIN


@pytest.mark.parametrize("url", [
    "http://10.0.0.7.nip.io:8000/api/cases/", "https://www.halvorsen-marine.com:8443/ar.pdf",
    "http://www.halvorsen-marine.com:443/", "https://www.halvorsen-marine.com:80/ar.pdf",
    "https://93.184.216.34:8080/ar.pdf",
])
def test_a_url_naming_a_port_other_than_the_schemes_own_is_refused(url):
    """F5. A public name for a private address, on the port a platform service
    listens on (10.0.0.7.nip.io:8000), got a robots.txt request and a page
    request. No company publishes its annual report on port 8000."""
    web = Web({})
    fetcher = make_fetcher(web)
    with pytest.raises(FetchError) as caught:
        fetcher.get(url)
    assert caught.value.kind == "refused_url" and "port" in caught.value.detail
    assert web.sent == []


def test_a_scheme_default_port_written_out_is_still_the_default_port():
    web = Web({SITE + "/ar.pdf": PDF, "http://www.halvorsen-marine.com/ar.pdf": PDF})
    fetcher = make_fetcher(web, min_interval=0)
    assert fetcher.get("https://www.halvorsen-marine.com:443/ar.pdf").status == 200
    assert fetcher.get("http://www.halvorsen-marine.com:80/ar.pdf").status == 200


def test_a_redirect_to_another_port_is_refused_without_following_it():
    web = Web({SITE + "/ar.pdf": page(302, location="https://www.halvorsen-marine.com:8110/x")})
    with pytest.raises(FetchError) as caught:
        make_fetcher(web).get(SITE + "/ar.pdf")
    assert caught.value.kind == "refused_url"
    assert [str(r.url) for r in web.sent] == [SITE + "/ar.pdf"]


NON_PUBLIC_ANSWERS = ["10.0.0.7", "127.0.0.1", "169.254.169.254", "100.64.0.1", "172.16.0.3",
                      "192.168.1.20", "224.0.0.251", "240.0.0.1", "0.0.0.0", "::1", "fe80::1",
                      "fc00::7", "ff02::1", "::ffff:10.0.0.7"]


@pytest.mark.parametrize("answer", NON_PUBLIC_ANSWERS)
def test_a_name_that_resolves_to_any_non_public_address_is_refused_before_sending(answer):
    """F5. The address screen read only IP literals, so a public NAME for an
    internal address went straight through. One non-public answer among public
    ones is enough: the connection may use any of them."""
    asked: list[str] = []

    def resolve(host: str) -> list[str]:
        asked.append(host)
        return ["93.184.216.34", answer]

    web = Web({SITE + "/ar.pdf": PDF})
    fetcher = make_fetcher(web, dns_resolver=resolve)
    with pytest.raises(FetchError) as caught:
        fetcher.get(SITE + "/ar.pdf")
    assert caught.value.kind == "refused_url" and answer in caught.value.detail
    assert web.sent == [] and fetcher.requests == []
    assert asked == ["www.halvorsen-marine.com"]


def test_a_redirect_to_a_name_for_a_private_address_is_not_followed():
    answers = {"www.halvorsen-marine.com": ["93.184.216.34"], "10.0.0.7.nip.io": ["10.0.0.7"]}
    web = Web({SITE + "/ar.pdf": page(302, location="http://10.0.0.7.nip.io/api/cases/")})
    with pytest.raises(FetchError) as caught:
        make_fetcher(web, dns_resolver=answers.__getitem__).get(SITE + "/ar.pdf")
    assert caught.value.kind == "refused_url" and "10.0.0.7" in caught.value.detail
    assert [str(r.url) for r in web.sent] == [SITE + "/ar.pdf"]


def test_a_name_that_resolves_only_to_public_addresses_is_fetched():
    web = Web({SITE + "/ar.pdf": PDF})
    fetcher = make_fetcher(web, dns_resolver=lambda host: ["93.184.216.34", "2606:2800:220:1::"])
    assert fetcher.get(SITE + "/ar.pdf").status == 200


def test_a_name_that_does_not_resolve_is_not_a_refusal():
    # The request would fail on its own; refusing it here would only change
    # which error the caller is told about.
    def resolve(host: str) -> list[str]:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    web = Web({SITE + "/ar.pdf": PDF})
    assert make_fetcher(web, dns_resolver=resolve).get(SITE + "/ar.pdf").status == 200


def test_a_resolver_that_fails_in_a_way_nobody_expected_is_a_refusal():
    def resolve(host: str) -> list[str]:
        raise TypeError("resolver bug")
    web = Web({SITE + "/ar.pdf": PDF})
    with pytest.raises(FetchError) as caught:
        make_fetcher(web, dns_resolver=resolve).get(SITE + "/ar.pdf")
    assert caught.value.kind == "refused_url" and web.sent == []


def test_with_an_injected_transport_the_system_resolver_is_not_asked(monkeypatch):
    monkeypatch.setattr(fetcher_module.socket, "getaddrinfo",
                        lambda *a, **k: pytest.fail("the system resolver was asked"))
    assert make_fetcher(Web({SITE + "/ar.pdf": PDF})).get(SITE + "/ar.pdf").status == 200


def test_on_the_real_network_every_name_is_resolved_and_screened_first(monkeypatch):
    asked: list = []

    def getaddrinfo(host, port, *args, **kwargs):
        asked.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.0.0.7", 443))]

    monkeypatch.setattr(fetcher_module.socket, "getaddrinfo", getaddrinfo)
    fetcher = PoliteFetcher(user_agent=UA, timeout=1.0, min_interval=0)   # no transport: the wire
    with pytest.raises(FetchError) as caught:
        fetcher.get("https://ir.halvorsen-marine.example/ar.pdf")
    assert caught.value.kind == "refused_url" and "10.0.0.7" in caught.value.detail
    assert fetcher.requests == [] and asked == ["ir.halvorsen-marine.example"]
    fetcher.close()


@pytest.mark.parametrize("url", ["https://xn--a-.example/ar.pdf", "https://www.xn--a-.example/ar.pdf",
                                 "https://xn--.example/"])
def test_an_invalid_international_name_is_refused_not_raised(url):
    """F6. httpx decodes an "xn--" host to show it, and a malformed one raised
    idna.IDNAError straight out of get(): the lookup failed and the other kinds
    were never tried."""
    web = Web({})
    with pytest.raises(FetchError) as caught:
        make_fetcher(web).get(url)
    assert caught.value.kind == "refused_url"
    assert web.sent == []


def test_a_redirect_to_an_invalid_international_name_is_refused_not_raised():
    web = Web({SITE + "/ar.pdf": page(302, location="https://xn--a-.example/x.pdf")})
    with pytest.raises(FetchError) as caught:
        make_fetcher(web).get(SITE + "/ar.pdf")
    assert caught.value.kind == "refused_url"
    assert [str(r.url) for r in web.sent] == [SITE + "/ar.pdf"]


@pytest.mark.parametrize("html", [
    '<html><body><form action="https://xn--a-.example/"><input name="q"></form>'
    '<a href="/ar.pdf">Annual report</a></body></html>',
    '<html><head><meta http-equiv="refresh" content="5; url=https://xn--a-.example/"></head>'
    '<body>Investors</body></html>',
], ids=["form action", "meta refresh"])
def test_a_page_pointing_at_an_invalid_international_name_is_still_read(html):
    got = make_fetcher(Web({SITE + "/investors": page(body=html)})).get(SITE + "/investors")
    assert got.status == 200


@pytest.mark.parametrize("charset", ["base64", "rot13", "undefined", "idna", "zlib", "punycode"])
def test_a_page_declaring_a_charset_that_is_no_text_encoding_is_still_read(charset):
    # Python's codec registry holds bytes-to-bytes codecs and one that always
    # fails; a page naming one of them made decoding raise out of get().
    body = "<html><body>Annual report 2025 — Halvorsen</body></html>".encode("utf-8")
    meta = ('<html><head><meta charset="%s"></head><body>Annual report 2025</body></html>'
            % charset).encode("ascii")
    web = Web({SITE + "/h": page(body=body, content_type=f"text/html; charset={charset}"),
               SITE + "/m": page(body=meta, content_type="text/html"),
               SITE + "/403": page(403, body, content_type=f"text/html; charset={charset}")})
    fetcher = make_fetcher(web, min_interval=0)
    assert "Annual report 2025" in fetcher.get(SITE + "/h").text
    assert "Annual report 2025" in fetcher.get(SITE + "/m").text
    with pytest.raises(Barrier):
        fetcher.get(SITE + "/403")


def test_only_a_barrier_or_a_fetch_error_ever_leaves_get():
    # Whatever goes wrong below the fetcher costs the URL, never the lookup.
    def explode(request: httpx.Request) -> httpx.Response:
        raise ValueError("a parser nobody expected to fail")
    with pytest.raises(FetchError) as caught:
        make_fetcher(Web({SITE + "/ar.pdf": explode})).get(SITE + "/ar.pdf")
    assert "ValueError" in caught.value.detail


# ------------------------------------------- what the re-verification found
# Round three (fix list B1, B2). Both are pages misread as barriers: the safe
# direction, but each one sent a readable investor page, or a site with no
# robots.txt, to an analyst for nothing. Every test below that pins the fix was
# seen failing before it; the ones that pin what must KEEP being a barrier are
# marked so.

# Cloudflare's JavaScript-detection sensor, as Cloudflare injects it into
# ordinary pages. "{path}" is where the sensor script lives.
CF_JSD_SENSOR = """<script>(function(){function c(){var b=a.contentDocument||a.contentWindow.document;
if(b){var d=b.createElement('script');d.innerHTML="window.__CF$cv$params={r:'8d1b2c3d4e5f6789',
t:'MTczMDAwMDAwMC4wMDAwMDA='};var a=document.createElement('script');a.nonce='';
a.src='{path}main.js';document.getElementsByTagName('head')[0].appendChild(a);";
b.getElementsByTagName('head')[0].appendChild(d)}}})();</script>"""

# The path pages load the sensor from today, with the /h/<letter>/ segment,
# and the older one the fetcher already let through.
CF_JSD_PATHS = {
    "current /h/b/ path": "/cdn-cgi/challenge-platform/h/b/scripts/jsd/e0c90b6a3ed1/",
    "current /h/g/ path": "/cdn-cgi/challenge-platform/h/g/scripts/jsd/5c2f0d1a7b3e/",
    "older path": "/cdn-cgi/challenge-platform/scripts/jsd/",
}


def _with_sensor(html: str, path: str) -> str:
    return html.replace("</body>", CF_JSD_SENSOR.replace("{path}", path) + "</body>")


@pytest.mark.parametrize("path", CF_JSD_PATHS.values(), ids=CF_JSD_PATHS.keys())
def test_cloudflares_detection_sensor_on_an_ordinary_page_is_not_a_challenge(path):
    """B1. The pattern exempted only the older sensor path, so every page on a
    Cloudflare site that loads the sensor from /h/b/ read as "a Cloudflare
    challenge": the investor page under 200, and under F1's reading of error
    pages a missing robots.txt (404) too, which stopped the whole entity."""
    investors = _with_sensor("""<html><head><title>Investors</title></head><body>
        <a href="/ar-2025.pdf">Annual report 2025</a></body></html>""", path)
    missing = _with_sensor("""<html><head><title>Page not found</title></head><body>
        <h1>Page not found</h1><p>The page you asked for does not exist.</p></body></html>""", path)
    web = Web({SITE + "/investors": page(body=investors), SITE + "/robots.txt": page(404, missing)})
    fetcher = make_fetcher(web, min_interval=0)
    assert fetcher.get(SITE + "/investors").status == 200
    with pytest.raises(FetchError) as caught:
        fetcher.get(SITE + "/robots.txt")
    assert caught.value.kind == "not_found"
    assert fetcher.barred_hosts == {}


CF_INTERSTITIAL_SCRIPTS = {
    "managed challenge": "/cdn-cgi/challenge-platform/h/g/orchestrate/managed/v1?ray=8a1c",
    "challenge page": "/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1?ray=8a1b",
    "JS challenge, no /h/ segment": "/cdn-cgi/challenge-platform/orchestrate/jsch/v1?ray=8a1d",
    "captcha": "/cdn-cgi/challenge-platform/h/b/orchestrate/captcha/v1?ray=8a1e",
}


@pytest.mark.parametrize("status", [200, 404])
@pytest.mark.parametrize("src", CF_INTERSTITIAL_SCRIPTS.values(), ids=CF_INTERSTITIAL_SCRIPTS.keys())
def test_cloudflares_interstitial_scripts_are_still_a_challenge(src, status):
    """MUST KEEP HOLDING (B1). The narrower pattern exempts the sensor only.
    Each page here carries nothing but the interstitial's own script, so the
    challenge-platform pattern alone has to recognise it."""
    body = f"""<html><head><title>www.halvorsen-marine.com</title></head><body>
        <noscript>Enable JavaScript to continue.</noscript>
        <script src="{src}"></script></body></html>"""
    web = Web({SITE + "/ar/2025.pdf": page(status, body)})
    with pytest.raises(Barrier) as caught:
        make_fetcher(web).get(SITE + "/ar/2025.pdf")
    assert caught.value.kind == BARRIER_HUMAN_CHECK and "Cloudflare" in caught.value.detail


CAPTCHA_WIDGETS = {
    "reCAPTCHA": """<div class="g-recaptcha" data-sitekey="6LcXXXX"></div>
        <script src="https://www.google.com/recaptcha/api.js" async defer></script>""",
    "hCaptcha": """<div class="h-captcha" data-sitekey="10000000-ffff-ffff-ffff-000000000001"></div>
        <script src="https://js.hcaptcha.com/1/api.js" async defer></script>""",
    "Turnstile": """<div class="cf-turnstile" data-sitekey="0x4AAAAAAAB"></div>
        <script src="https://challenges.cloudflare.com/turnstile/v0/api.js" async defer></script>""",
}


def ir_page(*, title: str = "Investor relations | Halvorsen Marine ASA", head: str = "",
            alert_widget: str = "", body: str = "") -> str:
    """An investor-relations page the way a listed company publishes one: the
    site's navigation, the reports, a financial calendar, an IR contact, an
    e-mail-alert signup (where a captcha widget usually sits) and a footer."""
    reports = "".join(
        f'<li><a href="/investors/reports/{kind}-{year}.pdf">{label} {year} (PDF, {size} MB)</a></li>'
        for year in (2025, 2024, 2023, 2022)
        for kind, label, size in (("annual-report", "Annual report", 6.4),
                                  ("half-year-report", "Half-year report", 2.1),
                                  ("sustainability-report", "Sustainability report", 3.8)))
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="/assets/site.css">{head}</head><body>
<header><nav><a href="/">Home</a> <a href="/about">About us</a> <a href="/fleet">Fleet and services</a>
<a href="/sustainability">Sustainability</a> <a href="/investors">Investors</a> <a href="/careers">Careers</a>
<a href="/news">News</a> <a href="/contact">Contact</a></nav></header>
<main><h1>Investor relations</h1>
<p>Halvorsen Marine ASA is listed on the Oslo Stock Exchange under the ticker HALV. This section
holds the Group's financial reports, presentations and the financial calendar, together with the
information the Group publishes as an issuer of listed securities.</p>
<h2>Latest announcements</h2><ul>
<li>27 Oct 2026 - Halvorsen Marine ASA: Contract award for two offshore supply vessels</li>
<li>20 Aug 2026 - Halvorsen Marine ASA: Results for the first half of 2026</li>
<li>14 Jul 2026 - Halvorsen Marine ASA: Mandatory notification of trade by a primary insider</li>
<li>23 Apr 2026 - Halvorsen Marine ASA: Minutes of the annual general meeting</li>
<li>2 Apr 2026 - Halvorsen Marine ASA: Notice of the annual general meeting 2026</li></ul>
<h2>Financial reports</h2><ul>{reports}</ul>
<h2>Financial calendar</h2><table><tr><td>Fourth quarter 2025 results</td><td>12 February 2026</td></tr>
<tr><td>Annual general meeting</td><td>23 April 2026</td></tr>
<tr><td>First quarter 2026 results</td><td>7 May 2026</td></tr>
<tr><td>Half-year 2026 results</td><td>20 August 2026</td></tr></table>
<h2>Investor contact</h2><p>Ingrid Solberg, Head of Investor Relations, +47 22 00 00 00,
ir@halvorsen-marine.com. Questions on shareholdings are answered by the Group's registrar.</p>
<h2>Subscribe to e-mail alerts</h2><p>Receive our stock exchange announcements and financial reports
by e-mail on the day they are published. You can unsubscribe at any time.</p>
<form action="/investors/alerts" method="post"><label>E-mail address <input type="email" name="email">
</label>{alert_widget}<button>Subscribe</button></form>{body}</main>
<footer><p>© 2026 Halvorsen Marine ASA. Organisation number 987 654 321. Registered office:
Strandkaien 4, 0150 Oslo, Norway.</p><a href="/legal/terms-of-use">Terms of use</a>
<a href="/legal/privacy">Privacy notice</a> <a href="/legal/cookies">Cookie settings</a></footer>
<div id="cookie-notice"><p>We use cookies that are necessary for the site to work and, with your
consent, cookies that help us understand how the site is used. You can change your choice at any
time under Cookie settings.</p><button>Accept all</button><button>Necessary only</button></div>
</body></html>"""


@pytest.mark.parametrize("widget", CAPTCHA_WIDGETS.values(), ids=CAPTCHA_WIDGETS.keys())
def test_a_captcha_guarding_a_form_on_a_readable_page_is_not_a_barrier(widget):
    """B2 (ruling). A widget marker means a captcha guards a FORM on the page,
    here the e-mail-alert signup. The fetcher never submits a form, so the
    page is as readable as it ever was; calling it a barrier sent a readable
    investor page to an analyst for nothing, the opposite of spec §6 layer 1.
    Asked for as a PAGE (D1): only a page to read keeps this exemption."""
    html = ir_page(alert_widget=widget)
    web = Web({SITE + "/investors": page(body=html)})
    fetcher = make_fetcher(web)
    got = fetcher.get(SITE + "/investors", expect="page")
    assert got.status == 200 and "/investors/reports/annual-report-2025.pdf" in got.text
    assert fetcher.barred_hosts == {}


@pytest.mark.parametrize("expect", ["page", "listing", "document"])
@pytest.mark.parametrize("status", [400, 404, 500])
@pytest.mark.parametrize("widget", CAPTCHA_WIDGETS.values(), ids=CAPTCHA_WIDGETS.keys())
def test_a_captcha_widget_on_an_error_page_is_still_a_human_check(widget, status, expect):
    """MUST KEEP HOLDING (B2, and D1). Under an error status the page IS the
    answer to what was asked for, however long it is, and a captcha on it is
    the site's reply to us, even where a page was asked for."""
    web = Web({SITE + "/investors/annual-report-2025.pdf": page(status, ir_page(alert_widget=widget))})
    with pytest.raises(Barrier) as caught:
        make_fetcher(web).get(SITE + "/investors/annual-report-2025.pdf", expect=expect)
    assert caught.value.kind == BARRIER_HUMAN_CHECK and caught.value.status == status


def _widget_page(visible_chars: int) -> str:
    """A reCAPTCHA page whose visible text is exactly `visible_chars` long,
    wrapped in more script, style, comment and markup than text, so the count
    can only come out right if those are left out of it."""
    script = "var cfg = {theme: 'light', size: 'normal'};" * 400
    style = "body {margin: 0} .note {color: #333} " * 300
    comment = "layout " * 500
    return ('<!doctype html><html><head><style>' + style + '</style><script>' + script
            + '</script><!-- ' + comment + ' --></head><body><div class="wrap">'
            '<div class="g-recaptcha" data-sitekey="6LcXXXX"></div><p class="note">'
            + "a" * visible_chars + '</p></div>'
            '<script src="https://www.google.com/recaptcha/api.js"></script></body></html>')


def test_a_widget_page_is_a_human_check_up_to_the_interstitial_size_and_not_beyond():
    """B2. The threshold, from both sides, for a page asked for as a page (the
    only request it applies to since D1). At exactly the limit the captcha is
    most of what the page says, so the page IS the challenge; one character
    more and it is a page with a captcha on it."""
    limit = fetcher_module.INTERSTITIAL_TEXT_CHARS
    at = Web({SITE + "/check": page(body=_widget_page(limit))})
    with pytest.raises(Barrier) as caught:
        make_fetcher(at).get(SITE + "/check", expect="page")
    assert caught.value.kind == BARRIER_HUMAN_CHECK and "reCAPTCHA" in caught.value.detail
    over = Web({SITE + "/check": page(body=_widget_page(limit + 1))})
    assert make_fetcher(over).get(SITE + "/check", expect="page").status == 200


INTERSTITIAL_MARKERS = {
    "Cloudflare cf_chl_ option": ("", "<script>window._cf_chl_opt={cvId: '3'};</script>"),
    "Cloudflare cf-chl class": ("", '<div class="cf-chl-widget"></div>'),
    "'Checking your browser'": ("", "<p>Checking your browser before accessing the site.</p>"),
    "'Just a moment' title": ("title:Just a moment...", ""),
    "'Attention Required' title": ("title:Attention Required! | Cloudflare", ""),
    "DataDome": ("", '<script src="https://ct.captcha-delivery.com/c.js"></script>'),
    "PerimeterX": ("", '<div id="px-captcha"></div>'),
    "AWS WAF": ("", '<script src="https://0a1b.edge.sdk.awswaf.com/0a1b/9f8e/challenge.js"></script>'),
    "Akamai": ("", '<div id="sec-if-cpt-container"></div>'),
    "Incapsula": ("", '<script src="/_Incapsula_Resource?SWJIYLWA=719d34d31c8e3a6e"></script>'),
    "'verify you are human'": ("", "<p>Please verify you are human to continue.</p>"),
    "'I'm not a robot'": ("", "<label>I'm not a robot</label>"),
}


@pytest.mark.parametrize("title, marker", INTERSTITIAL_MARKERS.values(), ids=INTERSTITIAL_MARKERS.keys())
def test_an_interstitial_marker_is_a_human_check_however_long_the_page(title, marker):
    """MUST KEEP HOLDING (B2 ruling). Only a captcha WIDGET is weighed against
    the page's length. A marker that only an interstitial carries is the page
    being the challenge, so it is a barrier on a 200 whatever else is there,
    on a request for a page too, the one request that weighs a widget."""
    kwargs = {"title": title.split(":", 1)[1]} if title else {}
    web = Web({SITE + "/investors": page(body=ir_page(body=marker, **kwargs))})
    with pytest.raises(Barrier) as caught:
        make_fetcher(web).get(SITE + "/investors", expect="page")
    assert caught.value.kind == BARRIER_HUMAN_CHECK, str(caught.value)


# Round four (fix list D1). B2's exemption weighed a widget against the page's
# length whatever the request was, and a captcha gate wrapped in the site's own
# theme is long: answering a report link it read as "not the document" and the
# engine asked the same site for its next URL; answering robots.txt it read as
# a file with no rules, which allows everything. What the tool ASKED FOR now
# decides. Every test below was seen failing before the fix.

_THEME_NAV = (
    ("unternehmen", "Unternehmen"), ("geschichte", "Geschichte seit 1921"),
    ("standorte", "Standorte in Europa und Übersee"), ("vorstand", "Vorstand und Aufsichtsrat"),
    ("produkte", "Produkte"), ("gleitlager", "Gleitlager und Buchsen"),
    ("waelzlager", "Wälzlager für Schwerlastanwendungen"), ("dichtungen", "Dichtungssysteme"),
    ("kupplungen", "Kupplungen und Gelenkwellen"), ("getriebe", "Getriebe und Antriebstechnik"),
    ("sonderanfertigung", "Sonderanfertigungen nach Zeichnung"), ("branchen", "Branchen"),
    ("windenergie", "Windenergie"), ("schienenverkehr", "Schienenverkehr"),
    ("schiffbau", "Schiffbau und Offshore"), ("landtechnik", "Land- und Forsttechnik"),
    ("service", "Service"), ("ersatzteile", "Ersatzteilversorgung"),
    ("schadensanalyse", "Schadensanalyse im eigenen Labor"), ("schulung", "Schulungen"),
    ("investoren", "Investor Relations"), ("berichte", "Berichte und Präsentationen"),
    ("finanzkalender", "Finanzkalender"), ("hauptversammlung", "Hauptversammlung"),
    ("aktie", "Die Aktie"), ("anleihe", "Anleihe 2024/2029"),
    ("governance", "Corporate Governance"),
    ("stimmrechte", "Stimmrechtsmitteilungen"), ("presse", "Presse"),
    ("karriere", "Karriere"), ("ausbildung", "Ausbildung und duales Studium"),
    ("kontakt", "Kontakt und Anfahrt")) + tuple(
    (f"produkte/{series.lower()}", f"Baureihe {series} {label}") for series, label in (
        ("GL100", "Gleitlager wartungsfrei"), ("GL200", "Gleitlager geschmiert"),
        ("WL300", "Pendelrollenlager"), ("WL400", "Zylinderrollenlager"),
        ("DS500", "Radialwellendichtringe"), ("DS600", "Gleitringdichtungen"),
        ("KU700", "Elastische Kupplungen"), ("KU800", "Zahnkupplungen"),
        ("GT900", "Stirnradgetriebe")))


def themed_download_gate(widget: str) -> str:
    """A captcha download gate in the site's own theme: its navigation, the
    gate's two German sentences and the captcha in a form, its legal footer and
    its cookie notice. No interstitial marker is in it (those are a vendor's
    and in English), and the theme alone carries it past
    INTERSTITIAL_TEXT_CHARS, so B2 alone read it as a readable page."""
    nav = "".join(f'<li><a href="/{slug}/">{label}</a></li>' for slug, label in _THEME_NAV)
    return f"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<title>Download Geschäftsbericht 2025 | Rheinauer Lagertechnik AG</title>
<link rel="stylesheet" href="/assets/theme.css"></head><body>
<header><a href="/" class="logo">Rheinauer Lagertechnik AG</a><nav><ul>{nav}</ul></nav></header>
<main><h1>Geschäftsbericht 2025 herunterladen</h1>
<p>Bitte bestätigen Sie vor dem Herunterladen die Sicherheitsabfrage. Der Download beginnt
danach automatisch.</p>
<form method="post" action="/downloads/freigabe">{widget}<button>Herunterladen</button>
</form></main>
<footer><p>Rheinauer Lagertechnik AG · Hafenstraße 31 · 68159 Mannheim · Deutschland ·
Telefon +49 621 000 000 · Telefax +49 621 000 001 · info@rheinauer-lagertechnik.example</p>
<p>Sitz der Gesellschaft: Mannheim · Registergericht: Amtsgericht Mannheim HRB 707070 ·
Vorstand: Dr. Jana Beispiel (Vorsitzende), Thomas Muster · Vorsitzender des Aufsichtsrats:
Prof. Dr. Lutz Exempel · Umsatzsteuer-Identifikationsnummer DE 000 000 000</p>
<ul><li>Impressum</li><li>Datenschutz</li><li>Nutzungsbedingungen</li><li>Barrierefreiheit</li>
<li>Hinweisgebersystem</li><li>Allgemeine Verkaufsbedingungen</li><li>Einkaufsbedingungen</li>
<li>Cookie-Einstellungen</li></ul><p>© 2026 Rheinauer Lagertechnik AG. Alle Rechte vorbehalten.</p>
</footer><div class="cookie-notice"><p>Wir verwenden technisch notwendige Cookies, damit diese
Website funktioniert. Mit Ihrer Einwilligung verwenden wir außerdem Cookies zu Statistikzwecken,
um unser Angebot zu verbessern. Ihre Einwilligung können Sie jederzeit unter
Cookie-Einstellungen widerrufen.</p><button>Alle akzeptieren</button>
<button>Nur notwendige</button></div></body></html>"""


# The two answers a request for a FILE can get that carry a widget: the site's
# themed gate, and a readable investor page with a captcha on its alert signup.
# Asked for a file, either is a gate: the site answered with a captcha page.
FILE_ANSWERS = {"themed gate": themed_download_gate,
                "investor page": lambda widget: ir_page(alert_widget=widget)}


@pytest.mark.parametrize("expect", [None, "document", "robots"],
                         ids=["the default", "document", "robots"])
@pytest.mark.parametrize("answer", FILE_ANSWERS.values(), ids=FILE_ANSWERS.keys())
@pytest.mark.parametrize("widget", CAPTCHA_WIDGETS.values(), ids=CAPTCHA_WIDGETS.keys())
def test_a_captcha_page_answering_a_request_for_a_file_is_a_human_check_however_long(
        widget, answer, expect):
    """D1. Asked for a document or for robots.txt, an HTML answer carrying a
    captcha widget is the gate, whatever its length: the tool asked for a file
    and got a page with a captcha on it. The DEFAULT is this strict reading,
    so a caller that forgets to say what it asked for fails closed. The host is
    then barred: the site's next URL is not asked for."""
    body = answer(widget)
    assert len(fetcher_module._visible_text(body.lower())) > fetcher_module.INTERSTITIAL_TEXT_CHARS
    asked = SITE + "/investors/downloads/geschaeftsbericht-2025.pdf"
    web = Web({asked: page(body=body)})
    fetcher = make_fetcher(web)
    kwargs = {} if expect is None else {"expect": expect}
    with pytest.raises(Barrier) as caught:
        fetcher.get(asked, **kwargs)
    assert caught.value.kind == BARRIER_HUMAN_CHECK and caught.value.status == 200
    with pytest.raises(Barrier):
        fetcher.get(SITE + "/investors/annual-report-2025.pdf", **kwargs)
    assert len(web.sent) == 1
    assert_nothing_but_plain_gets(web)


@pytest.mark.parametrize("widget", CAPTCHA_WIDGETS.values(), ids=CAPTCHA_WIDGETS.keys())
def test_a_redirect_from_a_report_link_to_a_themed_gate_is_a_human_check(widget):
    """D1. The gate usually sits behind the report link's redirect, and what
    was asked for is still the document."""
    asked = SITE + "/investors/annual-report-2025.pdf"
    gate = SITE + "/downloads/freigabe?datei=annual-report-2025.pdf"
    web = Web({asked: page(302, location=gate),
               gate.split("?")[0]: page(body=themed_download_gate(widget))})
    with pytest.raises(Barrier) as caught:
        make_fetcher(web).get(asked)
    assert caught.value.kind == BARRIER_HUMAN_CHECK


@pytest.mark.parametrize("expect", ["pdf", "Page", "html", "Listing", "list", "", None])
def test_an_expectation_the_fetcher_does_not_know_is_refused_before_anything_is_sent(expect):
    """D1, and T3's fourth. The expectations are exact. A misspelt one is the
    caller's bug, refused loudly before anything is sent, never quietly read as
    one of the four."""
    web = Web({SITE + "/ar.pdf": page(body=b"%PDF-1.7", content_type="application/pdf")})
    fetcher = make_fetcher(web)
    with pytest.raises(ValueError):
        fetcher.get(SITE + "/ar.pdf", expect=expect)
    assert web.sent == [] and fetcher.requests == []


@pytest.mark.parametrize("expect", ["page", "listing", "document", "robots"])
def test_what_was_asked_for_changes_nothing_but_the_widget_reading(expect):
    """MUST KEEP HOLDING (D1). The expectation weighs a captcha widget and
    nothing else: a PDF is still never inspected, an ordinary page with
    Cloudflare's sensor or invisible reCAPTCHA scoring is still returned, and
    a login, a block page and an interstitial are barriers whatever was asked
    for."""
    pdf = b"%PDF-1.7\n... g-recaptcha h-captcha cf-turnstile ..."
    sensor = ORDINARY_PAGES["Cloudflare's sensor script on a normal page"]
    scoring = ORDINARY_PAGES["invisible reCAPTCHA v3 scoring"]
    web = Web({SITE + "/ar.pdf": page(body=pdf, content_type="application/pdf"),
               SITE + "/sensor": page(body=sensor), SITE + "/v3": page(body=scoring)})
    fetcher = make_fetcher(web)
    assert fetcher.get(SITE + "/ar.pdf", expect=expect).content == pdf
    assert fetcher.get(SITE + "/sensor", expect=expect).status == 200
    assert fetcher.get(SITE + "/v3", expect=expect).status == 200
    for body, kind in ((LOGIN_PAGE, BARRIER_LOGIN), (CLOUDFLARE_INTERSTITIAL, BARRIER_HUMAN_CHECK),
                       (F5_ASM_BLOCK, BARRIER_BLOCKED)):
        barrier_web = Web({SITE + "/x": page(body=body)})
        with pytest.raises(Barrier) as caught:
            make_fetcher(barrier_web).get(SITE + "/x", expect=expect)
        assert caught.value.kind == kind


# Round six (fix list T3). An investor page whose address is named like a
# download section — /investors/downloads/, /investitori/download/ — was asked
# for as a document, so the captcha on its e-mail-alert signup was a human
# check and the entity stopped on a page anyone may read. Asked for as a
# page, the same address was the round-four s3 hole: a themed download gate is
# long, and its widget passed as a signup form. A LISTING is read like a page,
# except that the widget is a form only on a page that links a document file:
# a listing names its documents, and a download gate does not. Each test below
# was seen failing before the fix.

@pytest.mark.parametrize("widget", CAPTCHA_WIDGETS.values(), ids=CAPTCHA_WIDGETS.keys())
def test_a_listing_that_links_its_documents_keeps_its_signup_captcha_a_form(widget):
    html = ir_page(alert_widget=widget)
    assert len(fetcher_module._visible_text(html.lower())) > fetcher_module.INTERSTITIAL_TEXT_CHARS
    web = Web({SITE + "/investors/downloads/": page(body=html)})
    fetcher = make_fetcher(web)
    got = fetcher.get(SITE + "/investors/downloads/", expect="listing")
    assert got.status == 200 and "/investors/reports/annual-report-2025.pdf" in got.text
    assert fetcher.barred_hosts == {}


@pytest.mark.parametrize("widget", CAPTCHA_WIDGETS.values(), ids=CAPTCHA_WIDGETS.keys())
def test_a_listing_that_links_no_document_is_the_gate_its_captcha_says_it_is(widget):
    """The round-four s3 gate, behind an address with no extension: long, in
    the site's theme, and linking nothing but the site's own pages."""
    asked = SITE + "/investors/download/geschaeftsbericht-2025"
    web = Web({asked: page(body=themed_download_gate(widget))})
    fetcher = make_fetcher(web)
    with pytest.raises(Barrier) as caught:
        fetcher.get(asked, expect="listing")
    assert caught.value.kind == BARRIER_HUMAN_CHECK and caught.value.status == 200
    with pytest.raises(Barrier):
        fetcher.get(SITE + "/investors/annual-report-2025.pdf", expect="listing")
    assert web.count(SITE + "/investors/annual-report-2025.pdf") == 0


@pytest.mark.parametrize("hidden", {
    "in a script": "<script>var next = '/files/geschaeftsbericht-2025.pdf';</script>",
    "in a comment": "<!-- <a href='/files/geschaeftsbericht-2025.pdf'>PDF</a> -->",
    "as text": "<p>geschaeftsbericht-2025.pdf (6.4 MB)</p>",
    "in a query": "<a href='/downloads/freigabe?datei=geschaeftsbericht-2025.pdf'>Weiter</a>",
    "as a form's action": "<form action='/files/geschaeftsbericht-2025.pdf'></form>",
}.values(), ids=["in a script", "in a comment", "as text", "in a query", "as a form's action"])
def test_only_a_link_a_reader_could_follow_to_a_document_makes_a_listing(hidden):
    """A gate that names its file in its script, a comment, its text, a
    query or the form the captcha guards still names no document a reader
    could open from it: its widget is the gate."""
    gate = themed_download_gate(CAPTCHA_WIDGETS["reCAPTCHA"]).replace("</main>", f"{hidden}</main>")
    web = Web({SITE + "/investors/download/gb-2025": page(body=gate)})
    with pytest.raises(Barrier) as caught:
        make_fetcher(web).get(SITE + "/investors/download/gb-2025", expect="listing")
    assert caught.value.kind == BARRIER_HUMAN_CHECK


def test_a_listing_short_enough_to_be_the_challenge_is_one_whatever_it_links():
    """The page rule's own floor holds for a listing: a widget page no longer
    than a challenge is the challenge, a document link on it or not."""
    limit = fetcher_module.INTERSTITIAL_TEXT_CHARS
    body = _widget_page(limit - 40).replace(
        "</body>", "<a href='/ar-2025.pdf'>AR 2025</a></body>")
    web = Web({SITE + "/check": page(body=body)})
    with pytest.raises(Barrier) as caught:
        make_fetcher(web).get(SITE + "/check", expect="listing")
    assert caught.value.kind == BARRIER_HUMAN_CHECK


def test_a_captcha_gate_on_a_report_link_stops_the_entity_and_its_next_url_is_never_asked(
        tmp_path, monkeypatch):
    """D1 through a whole lookup, the reviewer's q1c, and the one test in this
    file that runs one. The report link answers 200 with the site's themed
    captcha gate. Under B2 alone it was "not the document", and the engine
    went on to fetch the same site's next URL and filed it. The lookup now
    stops on the gate, and the next URL is never sent."""
    from tests.retrieval_harness import Harness, outcome

    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    name, regno = "Rheinauer Lagertechnik AG", "HRB 707070"
    site = h.site("www.rheinauer-lagertechnik.example", name, regno).publish()
    gated = f"{site.root}/investors/downloads/geschaeftsbericht-2025.pdf"
    h.web.serve(gated, themed_download_gate(CAPTCHA_WIDGETS["reCAPTCHA"]))
    h.searches["annual_report"] = [site.page, gated, site.report]
    lookup = h.lookup(legal_name=name, country="DE", registration_number=regno,
                      kinds=["annual_report"])
    assert h.web.count(gated) == 1
    assert h.web.count(site.report) == 0
    assert lookup["status"] == "blocked"
    assert outcome(lookup, "annual_report")["reason_code"] == "barrier_human_check"


# THE STATIC GUARD. The tests above prove what PoliteFetcher does; this proves
# nothing else in the package goes around it. Every file under src/cam/services/retrieval/ is read
# as source when the suite runs, so the guard covers modules added after it was
# written. A file that does not parse fails it too: a guard that skipped what it
# could not read would be one that a syntax error could switch off.

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "cam" / "services" / "retrieval"

# Tools whose purpose is to look like a browser or to get past a bot check.
# Refused everywhere, the fetcher included.
BYPASS_TOOLS = frozenset({
    "selenium", "seleniumwire", "seleniumbase", "playwright", "pyppeteer", "pyppeteer2",
    "undetected_chromedriver", "nodriver", "zendriver", "botasaurus", "DrissionPage",
    "splinter", "helium", "cloudscraper", "cfscrape", "requests_html", "mechanize",
    "mechanicalsoup", "MechanicalSoup", "robobrowser", "curl_cffi", "tls_client", "primp",
    "hrequests", "fake_useragent", "fake_headers", "twocaptcha", "python_anticaptcha",
    "anticaptchaofficial", "capsolver", "capmonster_python", "pycapmonster", "pyautogui",
})
# A subprocess can run curl, wget or a headless browser where nothing here can see it.
SHELL_MODULES = frozenset({"subprocess", "pty", "pexpect", "sh", "plumbum"})
OS_SHELL_CALLS = frozenset({"system", "popen", "execl", "execle", "execlp", "execlpe", "execv",
                            "execve", "execvp", "execvpe", "spawnl", "spawnle", "spawnlp",
                            "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe",
                            "posix_spawn", "posix_spawnp", "startfile"})
# HTTP clients other than the fetcher's. Allowed in fetcher.py only.
RAW_HTTP_MODULES = frozenset({
    "requests", "urllib.request", "urllib3", "aiohttp", "http.client", "pycurl", "socket",
    "httplib2", "treq", "scrapy", "websocket", "websockets", "tornado.httpclient", "niquests",
    "grequests", "ftplib", "telnetlib", "asks", "uplink"})
# httpx calls that build a client or send a request.
HTTPX_SENDERS = frozenset({"Client", "AsyncClient", "HTTPTransport", "AsyncHTTPTransport",
                           "get", "post", "put", "patch", "delete", "head", "options",
                           "request", "stream"})
# A browser's User-Agent written out as a literal.
UA_LITERAL = re.compile(r"mozilla/\d|applewebkit/\d|chrome/\d+\.\d|gecko/\d{6,}", re.IGNORECASE)

# The two modules allowed to call the platform's own services: the fetcher for
# the outside world, resolver.py for the gateway (contract §0).
FETCHER = "fetcher.py"
PLATFORM_CALLERS = frozenset({"fetcher.py", "resolver.py"})


def _within(module: str, names: frozenset) -> str | None:
    parts = module.split(".")
    for i in range(1, len(parts) + 1):
        candidate = ".".join(parts[:i])
        if candidate in names:
            return candidate
    return None


def boundary_violations(source: str, relpath: str) -> list[str]:
    """Every way `source` reaches outside the retrieval boundary."""
    tree = ast.parse(source, filename=relpath)
    found: list[str] = []
    is_fetcher = relpath == FETCHER
    may_call_platform = relpath in PLATFORM_CALLERS
    httpx_modules: set[str] = set()
    httpx_names: dict[str, str] = {}
    os_modules: set[str] = set()
    os_names: dict[str, str] = {}
    decorators = {id(d) for node in ast.walk(tree)
                  if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                  for d in node.decorator_list}

    def flag(line: int, what: str) -> None:
        found.append(f"{relpath}:{line}: {what}")

    def imported(module: str, line: int) -> None:
        tool = _within(module, BYPASS_TOOLS)
        if tool:
            flag(line, f"imports {tool}, a browser-automation or anti-bot tool (spec §5)")
        shell = _within(module, SHELL_MODULES)
        if shell:
            flag(line, f"imports {shell}: a subprocess can fetch where the fetcher cannot see")
        if not is_fetcher:
            raw = _within(module, RAW_HTTP_MODULES)
            if raw:
                flag(line, f"imports {raw}; every external request goes through PoliteFetcher")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported(alias.name, node.lineno)
                if alias.name == "httpx":
                    httpx_modules.add(alias.asname or "httpx")
                if alias.name == "os":
                    os_modules.add(alias.asname or "os")
        elif isinstance(node, ast.ImportFrom) and not node.level:
            module = node.module or ""
            imported(module, node.lineno)
            for alias in node.names:
                imported(f"{module}.{alias.name}", node.lineno)
                if module == "httpx":
                    httpx_names[alias.asname or alias.name] = alias.name
                if module == "os":
                    os_names[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if UA_LITERAL.search(node.value):
                flag(node.lineno, "spells out a browser's User-Agent")

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else (
            func.id if isinstance(func, ast.Name) else "")
        receiver = func.value.id if (isinstance(func, ast.Attribute)
                                     and isinstance(func.value, ast.Name)) else None
        line = node.lineno
        if not is_fetcher:
            if receiver in httpx_modules and name in HTTPX_SENDERS:
                flag(line, f"calls httpx.{name}; every external request goes through PoliteFetcher")
            if isinstance(func, ast.Name) and httpx_names.get(name) in HTTPX_SENDERS:
                flag(line, f"calls httpx.{httpx_names[name]}; every external request goes "
                           "through PoliteFetcher")
        if not may_call_platform and id(node) not in decorators:
            if isinstance(func, ast.Attribute) and name == "post":
                flag(line, "calls .post(; only the fetcher and resolver.py send requests")
            if name == "gateway_client":
                flag(line, "opens a gateway client; platform calls belong in resolver.py")
        if name == "urlopen":
            flag(line, "calls urlopen; every external request goes through PoliteFetcher")
        if (receiver in os_modules and name in OS_SHELL_CALLS) or (
                isinstance(func, ast.Name) and os_names.get(name) in OS_SHELL_CALLS):
            flag(line, f"calls os.{os_names.get(name, name)}: a shell can fetch where the "
                       "fetcher cannot see")
        if name == "RobotFileParser" and (node.args or node.keywords):
            flag(line, "gives RobotFileParser a URL, so it would fetch robots.txt itself")
        if isinstance(func, ast.Attribute) and name == "set_url":
            flag(line, "calls set_url: robots.txt is fetched through PoliteFetcher, then parsed")
        if name in ("import_module", "__import__") and node.args and isinstance(
                node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            imported(node.args[0].value, line)
    return found


def _package_files() -> list[Path]:
    return sorted(p for p in PACKAGE.rglob("*.py") if "__pycache__" not in p.parts)


@pytest.mark.parametrize("path", _package_files(),
                         ids=lambda p: p.relative_to(PACKAGE).as_posix())
def test_no_module_in_the_retrieval_package_goes_around_the_fetcher(path):
    relpath = path.relative_to(PACKAGE).as_posix()
    source = path.read_text(encoding="utf-8")
    try:
        problems = boundary_violations(source, relpath)
    except SyntaxError as exc:
        pytest.fail(f"{relpath} does not parse, so the boundary guard cannot read it: {exc}")
    assert problems == [], "\n".join(problems)


def test_the_guard_is_walking_the_real_package():
    names = {p.relative_to(PACKAGE).as_posix() for p in _package_files()}
    assert {"__init__.py", "fetcher.py", "robots.py"} <= names


GUARD_MUST_CATCH = [
    ("import selenium", "other.py", "selenium"),
    ("from selenium.webdriver import Chrome", "other.py", "selenium"),
    ("from playwright.sync_api import sync_playwright", "other.py", "playwright"),
    ("import pyppeteer", "other.py", "pyppeteer"),
    ("import undetected_chromedriver as uc", "other.py", "undetected_chromedriver"),
    ("import cloudscraper", "fetcher.py", "cloudscraper"),
    ("from requests_html import HTMLSession", "other.py", "requests_html"),
    ("import mechanize", "other.py", "mechanize"),
    ("from curl_cffi import requests", "other.py", "curl_cffi"),
    ("import requests", "feeds/sec_edgar.py", "requests"),
    ("import urllib.request", "gleif.py", "urllib.request"),
    ("from urllib import request", "gleif.py", "urllib.request"),
    ("from urllib.request import urlopen\nurlopen('https://x.example')", "terms.py", "urlopen"),
    ("import aiohttp", "lookup.py", "aiohttp"),
    ("import http.client", "lookup.py", "http.client"),
    ("import socket", "proof.py", "socket"),
    ("import httpx\nhttpx.Client()", "lookup.py", "httpx.Client"),
    ("import httpx as h\nh.get('https://x.example')", "gleif.py", "httpx.get"),
    ("from httpx import Client\nClient(timeout=5)", "feeds/dart.py", "httpx.Client"),
    ("from httpx import AsyncClient as C\nC()", "engine.py", "httpx.AsyncClient"),
    ("import httpx\nhttpx.HTTPTransport(retries=3)", "main.py", "httpx.HTTPTransport"),
    ("import httpx\nhttpx.Client(base_url='http://gateway:8080')", "resolver.py", "httpx.Client"),
    ("def f(c):\n    c.post('https://x.example', data={'user': 'a'})", "engine.py", ".post("),
    ("from cam.common.http import gateway_client\ngateway_client(s)", "engine.py", "gateway client"),
    ("import subprocess", "fetcher.py", "subprocess"),
    ("import os\nos.system('curl https://x.example')", "engine.py", "os.system"),
    ("from os import popen\npopen('wget x')", "engine.py", "os.popen"),
    ("from urllib.robotparser import RobotFileParser\nRobotFileParser('https://x.example/robots.txt')",
     "robots.py", "RobotFileParser"),
    ("def f(p):\n    p.set_url('https://x.example/robots.txt')", "robots.py", "set_url"),
    ("import importlib\nimportlib.import_module('playwright.sync_api')", "engine.py", "playwright"),
    ("__import__('selenium')", "engine.py", "selenium"),
    ("UA = 'Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36'", "lookup.py", "User-Agent"),
]


@pytest.mark.parametrize("source, relpath, expected", GUARD_MUST_CATCH,
                         ids=[f"{r}: {s.splitlines()[-1][:40]}" for s, r, _ in GUARD_MUST_CATCH])
def test_the_guard_catches_each_way_around_the_fetcher(source, relpath, expected):
    problems = boundary_violations(source, relpath)
    assert any(expected in p for p in problems), problems


GUARD_MUST_ALLOW = [
    ("import httpx\ndef f(e: httpx.HTTPError) -> None: ...", "lookup.py"),
    ("import httpx\ntry:\n    pass\nexcept httpx.TimeoutException:\n    pass", "gleif.py"),
    ("from .fetcher import PoliteFetcher\nPoliteFetcher(user_agent='CAM-Retrieval/1.0')", "engine.py"),
    ("from urllib.robotparser import RobotFileParser\np = RobotFileParser()\np.parse([])", "robots.py"),
    ("import queue\nq = queue.Queue()\nq.put(1)", "engine.py"),
    ("def f(session, row):\n    session.delete(row)", "engine.py"),
    ("from fastapi import APIRouter\nrouter = APIRouter()\n@router.post('/lookups')\n"
     "def create():\n    ...", "main.py"),
    ("import os\nos.environ.get('DART_API_KEY')", "feeds/dart.py"),
    ("from cam.common.http import gateway_client\ndef f(s):\n    with gateway_client(s) as c:\n"
     "        c.post('/api/cases/1/documents/retrieved')", "resolver.py"),
    ("import httpx, socket\nhttpx.Client()\nsocket.inet_aton('1.2.3.4')", "fetcher.py"),
]


@pytest.mark.parametrize("source, relpath", GUARD_MUST_ALLOW,
                         ids=[f"{r}: {s.splitlines()[-1][:40]}" for s, r in GUARD_MUST_ALLOW])
def test_the_guard_allows_what_the_contract_allows(source, relpath):
    assert boundary_violations(source, relpath) == []


def test_the_fetcher_module_exposes_the_contract_names():
    for name in ("BARRIER_LOGIN", "BARRIER_HUMAN_CHECK", "BARRIER_BLOCKED", "BARRIER_RATE_LIMITED",
                 "Barrier", "FetchError", "Fetched", "PoliteFetcher"):
        assert hasattr(fetcher_module, name), name
    assert (BARRIER_LOGIN, BARRIER_HUMAN_CHECK, BARRIER_BLOCKED, BARRIER_RATE_LIMITED) == (
        "login", "human_check", "blocked", "rate_limited")


# Closing review, round six, N1. A gate that carries a link to the very file
# it guards, hidden from the people it makes solve the captcha, was read as a
# listing - its widget as a signup form's - and the file behind the captcha was
# fetched through the hidden link. Hiding is inherited, so the link may sit in
# a hidden wrapper as well as carry the attribute itself. A link back to the
# page's own address with an extension is the gate naming its file, hidden or
# not. Each case was seen failing before the fix.
_GATE = SITE + "/investors/download/geschaeftsbericht-2025"
_OWN_FILE = "/investors/download/geschaeftsbericht-2025.pdf"
_OTHER = "/media/annual-report-2024.pdf"


def _gate_with(extra: str, widget: str) -> str:
    return themed_download_gate(widget).replace("</main>", extra + "</main>", 1)


@pytest.mark.parametrize("extra", {
    "hidden attribute": f"<a href='{_OTHER}' hidden>PDF</a>",
    "display:none": f"<a href='{_OTHER}' style='color:red; display : none'>PDF</a>",
    "visibility:hidden": f"<a href='{_OTHER}' style='visibility:hidden'>PDF</a>",
    "aria-hidden": f"<a href='{_OTHER}' aria-hidden='true'>PDF</a>",
    "inside noscript": f"<noscript><a href='{_OTHER}'>PDF</a></noscript>",
    "inside template": f"<template><a href='{_OTHER}'>PDF</a></template>",
    "in a hidden wrapper": f"<div hidden><p><span><a href='{_OTHER}'>PDF</a></span></p></div>",
    "in a display:none wrapper": f"<div style='display:none'><div><a href='{_OTHER}'>PDF</a>"
                                 "</div></div>",
    "its own file, visible": f"<a href='{_OWN_FILE}'>Direkt herunterladen</a>",
    "its own file, hidden": f"<a href='{_OWN_FILE}' hidden>PDF</a>",
}.values(), ids=["hidden attribute", "display:none", "visibility:hidden", "aria-hidden",
                 "inside noscript", "inside template", "in a hidden wrapper",
                 "in a display:none wrapper", "its own file, visible", "its own file, hidden"])
@pytest.mark.parametrize("widget", CAPTCHA_WIDGETS.values(), ids=CAPTCHA_WIDGETS.keys())
def test_a_link_a_visitor_is_not_offered_does_not_make_a_gate_a_listing(extra, widget):
    web = Web({_GATE: page(body=_gate_with(extra, widget))})
    with pytest.raises(Barrier) as caught:
        make_fetcher(web).get(_GATE, expect="listing")
    assert caught.value.kind == BARRIER_HUMAN_CHECK


@pytest.mark.parametrize("widget", CAPTCHA_WIDGETS.values(), ids=CAPTCHA_WIDGETS.keys())
def test_a_visible_link_to_another_document_after_a_hidden_section_still_makes_a_listing(widget):
    """Must keep holding: the ancestry is unwound when the hidden section
    closes, so a listing whose visible link follows a hidden menu is still a
    listing, not a page the parser lost its place in."""
    extra = (f"<div hidden><a href='{_OTHER}'>old</a></div>"
             "<ul><li><a href='/investors/reports/annual-report-2025.pdf'>Annual report 2025</a>"
             "</li></ul>")
    web = Web({_GATE: page(body=_gate_with(extra, widget))})
    assert make_fetcher(web).get(_GATE, expect="listing").status == 200


def test_a_file_answering_a_withholding_page_request_is_not_read():
    """N2's fetcher half. Asked for a page with withhold_files, a FILE answer's
    body is not read: the headers and at most the first kilobyte arrive, and
    the result says so. A challenge page served as application/pdf is still
    read as the page it is, and is still the barrier it is."""
    pdf = b"%PDF-1.7\n" + b"x" * 200_000
    web = Web({SITE + "/static-files/0a1b2c3d": page(body=pdf, content_type="application/pdf"),
               SITE + "/mislabelled": page(body=CLOUDFLARE_INTERSTITIAL,
                                           content_type="application/pdf")})
    fetcher = make_fetcher(web)
    got = fetcher.get(SITE + "/static-files/0a1b2c3d", expect="page", withhold_files=True)
    assert got.withheld and got.content == b"" and got.content_type == "application/pdf"
    assert not fetcher_module.is_page(got)
    full = make_fetcher(web).get(SITE + "/static-files/0a1b2c3d", expect="page")
    assert not full.withheld and full.content == pdf
    with pytest.raises(Barrier) as caught:
        make_fetcher(web).get(SITE + "/mislabelled", expect="page", withhold_files=True)
    assert caught.value.kind == BARRIER_HUMAN_CHECK
