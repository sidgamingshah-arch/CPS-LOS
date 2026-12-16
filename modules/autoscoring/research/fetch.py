"""Fetch and snapshot.

Two jobs, both load-bearing.

SNAPSHOTTING solves link rot. A rating defended two years later needs the page as
it read on the assessment date, not a 404. So the HTML and extracted text are
stored with a content hash, and the passage the assessment relies on points at the
snapshot rather than at the live web.

URL POLICY is the security half. The URL comes from a search provider's response,
which is to say from outside — so fetching it naively is a server-side request
forgery primitive: `http://127.0.0.1:8765/api/...` would make the workbench attack
itself, and `http://169.254.169.254/` is the cloud metadata endpoint. Only https,
only public addresses, no redirects to anything that fails the same checks.
"""
import hashlib
import ipaddress
import re
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from .tiers import host_of, is_blocked

MAX_BYTES = 2 << 20            # 2 MiB of HTML is already an outlier
MAX_REDIRECTS = 3
USER_AGENT = "CreditWorkbench/1.0 (+research; contact your administrator)"


class FetchError(Exception):
    def __init__(self, reason: str, url: str = ""):
        self.reason = reason
        self.url = url
        super().__init__(reason)


@dataclass(frozen=True)
class Snapshot:
    url: str
    final_url: str
    host: str
    http_status: int
    title: str
    text: str
    html: str
    content_hash: str
    fetched_at: str
    published_at: Optional[str] = None

    @property
    def bytes_len(self) -> int:
        return len(self.html.encode("utf-8", "replace"))


class UrlPolicy:
    """What this pipeline is allowed to fetch."""

    ALLOWED_SCHEMES = frozenset({"https"})

    def __init__(self, resolver=None, allow_http: bool = False):
        # Injectable so the tests can exercise the private-address rules without
        # touching DNS.
        self._resolve = resolver or self._default_resolver
        self.allow_http = allow_http

    @staticmethod
    def _default_resolver(host: str) -> List[str]:
        infos = socket.getaddrinfo(host, None)
        return sorted({info[4][0] for info in infos})

    def check(self, url: str) -> str:
        parts = urlsplit(url)
        scheme = (parts.scheme or "").casefold()
        allowed = set(self.ALLOWED_SCHEMES) | ({"http"} if self.allow_http else set())
        if scheme not in allowed:
            raise FetchError("scheme %r is not fetchable (https only)" % scheme, url)
        host = host_of(url)
        if not host:
            raise FetchError("no host in URL", url)
        if parts.username or parts.password:
            raise FetchError("credentials in URL are refused", url)
        if is_blocked(url):
            raise FetchError("publisher %s is blocklisted" % host, url)
        if host in ("localhost",) or host.endswith(".localhost") or \
                host.endswith(".internal") or host.endswith(".local"):
            raise FetchError("host %s is internal" % host, url)

        try:
            addresses = self._resolve(host)
        except OSError as exc:
            raise FetchError("cannot resolve %s: %s" % (host, exc), url)
        if not addresses:
            raise FetchError("%s resolves to nothing" % host, url)
        for address in addresses:
            try:
                ip = ipaddress.ip_address(address)
            except ValueError:
                raise FetchError("unparseable address %r for %s" % (address, host), url)
            if not ip.is_global or ip.is_multicast or ip.is_reserved:
                raise FetchError(
                    "%s resolves to the non-public address %s — refusing, because "
                    "this would let a search result point the fetcher at internal "
                    "infrastructure" % (host, address), url)
        return host


class _Extractor(HTMLParser):
    """Text and title out of HTML, without a parser dependency."""

    SKIP = {"script", "style", "noscript", "template", "svg", "head"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: List[str] = []
        self.parts: List[str] = []
        self.meta_date: Optional[str] = None

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip_depth += 1
        if tag == "title":
            self._in_title = True
        if tag == "meta":
            values = dict(attrs)
            key = (values.get("property") or values.get("name") or "").casefold()
            if key in ("article:published_time", "publish-date", "date",
                       "dc.date", "pubdate") and values.get("content"):
                self.meta_date = self.meta_date or values["content"]

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip_depth:
            self._skip_depth -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data)
        elif not self._skip_depth:
            text = data.strip()
            if text:
                self.parts.append(text)


def extract(html: str) -> Tuple[str, str, Optional[str]]:
    parser = _Extractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception:                       # malformed markup is normal on the web
        pass
    title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip()
    text = re.sub(r"\s+", " ", " ".join(parser.parts)).strip()
    return title, text, parser.meta_date


class Fetcher:
    def fetch(self, url: str, now: str) -> Snapshot:
        raise NotImplementedError


class ScriptedFetcher(Fetcher):
    """Replays fixture pages, so the pipeline runs offline.

    Still runs the URL policy: a fixture URL pointing at a private address should
    fail the same way a real one would, or the tests would not be testing the gate.
    """

    def __init__(self, pages: Mapping[str, Mapping[str, object]],
                 policy: Optional[UrlPolicy] = None):
        self._pages = dict(pages)
        self.policy = policy
        self.calls: List[str] = []

    def fetch(self, url: str, now: str) -> Snapshot:
        if self.policy:
            self.policy.check(url)
        self.calls.append(url)
        page = self._pages.get(url)
        if page is None:
            raise FetchError("no scripted page for %s" % url, url)
        if page.get("error"):
            raise FetchError(str(page["error"]), url)
        html = str(page.get("html", ""))
        title, text, meta_date = extract(html)
        return Snapshot(
            url=url, final_url=str(page.get("final_url", url)), host=host_of(url),
            http_status=int(page.get("status", 200)),
            title=str(page.get("title") or title), text=text, html=html,
            content_hash="sha256:" + hashlib.sha256(
                html.encode("utf-8", "replace")).hexdigest()[:32],
            fetched_at=now,
            published_at=str(page["published_at"]) if page.get("published_at")
            else meta_date)


class HttpFetcher(Fetcher):
    """Real fetcher. Redirects are followed manually so each hop is re-checked."""

    def __init__(self, policy: Optional[UrlPolicy] = None, timeout: int = 20):
        self.policy = policy or UrlPolicy()
        self.timeout = timeout

    def fetch(self, url: str, now: str) -> Snapshot:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            self.policy.check(current)
            request = urllib.request.Request(
                current, headers={"User-Agent": USER_AGENT,
                                  "Accept": "text/html,application/xhtml+xml"})
            opener = urllib.request.build_opener(_NoRedirect)
            try:
                response = opener.open(request, timeout=self.timeout)
            except urllib.error.HTTPError as exc:
                if exc.code in (301, 302, 303, 307, 308):
                    location = exc.headers.get("Location")
                    if not location:
                        raise FetchError("redirect without a location", current)
                    current = urllib.parse.urljoin(current, location)
                    continue
                raise FetchError("HTTP %d" % exc.code, current)
            except (urllib.error.URLError, OSError) as exc:
                raise FetchError("transport: %s" % exc, current)

            with response:
                content_type = (response.headers.get("Content-Type") or "").casefold()
                if "html" not in content_type and "text" not in content_type:
                    raise FetchError("content-type %r is not a page" % content_type,
                                     current)
                body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise FetchError("page exceeds %d bytes" % MAX_BYTES, current)
            html = body.decode("utf-8", "replace")
            title, text, meta_date = extract(html)
            return Snapshot(
                url=url, final_url=current, host=host_of(current),
                http_status=response.status, title=title, text=text, html=html,
                content_hash="sha256:" + hashlib.sha256(body).hexdigest()[:32],
                fetched_at=now, published_at=meta_date)
        raise FetchError("too many redirects", url)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                          # handled above, so each hop is checked
