"""The robots instruction (spec §4, check 2: "investor section open to
machines"), read through the polite fetcher and judged strictly.

Pinned here:

  * the file is fetched by PoliteFetcher, never by urllib.robotparser, so it
    goes out under our User-Agent, with our barrier detection and pacing;
  * each status maps exactly as the contract says: 404/410 absent (allowed),
    401/403 or any barrier refused (nothing allowed), 5xx or the network
    unavailable (unknown, which is a fail);
  * `robots_allows` answers None, never True, when it cannot tell;
  * the three ways urllib.robotparser fails OPEN against RFC 9309 (first match
    instead of longest, no wildcards, substring agent matching, and a blank line
    ending a group) are vetoed by the strict reading. Each is a case where
    robotparser alone would have let us into a section the site put off limits;
  * a path is judged as a normalising server would serve it as well as as
    written (dot segments resolved, and the leniencies nginx, IIS and servlet
    containers add), while the URL that is sent stays as the site wrote it.
    One test drives that through a whole lookup;
  * robots.txt is asked for AS robots.txt (fix list D1): an HTML answer that
    carries a captcha widget is a human check however long the site's theme
    makes it, never a file with no rules in it. One test drives that through a
    whole lookup too.
"""
from __future__ import annotations

import hashlib
import re
import urllib.request

import httpx
import pytest

from cam.services.retrieval.fetcher import PoliteFetcher
from cam.services.retrieval.robots import (
    ROBOTS_ABSENT, ROBOTS_FOUND, ROBOTS_REFUSED, ROBOTS_UNAVAILABLE, RobotsResult, read_robots,
    robots_allows, robots_url)

UA = "CAM-Retrieval/1.0 (+retrieval-desk@pellinore-bank.example)"
TOKEN = "CAM-Retrieval"
SITE = "https://www.vasquez-ostrom.com"
ROBOTS = SITE + "/robots.txt"


class Recorder:
    def __init__(self, respond):
        self.respond = respond
        self.sent: list[httpx.Request] = []

    def __call__(self, request):
        self.sent.append(request)
        return self.respond(request)


def fetcher_for(respond) -> tuple[PoliteFetcher, Recorder]:
    recorder = Recorder(respond)
    fetcher = PoliteFetcher(user_agent=UA, transport=httpx.MockTransport(recorder),
                            sleep=lambda s: None, clock=lambda: 0.0)
    return fetcher, recorder


def serving(status: int, body: str | bytes = "", content_type: str = "text/plain", **headers):
    def respond(_request):
        h = {"content-type": content_type, **{k.replace("_", "-"): v for k, v in headers.items()}}
        return httpx.Response(status, headers=h,
                              content=body.encode("utf-8") if isinstance(body, str) else body)
    return respond


def found(text: str, origin: str = SITE) -> RobotsResult:
    return RobotsResult(url=origin + "/robots.txt", status=ROBOTS_FOUND, text=text,
                        sha256=hashlib.sha256(text.encode()).hexdigest(),
                        fetched_at="2026-10-27T09:00:00Z")


@pytest.mark.parametrize("site_url, expected", [
    ("https://www.vasquez-ostrom.com/investors/annual-report-2025.pdf",
     "https://www.vasquez-ostrom.com/robots.txt"),
    ("http://ir.vasquez-ostrom.com:8443/a?b=c#d", "http://ir.vasquez-ostrom.com:8443/robots.txt"),
    ("https://WWW.Vasquez-Ostrom.com:443/", "https://www.vasquez-ostrom.com/robots.txt"),
    # no scheme is no origin: guessing one would read "mailto:ir@host" as host
    ("www.vasquez-ostrom.com/investors", ""),
    ("mailto:ir@vasquez-ostrom.com", ""),
    ("ftp://www.vasquez-ostrom.com/", ""),
    ("", ""),
])
def test_where_the_robots_file_lives(site_url, expected):
    assert robots_url(site_url) == expected


def test_a_served_file_is_found_and_read_through_the_polite_fetcher(monkeypatch):
    def no_urllib(*args, **kwargs):
        raise AssertionError("urllib fetched robots.txt for itself")
    monkeypatch.setattr(urllib.request, "urlopen", no_urllib)
    text = "User-agent: *\nDisallow: /private/\n"
    fetcher, recorder = fetcher_for(serving(200, text))

    result = read_robots(fetcher, SITE + "/investors/ar-2025.pdf")

    assert result.status == ROBOTS_FOUND
    assert result.url == ROBOTS and result.text == text
    assert result.sha256 == hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", result.fetched_at)
    assert result.barrier == ""
    assert fetcher.requests == [("GET", ROBOTS)]
    assert recorder.sent[0].headers["user-agent"] == UA
    assert robots_allows(result, TOKEN, SITE + "/investors/ar-2025.pdf") is True
    assert robots_allows(result, TOKEN, SITE + "/private/board-minutes.pdf") is False


def test_a_file_served_as_octet_stream_is_still_read():
    fetcher, _ = fetcher_for(serving(200, b"User-agent: *\nDisallow: /ir/\n",
                                     content_type="application/octet-stream"))
    result = read_robots(fetcher, SITE)
    assert result.status == ROBOTS_FOUND
    assert robots_allows(result, TOKEN, SITE + "/ir/ar.pdf") is False


@pytest.mark.parametrize("status", [404, 410])
def test_no_file_is_absent_and_absent_allows(status):
    fetcher, _ = fetcher_for(serving(status, "Not Found"))
    result = read_robots(fetcher, SITE)
    assert result.status == ROBOTS_ABSENT
    assert (result.text, result.sha256) == ("", "")
    assert robots_allows(result, TOKEN, SITE + "/investors/ar.pdf") is True


@pytest.mark.parametrize("respond, barrier", [
    (serving(401, "Unauthorized", www_authenticate="Basic"), "login"),
    (serving(403, "Forbidden"), "blocked"),
    (serving(429, "Too Many Requests", retry_after="60"), "rate_limited"),
    (serving(200, "<html><div class='g-recaptcha'></div></html>", "text/html"), "human_check"),
    (serving(302, location="/login"), "login"),
], ids=["401", "403", "429", "captcha", "redirect to login"])
def test_a_site_that_declines_machines_is_refused_and_refused_allows_nothing(respond, barrier):
    fetcher, recorder = fetcher_for(respond)
    result = read_robots(fetcher, SITE)
    assert result.status == ROBOTS_REFUSED
    assert result.barrier == barrier
    assert robots_allows(result, TOKEN, SITE + "/investors/ar.pdf") is False
    # and the barrier holds for the rest of the lookup: the host is not asked again
    assert len(recorder.sent) == 1
    assert "www.vasquez-ostrom.com" in fetcher.barred_hosts


F5_ASM_BLOCK = ("<html><head><title>Request Rejected</title></head><body>The requested URL "
                "was rejected. Please consult with your administrator.<br><br>Your support ID "
                "is: 4183621470988837129<br><br><a href='javascript:history.back();'>[Go Back]"
                "</a></body></html>")


@pytest.mark.parametrize("content_type", ["text/html", "text/plain"])
def test_a_firewall_block_page_served_200_at_robots_txt_is_refused_not_read_as_rules(content_type):
    """F5's ASM serves its block page with 200. Read as robots.txt, a page with
    no rules in it allowed everything (fix list F2)."""
    fetcher, recorder = fetcher_for(serving(200, F5_ASM_BLOCK, content_type))
    result = read_robots(fetcher, SITE + "/investors/")
    assert (result.status, result.barrier) == (ROBOTS_REFUSED, "blocked")
    assert robots_allows(result, TOKEN, SITE + "/investors/") is False
    assert len(recorder.sent) == 1 and "www.vasquez-ostrom.com" in fetcher.barred_hosts


@pytest.mark.parametrize("respond", [
    serving(500, "oops"), serving(502, "bad gateway"), serving(503, "down"),
], ids=["500", "502", "503"])
def test_a_server_error_is_unavailable_and_unavailable_is_unknown(respond):
    fetcher, _ = fetcher_for(respond)
    result = read_robots(fetcher, SITE)
    assert result.status == ROBOTS_UNAVAILABLE
    assert robots_allows(result, TOKEN, SITE + "/investors/ar.pdf") is None


def test_a_network_failure_is_unavailable():
    def fail(request):
        raise httpx.ConnectError("no route")
    fetcher, _ = fetcher_for(fail)
    result = read_robots(fetcher, SITE)
    assert result.status == ROBOTS_UNAVAILABLE
    assert robots_allows(result, TOKEN, SITE + "/") is None


def test_a_refused_site_url_is_unavailable_and_nothing_is_sent():
    fetcher, recorder = fetcher_for(serving(200, "User-agent: *\nAllow: /\n"))
    result = read_robots(fetcher, "http://169.254.169.254/latest/")
    assert result.status == ROBOTS_UNAVAILABLE
    assert recorder.sent == []
    assert robots_allows(result, TOKEN, "http://169.254.169.254/latest/") is None


def test_a_site_url_with_no_origin_is_unavailable():
    fetcher, recorder = fetcher_for(serving(200, ""))
    result = read_robots(fetcher, "mailto:ir@vasquez-ostrom.com")
    assert result.status == ROBOTS_UNAVAILABLE and recorder.sent == []


def test_a_binary_body_is_unavailable_not_parsed():
    fetcher, _ = fetcher_for(serving(200, b"\x1f\x8b\x08\x00\x00\x00binary",
                                     content_type="application/octet-stream"))
    result = read_robots(fetcher, SITE)
    assert result.status == ROBOTS_UNAVAILABLE
    assert robots_allows(result, TOKEN, SITE + "/") is None


def test_a_redirected_file_answers_for_the_origin_that_was_asked():
    def respond(request):
        if request.url.host == "vasquez-ostrom.com":
            return httpx.Response(301, headers={"location": ROBOTS})
        return httpx.Response(200, headers={"content-type": "text/plain"},
                              content=b"User-agent: *\nDisallow: /ir/\n")
    fetcher, _ = fetcher_for(respond)
    result = read_robots(fetcher, "https://vasquez-ostrom.com/ir/")
    assert result.status == ROBOTS_FOUND
    assert result.url == "https://vasquez-ostrom.com/robots.txt"
    assert "redirected" in result.detail
    assert robots_allows(result, TOKEN, "https://vasquez-ostrom.com/ir/ar.pdf") is False


def test_an_oversized_file_is_cut_at_the_rfc_floor():
    text = "User-agent: *\nDisallow: /ir/\n" + "# padding\n" * 60_000
    fetcher, _ = fetcher_for(serving(200, text))
    result = read_robots(fetcher, SITE)
    assert len(result.text) == 500 * 1024
    assert result.sha256 == hashlib.sha256(result.text.encode("utf-8")).hexdigest()


def test_a_reading_speaks_only_for_its_own_origin():
    result = found("User-agent: *\nAllow: /\n")
    assert robots_allows(result, TOKEN, SITE + "/ir/ar.pdf") is True
    assert robots_allows(result, TOKEN, "https://cdn.vasquez-ostrom.com/ar.pdf") is None
    assert robots_allows(result, TOKEN, "http://www.vasquez-ostrom.com/ir/ar.pdf") is None
    assert robots_allows(result, TOKEN, "https://www.vasquez-ostrom.com:8443/ar.pdf") is None
    absent = RobotsResult(url=ROBOTS, status=ROBOTS_ABSENT, text="", sha256="", fetched_at="")
    assert robots_allows(absent, TOKEN, "https://other-site.example/ar.pdf") is None



@pytest.mark.parametrize("asked, hop", [
    ("https://www.M\u00fcnchener-R\u00fcck.example/ir/", "https://www.xn--mnchener-rck-dlbj.example/"),
    ("https://ir.vasquez-ostrom\u3002com/", "https://ir.vasquez-ostrom.com/"),
    ("https://ir.vasquez-ostrom.com/", "https://ir.vasquez-ostrom\uff0ecom/"),
])
def test_a_reading_answers_for_the_host_the_fetcher_contacts(asked, hop):
    """The engine's screen sees each hop as httpx sends it (fetcher `get`,
    screen=). A reading keyed to the spelling a page used called that same
    host another origin, so the screen would read every international company
    site as unknown."""
    fetcher, recorder = fetcher_for(serving(200, "User-agent: *\nDisallow: /private/\n"))
    result = read_robots(fetcher, asked)
    # what a receipt stores is the URL that was fetched
    assert result.url == f"https://{recorder.sent[0].url.raw_host.decode()}/robots.txt"
    assert robots_allows(result, TOKEN, hop + "ar.pdf") is True
    assert robots_allows(result, TOKEN, hop + "private/x.pdf") is False


@pytest.mark.parametrize("status", ["", "pending", "FOUND", None])
def test_an_unknown_status_is_unknown(status):
    result = RobotsResult(url=ROBOTS, status=status, text="User-agent: *\nAllow: /\n",
                          sha256="", fetched_at="")
    assert robots_allows(result, TOKEN, SITE + "/") is None


@pytest.mark.parametrize("token", ["", "   ", "*", None])
def test_no_agent_token_is_unknown(token):
    assert robots_allows(found("User-agent: *\nAllow: /\n"), token, SITE + "/") is None


def test_an_empty_or_rule_free_file_allows():
    assert robots_allows(found(""), TOKEN, SITE + "/ir/") is True
    assert robots_allows(found("Sitemap: https://www.vasquez-ostrom.com/sitemap.xml\n"),
                         TOKEN, SITE + "/ir/") is True
    # a soft-404 page served at /robots.txt has no rules in it
    assert robots_allows(found("<html><body>Page not found</body></html>"), TOKEN, SITE + "/ir/") is True


@pytest.mark.parametrize("text, path, expected", [
    ("User-agent: *\nDisallow: /\n", "/investors/ar.pdf", False),
    ("User-agent: *\nDisallow:\n", "/investors/ar.pdf", True),
    ("User-agent: *\nDisallow: /investors/\n", "/investors/ar.pdf", False),
    ("User-agent: *\nDisallow: /investors/\n", "/investor-news", True),
    ("User-agent: *\nDisallow: /investors\n", "/investors-relations/ar.pdf", False),
    ("User-agent: *\nDisallow: /search\n", "/search?q=annual+report", False),
    ("User-agent: *\nDisallow: /*?session=\n", "/ir/ar.pdf?session=1", False),
    ("User-agent: *\nDisallow: /ir/*.pdf$\n", "/ir/ar.pdf", False),
    ("User-agent: *\nDisallow: /ir/*.pdf$\n", "/ir/ar.pdf?download=1", True),
    ("User-agent: *\nDisallow: /investors/annual report.pdf\n", "/investors/annual%20report.pdf", False),
    ("User-agent: *\nDisallow: /%7Eir/\n", "/~ir/ar.pdf", False),
    ("User-agent: *\nDisallow: /投资者/\n", "/%E6%8A%95%E8%B5%84%E8%80%85/ar.pdf", False),
    ("# Disallow: /\nUser-agent: *  # everyone\nDisallow: /ir/ # reports\n", "/ir/ar.pdf", False),
    ("User-agent: *\nDisallow: /\nAllow: /investors/\n", "/investors/ar.pdf", True),
    ("User-agent: *\nAllow: /investors/annual-reports/\nDisallow: /investors/\n",
     "/investors/annual-reports/2025.pdf", True),
    ("User-agent: *\nAllow: /investors/annual-reports/\nDisallow: /investors/\n",
     "/investors/presentations/q4.pdf", False),
])
def test_rules(text, path, expected):
    assert robots_allows(found(text), TOKEN, SITE + path) is expected


def test_our_own_group_takes_precedence_over_the_catch_all():
    opened = "User-agent: *\nDisallow: /\n\nUser-agent: CAM-Retrieval\nAllow: /\n"
    closed = "User-agent: *\nAllow: /\n\nUser-agent: cam-retrieval\nDisallow: /investors/\n"
    assert robots_allows(found(opened), TOKEN, SITE + "/investors/ar.pdf") is True
    assert robots_allows(found(closed), TOKEN, SITE + "/investors/ar.pdf") is False
    # and the token comes out of a full User-Agent string
    assert robots_allows(found(closed), UA, SITE + "/investors/ar.pdf") is False


def test_a_rule_before_any_user_agent_belongs_to_no_group():
    assert robots_allows(found("Disallow: /\nUser-agent: *\nAllow: /\n"), TOKEN, SITE + "/ir/") is True


def test_groups_for_one_agent_are_merged():
    text = ("User-agent: CAM-Retrieval\nDisallow: /investors/\n\n"
            "User-agent: Otherbot\nDisallow: /\n\n"
            "User-agent: CAM-Retrieval\nDisallow: /reports/\n")
    result = found(text)
    assert robots_allows(result, TOKEN, SITE + "/investors/ar.pdf") is False
    assert robots_allows(result, TOKEN, SITE + "/reports/ar.pdf") is False
    assert robots_allows(result, TOKEN, SITE + "/about") is True


# The cases where urllib.robotparser alone answers True and RFC 9309 answers
# False. Every one is the section a site placed off limits being treated as open.
ROBOTPARSER_FAILS_OPEN = {
    "first match instead of longest": ("User-agent: *\nAllow: /\nDisallow: /investors/\n",
                                       "/investors/annual-report-2025.pdf"),
    "no wildcard support": ("User-agent: *\nDisallow: /*.pdf$\n", "/files/annual-report-2025.pdf"),
    "substring agent matching": ("User-agent: a\nAllow: /\n\nUser-agent: *\nDisallow: /\n",
                                 "/investors/"),
    "a blank line ends a group early": ("User-agent: *\n\nDisallow: /investors/\n",
                                        "/investors/ar.pdf"),
}


@pytest.mark.parametrize("text, path", ROBOTPARSER_FAILS_OPEN.values(), ids=ROBOTPARSER_FAILS_OPEN.keys())
def test_where_robotparser_fails_open_the_strict_reading_vetoes_it(text, path):
    from urllib.robotparser import RobotFileParser
    parser = RobotFileParser()
    parser.parse(text.splitlines())
    assert parser.can_fetch(TOKEN, SITE + path) is True, "robotparser has changed; revisit the veto"
    assert robots_allows(found(text), TOKEN, SITE + path) is False


def test_a_whitelist_written_disallow_first_opens_what_it_names():
    # robotparser's first match fails CLOSED here: the site has opened its
    # investor section to machines and robotparser, fed the file as written,
    # reads it as shut. robots.txt is re-read on every visit, so a reviewer
    # could never clear this site if that reading stood.
    from urllib.robotparser import RobotFileParser
    text = "User-agent: *\nDisallow: /\nAllow: /investors/\n"
    parser = RobotFileParser()
    parser.parse(text.splitlines())
    assert parser.can_fetch(TOKEN, SITE + "/investors/ar.pdf") is False
    assert robots_allows(found(text), TOKEN, SITE + "/investors/ar.pdf") is True
    assert robots_allows(found(text), TOKEN, SITE + "/careers/") is False


def test_a_group_for_another_agent_whose_name_is_inside_ours_does_not_capture_us():
    # RFC 9309 matches the product token exactly. A group for "cam" is some
    # other crawler's; the catch-all is ours.
    text = "User-agent: cam\nDisallow: /\n\nUser-agent: *\nAllow: /\n"
    assert robots_allows(found(text), TOKEN, SITE + "/investors/") is True
    text = "User-agent: cam\nAllow: /\n\nUser-agent: *\nDisallow: /investors/\n"
    assert robots_allows(found(text), TOKEN, SITE + "/investors/") is False


def test_two_readings_that_disagree_are_unknown():
    # RFC 9309 keeps "%2F" encoded, so "/a%2Fb" is not the path "/a/b";
    # robotparser decodes it and says it is. One file, two answers: cannot tell.
    assert robots_allows(found("User-agent: *\nDisallow: /a%2Fb\n"), TOKEN, SITE + "/a/b/ar.pdf") is None


# ------------------------------------------- what the re-verification found
# Round three (fix list B1, B4). Every test that pins a fix was seen failing
# before it; the ones that pin what must KEEP holding are marked so.

# Cloudflare's JavaScript-detection sensor, on the origin's own 404 page.
_CF_SENSOR = ("<script>(function(){var a=document.createElement('script');a.nonce='';"
              "a.src='{path}main.js';document.getElementsByTagName('head')[0].appendChild(a);"
              "})();</script>")


@pytest.mark.parametrize("path", [
    "/cdn-cgi/challenge-platform/h/b/scripts/jsd/e0c90b6a3ed1/",
    "/cdn-cgi/challenge-platform/scripts/jsd/",
], ids=["current /h/b/ path", "older path"])
def test_a_missing_robots_txt_on_a_cloudflare_site_is_absent_not_a_challenge(path):
    """B1. A Cloudflare site with no robots.txt answers 404 with its own error
    page, and Cloudflare puts the sensor on that page as on every other. Read
    as a challenge, the reading was `refused` and the engine stopped the
    entity on a barrier nobody had put up."""
    missing = ("<!doctype html><html><head><title>Page not found</title></head><body>"
               "<h1>Page not found</h1><p>The page you asked for does not exist.</p>"
               + _CF_SENSOR.replace("{path}", path) + "</body></html>")
    fetcher, _ = fetcher_for(serving(404, missing, "text/html; charset=utf-8"))
    result = read_robots(fetcher, SITE)
    assert (result.status, result.barrier) == (ROBOTS_ABSENT, "")
    assert robots_allows(result, TOKEN, SITE + "/investors/ar.pdf") is True
    assert fetcher.barred_hosts == {}


PRIVATE_SHUT = "User-agent: *\nDisallow: /private/\nAllow: /\n"


@pytest.mark.parametrize("path", [
    "/investors/%2e%2e/private/annual-report-2025.pdf",
    "/investors/%2E%2E/private/annual-report-2025.pdf",
    "/investors/.%2e/private/ar.pdf",
    "/investors/%2e./private/ar.pdf",
    "/investors/2025/%2e%2e/%2e%2e/private/ar.pdf",
    "/investors/%2e/%2e%2e/private/ar.pdf",
    "/%2e%2e/private/ar.pdf",
    "/investors/../private/ar.pdf",
    "/investors/%2e%2e/%70rivate/ar.pdf",
], ids=["%2e%2e", "%2E%2E", ".%2e", "%2e.", "two levels up", "%2e then %2e%2e",
        "above the root", "a literal .. handed over as written", "an escaped letter too"])
def test_dot_segments_are_resolved_before_matching(path):
    """B4. robots.txt was matched against the path as written. A server that
    normalises (nginx, IIS) decodes %2e and resolves the dot segments before
    it serves, so /investors/%2e%2e/private/x is /private/x on the wire's far
    side, and the Disallow that shuts /private/ never matched it."""
    assert robots_allows(found(PRIVATE_SHUT), TOKEN, SITE + path) is False


def test_a_dotted_path_out_of_a_whitelisted_section_is_not_in_it():
    """B4, a site that opens only its investor section: the path as written
    starts /investors/, the path served does not."""
    text = "User-agent: *\nDisallow: /\nAllow: /investors/\n"
    assert robots_allows(found(text), TOKEN, SITE + "/investors/%2e%2e/private/ar.pdf") is False
    assert robots_allows(found(text), TOKEN, SITE + "/investors/ar.pdf") is True


@pytest.mark.parametrize("path", [
    "/investors/..%2Fprivate/ar.pdf",
    "/investors/..%2fprivate/ar.pdf",
    "//private/ar.pdf",
    "/investors/..//private/ar.pdf",
    "/investors/..%5Cprivate/ar.pdf",
    "/investors/..;/private/ar.pdf",
], ids=["%2F", "%2f", "a doubled slash", "dots then a doubled slash", "%5C", "..;"])
def test_what_a_more_lenient_server_would_serve_is_judged_too(path):
    """B4, the same gap one step further. nginx decodes every escape, slashes
    included, and merges runs of slashes before it resolves dot segments; IIS
    reads a backslash as a slash; Tomcat drops a ";parameter" from a segment,
    so "..;" is "..". Each reading is judged, and any one of them off limits is
    off limits: unclear means no."""
    assert robots_allows(found(PRIVATE_SHUT), TOKEN, SITE + path) is False


@pytest.mark.parametrize("path, expected", [
    ("/investors/2025/%2e%2e/2024/ar.pdf", True),
    ("/investors/./ar.pdf", True),
    ("/investors/ar.pdf?next=/../private/", True),
    ("/investors/ar.pdf?from=%2e%2e/private/", True),
    ("/private/%2e%2e/investors/ar.pdf", False),
], ids=["resolves inside the open section", "a single dot", "dots in the query",
        "escaped dots in the query", "written inside the shut section"])
def test_normalising_the_path_closes_nothing_it_should_not_and_opens_nothing(path, expected):
    """MUST KEEP HOLDING (B4). A path that resolves inside the open section is
    open, and a query is not a path: only the path has segments. A path written
    inside the shut section stays shut although it resolves outside it, because
    the path as written is the one RFC 9309 itself matches."""
    assert robots_allows(found(PRIVATE_SHUT), TOKEN, SITE + path) is expected


def test_a_dotted_link_into_a_shut_section_is_never_sent_and_an_open_one_is_sent_as_written(
        tmp_path, monkeypatch):
    """B4 through the whole engine, the reviewer's repro. The report link
    climbs out of the investor section into /private/, which robots.txt shuts:
    it is refused before sending. A dotted link that stays inside the open
    section is fetched, and fetched AS WRITTEN: the check normalises a copy of
    the path, never the URL that goes out."""
    from tests.retrieval_harness import Harness, annual_report_pdf, html_page, outcome

    def lookup_with(report_url: str, where: str):
        (tmp_path / where).mkdir()
        h = Harness(tmp_path / where, monkeypatch)
        h.clear("DE")
        name, regno = "Kodierpfad Systeme AG", "HRB 545454"
        site = h.site("www.kodierpfad-ag.example", name, regno, robots=PRIVATE_SHUT).publish()
        h.web.serve(report_url, annual_report_pdf(name, regno), content_type="application/pdf")
        h.web.serve(site.page, html_page(f"{name} — Investors",
                                         f"{name} is registered under number {regno}.",
                                         links=[("/legal/terms-of-use", "Terms of use")]))
        h.searches["annual_report"] = [site.page, report_url]
        return h, h.lookup(legal_name=name, country="DE", registration_number=regno,
                           kinds=["annual_report"])

    root = "https://www.kodierpfad-ag.example"
    sneaky = root + "/investors/%2e%2e/private/annual-report-2025.pdf"
    h, lookup = lookup_with(sneaky, "shut")
    assert h.web.count(sneaky) == 0
    assert outcome(lookup, "annual_report")["reason_code"] == "robots_disallowed"
    assert h.receipts(lookup["id"]) == []

    inside = root + "/investors/2024/%2e%2e/annual-report-2025.pdf"
    h, lookup = lookup_with(inside, "open")
    assert outcome(lookup, "annual_report")["status"] == "retrieved"
    sent = [r for r in h.web.sent if r.url.path.endswith("annual-report-2025.pdf")]
    assert [r.url.raw_path for r in sent] == [b"/investors/2024/%2e%2e/annual-report-2025.pdf"]


# Round four (fix list D1). Every test that pins a fix was seen failing before
# it; the ones that pin what must KEEP holding are marked so.

_WIDGETS = {
    "reCAPTCHA": '<div class="g-recaptcha" data-sitekey="6LcXXXX"></div>',
    "hCaptcha": '<div class="h-captcha" data-sitekey="10000000-ffff-ffff-ffff-000000000001"></div>',
    "Turnstile": '<div class="cf-turnstile" data-sitekey="0x4AAAAAAAB"></div>',
}


def themed_captcha_wall(widget: str) -> str:
    """A site-wide captcha wall in the site's own theme, which a site puts in
    front of EVERY URL, robots.txt included, and answers with 200. Its
    navigation, footer and cookie notice carry it well past the length of a
    vendor's interstitial, and it has none of a vendor's markers."""
    nav = "".join(f'<li><a href="/{label.lower().split()[0]}/">{label}</a></li>' for label in (
        "Leistungen", "Kontraktlogistik für Industrie und Handel", "Seefracht und Luftfracht",
        "Zollabwicklung und Außenhandel", "Lagerlogistik mit Mehrwertdiensten",
        "Gefahrgutlogistik nach ADR", "Temperaturgeführte Transporte", "Schwerguttransporte",
        "Projektlogistik für Anlagenbau", "Referenzen", "Branchen", "Automobilindustrie",
        "Chemie und Pharma", "Maschinen- und Anlagenbau", "Konsumgüter und E-Commerce",
        "Investor Relations", "Finanzberichte", "Finanzkalender", "Hauptversammlung",
        "Aktie und Anleihe", "Corporate Governance", "Presse und Medien", "Karriere",
        "Ausbildung und duales Studium", "Standorte weltweit", "Kontakt und Anfahrt"))
    sites = "".join(f"<li>{city}, {street}</li>" for city, street in (
        ("Hamburg", "Kaiserkai 7"), ("Bremerhaven", "Am Containerterminal 12"),
        ("Duisburg", "Hafenstraße 40"), ("Mannheim", "Rheinkaistraße 3"),
        ("Rotterdam", "Waalhaven Zuidzijde 21"), ("Antwerpen", "Noorderlaan 118"),
        ("Gdańsk", "ulica Kontenerowa 9"), ("Wien", "Seitenhafenstraße 15")))
    return ("<!doctype html><html lang='de'><head><meta charset='utf-8'>"
            "<title>Sicherheitsabfrage | Vasquez Ostrom Logistik AG</title></head><body>"
            f"<header><nav><ul>{nav}</ul></nav></header><main><h1>Sicherheitsabfrage</h1>"
            "<p>Bitte bestätigen Sie die Sicherheitsabfrage, um fortzufahren.</p>"
            f"<form method='post' action='/freigabe'>{widget}<button>Weiter</button></form></main>"
            "<footer><p>Vasquez Ostrom Logistik AG · Kaiserkai 7 · 20457 Hamburg · "
            "Deutschland · Telefon +49 40 000 000 · info@vasquez-ostrom.example</p>"
            "<p>Sitz der Gesellschaft: Hamburg · Registergericht: Amtsgericht Hamburg HRB "
            "808080 · Vorstand: Dr. Lena Beispiel (Vorsitzende), Jan Muster · Vorsitzende des "
            "Aufsichtsrats: Prof. Dr. Ute Exempel</p><p>Unsere Standorte</p>"
            f"<ul>{sites}</ul><p>Aktuelles</p><ul>"
            "<li>27.10.2026 – Vasquez Ostrom eröffnet ein Gefahrgutlager mit 24.000 "
            "Palettenplätzen in Duisburg</li><li>14.09.2026 – Halbjahresfinanzbericht 2026: "
            "Umsatz und operatives Ergebnis über Vorjahr</li><li>02.07.2026 – Neue "
            "Direktverbindung im Schienengüterverkehr zwischen Hamburg und Wien</li>"
            "<li>18.06.2026 – Hauptversammlung beschließt Dividende von 1,10 Euro je Aktie</li>"
            "<li>30.04.2026 – Nachhaltigkeitsbericht 2025 mit geprüften Emissionsdaten "
            "veröffentlicht</li></ul><ul><li>Impressum</li><li>Datenschutz</li>"
            "<li>Nutzungsbedingungen</li><li>Barrierefreiheit</li><li>Cookie-Einstellungen</li>"
            "</ul></footer>"
            "<div class='cookie-notice'><p>Wir verwenden technisch notwendige Cookies, damit diese "
            "Website funktioniert, und mit Ihrer Einwilligung Cookies zu Statistikzwecken. Ihre "
            "Einwilligung können Sie jederzeit unter Cookie-Einstellungen widerrufen. Weitere "
            "Informationen zu den eingesetzten Diensten, zur Speicherdauer und zu Ihren Rechten "
            "finden Sie in unserer Datenschutzerklärung.</p><button>Alle akzeptieren</button>"
            "<button>Nur notwendige</button></div></body></html>")


def test_read_robots_tells_the_fetcher_it_asked_for_robots_txt():
    """D1. The fetcher weighs a captcha widget by what was asked for, so
    read_robots has to say: robots.txt, not a page to read."""
    fetcher, _ = fetcher_for(serving(200, "User-agent: *\nAllow: /\n"))
    asked: list[dict] = []
    real_get = fetcher.get

    def spy(url, **kwargs):
        asked.append(kwargs)
        return real_get(url, **kwargs)

    fetcher.get = spy
    read_robots(fetcher, SITE + "/investors/")
    assert [kwargs.get("expect") for kwargs in asked] == ["robots"]


@pytest.mark.parametrize("widget", _WIDGETS.values(), ids=_WIDGETS.keys())
def test_a_captcha_wall_in_the_sites_theme_at_robots_txt_is_refused_not_read_as_rules(widget):
    """D1, the reviewer's q2 in one request. The wall answers robots.txt with
    200. Under B2 alone it was longer than an interstitial, so it was read as a
    robots.txt with no rules in it, which allows everything. It is a human
    check, the host is barred, and nothing is allowed."""
    from cam.services.retrieval import fetcher as fetcher_module

    wall = themed_captcha_wall(widget)
    assert len(fetcher_module._visible_text(wall.lower())) > fetcher_module.INTERSTITIAL_TEXT_CHARS
    fetcher, recorder = fetcher_for(serving(200, wall, "text/html; charset=utf-8"))
    result = read_robots(fetcher, SITE + "/investors/")
    assert (result.status, result.barrier) == (ROBOTS_REFUSED, "human_check")
    assert robots_allows(result, TOKEN, SITE + "/investors/") is False
    assert len(recorder.sent) == 1 and "www.vasquez-ostrom.com" in fetcher.barred_hosts


def test_a_plain_text_robots_txt_that_names_a_captcha_is_still_read_as_rules():
    """MUST KEEP HOLDING (D1). Only an HTML answer is inspected. A robots.txt
    is free to mention the captcha on its contact form."""
    text = ("User-agent: *\n# the contact form is behind a g-recaptcha / h-captcha check\n"
            "Disallow: /kontakt/\n")
    fetcher, _ = fetcher_for(serving(200, text))
    result = read_robots(fetcher, SITE + "/investors/")
    assert (result.status, result.barrier) == (ROBOTS_FOUND, "")
    assert robots_allows(result, TOKEN, SITE + "/investors/ar.pdf") is True
    assert robots_allows(result, TOKEN, SITE + "/kontakt/") is False


def test_a_sitewide_captcha_wall_answering_robots_txt_stops_the_entity_after_one_request(
        tmp_path, monkeypatch):
    """D1 through the whole engine, the reviewer's q2. The wall answers every
    URL with 200, robots.txt included. Under B2 alone robots.txt read as no
    rules, the tool went on to the investor page, and took the entity's proof
    from the wall's footer. Now the lookup stops at robots.txt: one request to
    the site, and a barrier."""
    from tests.retrieval_harness import Harness, outcome

    h = Harness(tmp_path, monkeypatch)
    h.clear("DE")
    name, regno, host = "Vasquez Ostrom Logistik AG", "HRB 808080", "www.vasquez-ostrom.example"
    site = h.site(host, name, regno).publish()
    wall = themed_captcha_wall(_WIDGETS["reCAPTCHA"])
    for url in (f"{site.root}/robots.txt", site.page, site.terms_url, site.report):
        h.web.serve(url, wall)
    h.searches["annual_report"] = [site.page, site.report]
    lookup = h.lookup(legal_name=name, country="DE", registration_number=regno,
                      kinds=["annual_report"])
    assert [str(r.url) for r in h.web.sent if r.url.host == host] == [f"{site.root}/robots.txt"]
    assert lookup["status"] == "blocked"
    assert outcome(lookup, "annual_report")["reason_code"] == "barrier_human_check"


def test_a_robots_txt_redirected_to_a_home_page_with_a_signup_captcha_is_refused_by_ruling():
    """ACCEPTED BY RULING, NOT FIXED (round-four R4-5). robots.txt 301s to the
    home page, whose newsletter signup carries a captcha: it reads as a human
    check, like the wall above, because it is the same answer to the same
    request — a long themed page with a widget, reached by a redirect from
    robots.txt — and reading either as "no rules" is the fail-open the strict
    reading stops. Pinned so that changing it is a decision, not a drift."""
    from cam.services.retrieval import fetcher as fetcher_module

    home = themed_captcha_wall(_WIDGETS["reCAPTCHA"]).replace(
        "<h1>Sicherheitsabfrage</h1>", "<h1>Willkommen</h1>").replace(
        "action='/freigabe'", "action='/newsletter/anmelden'")
    assert len(fetcher_module._visible_text(home.lower())) > fetcher_module.INTERSTITIAL_TEXT_CHARS

    def respond(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(301, headers={"location": SITE + "/"})
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"},
                              content=home.encode("utf-8"))
    fetcher, recorder = fetcher_for(respond)
    result = read_robots(fetcher, SITE + "/investors/")
    assert (result.status, result.barrier) == (ROBOTS_REFUSED, "human_check")
    assert [r.url.path for r in recorder.sent] == ["/robots.txt", "/"]
