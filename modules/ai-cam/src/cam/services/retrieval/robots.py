"""The site's notice to automated tools, read through the polite fetcher, and
whether it keeps the investor section open to machines (spec §4, check 2).

READ THROUGH THE FETCHER, NEVER BY THE PARSER. `urllib.robotparser` can fetch
robots.txt for itself (`set_url` + `read`), and that request would go out on
urllib's own client: a Python User-Agent, its own redirect handling, cookies,
no barrier detection, no politeness interval, no receipt. So the text is
fetched by `PoliteFetcher` and only ever handed to the parser as lines.

WHAT A READING CAN BE, and what each means for the gate:

    found        the file was served; the rules decide.
    absent       404 / 410. The site gives no instruction, so nothing is off
                 limits (RFC 9309 §2.3.1.3).
    refused      401 / 403, or any barrier on the way to the file. The site
                 declines machines outright: nothing is allowed.
    unavailable  5xx, the network, a refused URL, a body that is not text. The
                 instruction exists or does not, and we cannot tell which: the
                 answer is unknown, and unknown is a fail (§4).

The contract maps 429 to a barrier like any other, so a rate-limited robots.txt
reads as `refused`. RFC 9309 would call it unavailable. Both close the gate; the
contract's reading also keeps the barrier visible to the engine, which stops
the entity on it.

ASKED FOR AS robots.txt (`expect="robots"`), never as a page to read. A site-wide
captcha wall in the site's own theme answers every URL with 200, this one
included, and is longer than any vendor's interstitial. Read the way a page is
read, its widget guarded "a form on a readable page", the file had no rules in
it, and no rules allows everything: the tool went on to the investor page and
took the entity's proof from the wall's footer. Asked for robots.txt, an HTML
answer with a captcha on it is a human check, so the reading is `refused`.

ITS KNOWN COST, ACCEPTED BY RULING (round-four R4-5, not fixed): a robots.txt
that redirects to the site's home page, where a newsletter signup carries a
captcha, reads as that human check too, and the entity stops at a barrier on a
site that put none up. It is not told apart because it cannot be: the wall
above, reached by the same redirect, is the same answer — a long HTML page in
the site's theme with a widget on it — and reading either as "no rules" is the
fail-open the strict reading exists to stop. So it fails closed: the entity
goes to an analyst and the site to a reviewer.

WHY urllib.robotparser DOES THE MATCHING BUT NOT THE CHOOSING. It predates
RFC 9309, and fed a whole file it parts company with the standard in four ways
that all fail OPEN:

  * the FIRST matching rule wins, not the longest, so "Allow: /" followed by
    "Disallow: /investors/" allows the investor section — the very case check
    2 exists to catch;
  * it has no wildcards, so "Disallow: /*.pdf$" disallows nothing;
  * a group applies when any of its agent names is a SUBSTRING of ours, so a
    group for a crawler called "a" captures every agent with an "a" in it;
  * a blank line inside a group ends it, and the rules after it are dropped.

The first one also fails CLOSED: "Disallow: /" then "Allow: /investors/" is a
site deliberately opening its investor section, which robotparser reads as
shut. robots.txt is re-read on every visit (§8), so a reviewer's verdict could
never clear that site, and a reading that is wrong in the safe direction is
still wrong.

So the standard decides WHICH rules apply and in WHAT ORDER: the group naming
our product token exactly, merged, else the `*` groups, with blank lines
ignored. Those rules alone are handed to robotparser longest first, which makes
its first match the RFC's longest match, and robotparser does the matching. A
strict RFC 9309 matcher reads the same rules alongside it, and where the two
disagree the answer is None: two readings of one file that differ is a file we
cannot read with confidence. Where the rules that apply use wildcards, the strict
reading decides alone, because robotparser has nothing to say about `*` or `$`.

THE PATH IS JUDGED AS THE SERVER WILL SERVE IT, as well as as written. Matched
as written alone, /investors/%2e%2e/private/x got past "Disallow: /private/":
the server decodes the %2e, resolves the dot segments and serves /private/x.
Each reading of the path (`_path_readings`) is judged, and any one off limits is
off limits. Only the check normalises; the URL sent is the one the site wrote.

`robots_allows` answers None, never True, whenever it cannot tell: an unknown
status, a URL on another origin than the file it was given, an empty agent, or
two readings of the file that disagree.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from .fetcher import EXPECT_ROBOTS, Barrier, FetchError, PoliteFetcher, product_token

ROBOTS_FOUND, ROBOTS_ABSENT, ROBOTS_REFUSED, ROBOTS_UNAVAILABLE = (
    "found", "absent", "refused", "unavailable")
ROBOTS_STATUSES = (ROBOTS_FOUND, ROBOTS_ABSENT, ROBOTS_REFUSED, ROBOTS_UNAVAILABLE)

# RFC 9309 §2.5: a crawler must parse at least the first 500 KiB. Kept to that
# so the text a receipt stores is the text that was actually judged.
MAX_ROBOTS_CHARS = 500 * 1024

_DEFAULT_PORTS = {"http": 80, "https": 443}
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


@dataclass
class RobotsResult:
    """One reading of a site's robots.txt, as a permission receipt stores it.

    `sha256` is of `text` as stored, so a receipt can be checked against itself
    later; it is "" when nothing was read. `barrier` names the barrier kind
    when the reading met one: the engine stops the entity on a barrier, and
    without this the robots check would surface it only as a disallow."""
    url: str
    status: str
    text: str
    sha256: str
    fetched_at: str
    detail: str = ""
    barrier: str = ""


def _now() -> str:
    # The platform's timestamp format (cam.common.db.iso), without pulling the
    # database layer into a module that has no business with it.
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _origin(url: str) -> tuple[str, str, int | None] | None:
    # Read as httpx reads it, because httpx sends the request: host lower-cased,
    # the IDNA full stops (U+3002, U+FF0E, U+FF61) folded to ".", an
    # international name IDNA-encoded. Read with urlsplit, a page's spelling of
    # a host and the host the fetcher contacts were two origins, so a reading
    # of the one said nothing of the other. The engine's screen is shown each
    # hop as httpx sends it, and would have read every international company
    # site as unknown.
    #
    # No guessing at a scheme: "mailto:ir@acme.com" with https:// in front of
    # it parses as a host of acme.com, and a reading for the wrong origin is
    # worse than none.
    try:
        parsed = httpx.URL(url)
        host = parsed.raw_host.decode("ascii").lower().rstrip(".")
        port = parsed.port
    except Exception:       # httpx.InvalidURL, and a host IDNA cannot encode
        return None
    scheme = parsed.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not host:
        return None
    return scheme, host, port or _DEFAULT_PORTS[scheme]


def robots_url(site_url: str) -> str:
    """Where the robots.txt governing `site_url` lives: the root of its own
    scheme, host and port. "" when `site_url` has no usable origin."""
    origin = _origin(site_url or "")
    if origin is None:
        return ""
    scheme, host, port = origin
    netloc = f"[{host}]" if ":" in host else host
    if port != _DEFAULT_PORTS[scheme]:
        netloc += f":{port}"
    return f"{scheme}://{netloc}/robots.txt"


def read_robots(fetcher: PoliteFetcher, site_url: str) -> RobotsResult:
    """Fetch the robots.txt that governs `site_url`, through `fetcher`.

    Pass the URL about to be fetched, not the site's home page: robots.txt is
    per scheme, host and port, and the reading only answers for that origin.
    Never raises; every outcome is a status."""
    url = robots_url(site_url)
    if not url:
        return RobotsResult(url="", status=ROBOTS_UNAVAILABLE, text="", sha256="",
                            fetched_at=_now(), detail="the site URL has no http(s) origin")
    try:
        fetched = fetcher.get(url, headers={"Accept": "text/plain, */*;q=0.1"},
                              expect=EXPECT_ROBOTS)
    except Barrier as barrier:
        return RobotsResult(url=url, status=ROBOTS_REFUSED, text="", sha256="", fetched_at=_now(),
                            detail=str(barrier), barrier=barrier.kind)
    except FetchError as error:
        status = ROBOTS_ABSENT if error.kind == "not_found" else ROBOTS_UNAVAILABLE
        return RobotsResult(url=url, status=status, text="", sha256="", fetched_at=_now(),
                            detail=str(error))

    content = fetched.content
    if b"\x00" in content[:MAX_ROBOTS_CHARS]:
        return RobotsResult(url=url, status=ROBOTS_UNAVAILABLE, text="", sha256="", fetched_at=_now(),
                            detail=f"the file at {fetched.final_url} is not text")
    # RFC 9309 §2.3: the file is UTF-8. Decoded as such whatever the header
    # claims, with undecodable bytes kept visible as U+FFFD.
    text = content.decode("utf-8-sig", "replace")[:MAX_ROBOTS_CHARS]
    detail = f"redirected to {fetched.final_url}" if fetched.redirects else ""
    return RobotsResult(url=url, status=ROBOTS_FOUND, text=text,
                        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                        fetched_at=_now(), detail=detail)


def robots_allows(result: RobotsResult, agent_token: str, url: str) -> bool | None:
    """Whether `result` lets `agent_token` fetch `url`: True, False, or None
    when it cannot tell. None is a fail at the gate, never a pass."""
    token = product_token(agent_token or "")
    if not token or token == "*":
        return None
    governed, target = _origin(result.url or ""), _origin(url or "")
    if governed is None or target is None or governed != target:
        # A robots.txt speaks for its own origin only. Another host's file, or
        # the same host over the other scheme, says nothing about this URL.
        return None
    if result.status == ROBOTS_ABSENT:
        return True
    if result.status == ROBOTS_REFUSED:
        return False
    if result.status != ROBOTS_FOUND:
        return None

    rules = _applicable_rules(result.text, token)
    if not rules:
        return True
    wildcards = any("*" in rule or "$" in rule for _, rule in rules)
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    verdicts: list[bool | None] = []
    for path in _path_readings(url):
        strict = _longest_match_allows(rules, path)
        if wildcards:
            verdicts.append(strict)
            continue
        try:
            second = _robotparser_allows(rules, token, origin + path)
        except Exception:
            verdicts.append(None)
            continue
        verdicts.append(strict if second is strict else None)
    # Any reading off limits is off limits: the site meant to shut that path,
    # and which reading its server takes is not ours to choose.
    if False in verdicts:
        return False
    return None if None in verdicts else True


def _robotparser_allows(rules: list[tuple[bool, str]], token: str, url: str) -> bool:
    """urllib.robotparser's answer over the rules the standard selected, given
    longest first (Allow ahead of Disallow on a tie) so that its first match is
    the RFC's longest match. Rule paths are handed over decoded, because
    robotparser encodes them itself and would turn "%7E" into "%257E"."""
    ordered = sorted(rules, key=lambda rule: (-len(_normalise(rule[1])), not rule[0]))
    lines = ["User-agent: *"] + [f"{'Allow' if allow else 'Disallow'}: {unquote(path)}"
                                 for allow, path in ordered]
    parser = RobotFileParser()
    parser.parse(lines)
    return bool(parser.can_fetch(token, url.split("#", 1)[0]))


def _groups(text: str) -> list[tuple[list[str], list[tuple[bool, str]]]]:
    """robots.txt as (agents, rules) groups. A group is one or more user-agent
    lines followed by rules, ended only by the next user-agent line that comes
    after a rule: blank lines and unknown keys such as Sitemap or Crawl-delay
    do not end it (RFC 9309 §2.1)."""
    groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
    agents: list[str] = []
    rules: list[tuple[bool, str]] = []
    in_rules = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        key = key.lower().replace(" ", "-")
        if key in ("user-agent", "useragent"):
            if in_rules:
                groups.append((agents, rules))
                agents, rules, in_rules = [], [], False
            agents.append(value.split("/")[0].strip().lower())
        elif key in ("allow", "disallow"):
            if not agents:
                continue   # a rule before any user-agent line belongs to no group
            in_rules = True
            if value:      # an empty rule is no rule; "Disallow:" allows everything
                rules.append((key == "allow", value))
    if agents:
        groups.append((agents, rules))
    return groups


def _normalise(value: str) -> str:
    """Percent-encoding made comparable (RFC 9309 §2.2.2): non-ASCII encoded,
    escapes of unreserved characters decoded, every other escape upper-cased.
    `*` and `$` survive, as rule patterns need them."""
    encoded = quote(value, safe="!#$%&'()*+,/:;=?@[]~")
    return re.sub(r"%([0-9A-Fa-f]{2})",
                  lambda m: chr(int(m.group(1), 16)) if chr(int(m.group(1), 16)) in _UNRESERVED
                  else "%" + m.group(1).upper(), encoded)


def _pattern(rule: str) -> re.Pattern:
    anchored = rule.endswith("$")
    body = rule[:-1] if anchored else rule
    regex = ".*".join(re.escape(piece) for piece in body.split("*"))
    return re.compile(regex + ("\\Z" if anchored else ""), re.DOTALL)


def _applicable_rules(text: str, token: str) -> list[tuple[bool, str]]:
    """The rules RFC 9309 applies to `token`: those of every group naming the
    product token exactly (case-insensitively), merged; else those of every `*`
    group; else none."""
    groups = _groups(text)
    name = token.lower()
    chosen = [rules for agents, rules in groups if name in agents]
    if not chosen:
        chosen = [rules for agents, rules in groups if "*" in agents]
    return [rule for group in chosen for rule in group]


def _path_of(url: str) -> str:
    """The path and query as written, made comparable (RFC 9309 §2.2.2)."""
    parts = urlsplit(url)
    return _normalise((parts.path or "/") + (f"?{parts.query}" if parts.query else ""))


def _path_readings(url: str) -> list[str]:
    """Every path a server may take `url` to name, each judged against the
    rules. FOR THE CHECK ONLY: the URL that is sent is never rewritten, because
    a request for something other than the link the site published is a
    request nobody vouched for.

    Matched as written alone, /investors/%2e%2e/private/x slipped past a
    Disallow of /private/. A server that normalises (nginx, IIS) decodes the
    %2e and resolves the dot segments before it serves, and serves /private/x.
    So the path is read three ways, and any one of them off limits is off
    limits:

      as written     RFC 9309's own reading, so a rule naming a dotted path
                     still matches it;
      as resolved    escapes of unreserved characters decoded (%2e is ".") and
                     dot segments removed (RFC 3986 §5.2.4): what any
                     normalising server serves;
      as a lenient   also %2F and %5C read as "/", runs of slashes merged and
      server reads   ";parameters" dropped from segments, then dot segments
                     removed. nginx decodes every escape and merges slashes
                     before it resolves dots, IIS takes a backslash for a slash,
                     and a servlet container reads "..;" as "..".

    The query is not a path and is left alone in all three."""
    parts = urlsplit(url)
    query = f"?{_normalise(parts.query)}" if parts.query else ""
    written = _normalise(parts.path or "/")
    lenient = re.sub(r"%(?:2F|5C)", "/", written)
    lenient = re.sub(r";[^/]*", "", lenient)
    lenient = re.sub(r"/{2,}", "/", lenient)
    readings = (written, _remove_dot_segments(written), _remove_dot_segments(lenient))
    return list(dict.fromkeys(path + query for path in readings))


def _remove_dot_segments(path: str) -> str:
    """RFC 3986 §5.2.4 for an absolute path, segment by segment. `path` has its
    unreserved escapes already decoded, so "%2e" arrives here as ".".

    A stack of segments rather than the RFC's loop over the remaining string,
    which copies what is left at every step: the link is a page's, and a
    megabyte of "/a" must not cost a million copies of a megabyte. Gives the
    RFC's answer exactly, trailing slash included ("/a/b/.." is "/a/")."""
    segments = path[1:].split("/") if path.startswith("/") else path.split("/")
    output: list[str] = []
    last = len(segments) - 1
    for i, segment in enumerate(segments):
        if segment == ".":
            if i == last:
                output.append("")
        elif segment == "..":
            if output:
                output.pop()
            if i == last:
                output.append("")
        else:
            output.append(segment)
    return "/" + "/".join(output)


def _longest_match_allows(rules: list[tuple[bool, str]], path: str) -> bool:
    """RFC 9309 §2.2.2: the LONGEST matching rule wins, Allow on a tie, and a
    path no rule matches is allowed."""
    best_length, best_allow = -1, True
    for allow, rule in rules:
        normalised = _normalise(rule)
        if not _pattern(normalised).match(path):
            continue
        length = len(normalised)
        if length > best_length or (length == best_length and allow):
            best_length, best_allow = length, allow
    return best_allow


def _rfc9309_allows(text: str, token: str, url: str) -> bool:
    """The strict reading on its own: RFC 9309 group selection and matching."""
    return _longest_match_allows(_applicable_rules(text, token), _path_of(url))
