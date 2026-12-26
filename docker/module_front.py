#!/usr/bin/env python3
"""
The health-gated module front (week U5 lane a, docs/MODULE-HA.md).

A built-in module run active / passive (two copies of one image on ONE store, the second in the single-writer
guard's standby mode) is reached by its callers through this front, at the address they already use
(http://autoscoring:8093, http://finextract:8091, http://aicam:8092):

  python module_front.py --listen 0.0.0.0:8093 --module autoscoring \\
      --backend http://autoscoring-a:8093 --backend http://autoscoring-b:8093 \\
      --health-path /api/health --health-host autoscoring --health-json status=ok --status-file /tmp/front.status

The rules:
  * Every request goes to the ONE selected backend, and only while it is healthy (rise / fall hysteresis on a probe
    every --interval seconds). The selection is sticky; when the selected backend turns unhealthy the first healthy
    backend in list order is selected. Never round-robin, never a retry (not even of a GET).
  * Fail closed on two: when two backends both answered their LATEST probe (judged on the latest probe, never on the
    hysteresis, so a legitimate handover is not mistaken for it), nothing is forwarded (503
    MODULE_TWO_INSTANCES_SERVING). With the guard a standby never listens, so two answering means the copies do not
    share one store under one lock.
    The refusal is latched: once two have answered, it holds until all but one of them have failed `fall` probes in
    a row (one failed probe never lifts it), and the one left is then selected.
  * Refusals are one JSON sentence: 503 MODULE_UNAVAILABLE (with Retry-After), 503 MODULE_TWO_INSTANCES_SERVING,
    503 MODULE_FRONT_BUSY, 502 MODULE_CONNECTION_LOST, 504 MODULE_TIMEOUT, 501 MODULE_FRONT_UPGRADE_NOT_SUPPORTED,
    400 MODULE_FRONT_BAD_REQUEST, 408 MODULE_FRONT_BODY_TOO_SLOW.
  * --max-connections counts relayed requests only. A refused request is answered outside that count, after its body
    is drained to at most DRAIN_LIMIT bytes and DRAIN_SECONDS in total, then the connection is closed. A relayed body
    must keep up a minimum rate (--body-min-rate bytes a second after --body-grace seconds): one that falls behind is
    cut and the caller is answered 408 (never re-sent). The invariant, enforced in one place (the relay's `finally`):
    once the instance has a request's headers, a body not sent to its end is RESET (SO_LINGER 0), whatever ended it,
    so the instance's read fails and it never keeps a short body; a FIN only after a complete body. A new early-end
    path needs no abort of its own. A body is read one receive at a time, each receive's timeout the time its bound
    leaves.
  * Headers are relayed verbatim (Host, X-Actor, X-CPS-Roles, Authorization included) except the hop-by-hop set; the
    forwarding headers (Forwarded, X-Forwarded-*, X-Real-IP) are stripped and none is added, because a module may
    decide trust by the peer address. Bodies stream both ways; a 3xx is relayed, never followed.
  * The front answers no path of its own and logs no request (an X-Actor value is a person's identifier). Its state
    goes to --status-file (helix.module-front-status/1) and one stderr line per state change; `--probe-status <file>`
    exits 0 only while the state is SERVING.
  * It connects only to its configured backends: an internal relay on the module's own network, not an egress path.

Connect timeout 2 s, read timeout 300 s (the longest caller's: the gateway's module routes), so the front never cuts a
call its caller still waits for. The connection to the instance carries TCP keepalive (--upstream-keepalive seconds
idle, then a probe a second, three unanswered or one reset ends it): when a copy dies and the one packet that would
end the connection (an unretransmitted reset, say) never arrives, the next probe meets a host that no longer holds
the connection and is reset, so the caller is answered 502 MODULE_CONNECTION_LOST within seconds instead of waiting
out the read timeout. A live instance's host answers the probes, so a long call is never cut. Standard library only.
"""
import argparse
import http.client
import http.server
import json
import os
import re
import signal
import socket
import socketserver
import struct
import sys
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

EX_CONFIG = 78
STATUS_CONTRACT = "helix.module-front-status/1"
HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "trailers",
              "transfer-encoding", "upgrade", "expect"}
FORWARDING = {"forwarded", "x-real-ip"}
CHUNK = 64 * 1024
DRAIN_LIMIT = 1 << 20      # a refused request's body is read at most this far, for at most DRAIN_SECONDS in total
DRAIN_SECONDS = 2.0
DIGITS = re.compile(rb"[0-9]{1,18}")
HEX = re.compile(rb"[0-9A-Fa-f]{1,15}")


class ClientGone(Exception):
    """The caller closed its connection while its request body was being read."""


class BodyTooSlow(Exception):
    """A relayed request body fell behind the front's minimum rate."""


class DrainOver(Exception):
    """A refused request's drain reached its total deadline."""


class DrainDeadline:
    """The drain's bound: DRAIN_SECONDS in total, whatever the body sends."""

    def __init__(self, seconds):
        self.at = time.monotonic() + seconds

    def left(self, got):
        return self.at - time.monotonic()

    def error(self):
        return DrainOver()


class MinRate:
    """A relayed body's bound: by any moment, at least `rate` bytes a second must have arrived after `grace` seconds;
    a receive never waits longer than `idle` (the client's idle timeout)."""

    def __init__(self, rate, grace, idle):
        self.start, self.rate, self.grace, self.idle = time.monotonic(), rate, grace, idle

    def left(self, got):
        return min(self.idle, self.start + self.grace + got / self.rate - time.monotonic())

    def error(self):
        return BodyTooSlow()


class BodyInput:
    """The request body, read one receive at a time.

    BufferedReader.read(n) and readline() keep receiving until they hold their bytes, so a socket timeout set before
    them bounds one receive, not the call. Here every receive is one peek (bytes already buffered, else at most ONE
    receive) with the socket's timeout set to the time the bound leaves, and only buffered bytes are then consumed, so
    bytes past the body stay in the reader for the next request on the connection."""

    def __init__(self, rfile, sock, bound):
        self.rfile, self.sock, self.bound = rfile, sock, bound
        self.got = 0

    def _peek(self):
        left = self.bound.left(self.got)
        if left <= 0:
            raise self.bound.error()
        self.sock.settimeout(left)
        try:
            return self.rfile.peek(1)
        except socket.timeout:
            raise self.bound.error() from None

    def read1(self, n):
        data = self._peek()
        if not data:
            return b""
        part = self.rfile.read(min(n, len(data)))
        self.got += len(part)
        return part

    def readline(self, limit):
        """One line of at most `limit` bytes. A stream that ends before the line does is a caller gone (ClientGone),
        never a short line: a cut chunk-size line ("5", no line end) is never read as a size."""
        out = b""
        while len(out) < limit:
            data = self._peek()
            if not data:
                raise ClientGone()
            i = data.find(b"\n", 0, limit - len(out))
            take = i + 1 if i >= 0 else min(len(data), limit - len(out))
            out += self.rfile.read(take)
            self.got += take
            if i >= 0:
                return out
        return out


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def config_invalid(why):
    print(f"MODULE_FRONT_CONFIG_INVALID: {why}; the front was not started", file=sys.stderr, flush=True)
    return EX_CONFIG


class Backend:
    def __init__(self, url, host, port):
        self.url, self.host, self.port = url, host, port
        self.healthy = False
        self.latest = False
        self.consecutive = 0          # >0 passes in a row, <0 failures in a row
        self.last_change = None


class Front:
    def __init__(self, a, backends):
        self.a = a
        self.module = a.module
        self.backends = backends
        self.selected = None
        self.state = "NONE"
        self.since = now_iso()
        self.lock = threading.Lock()
        self.active = 0
        self.health_json = a.health_json
        self.round_at = None          # monotonic time of the last completed health round

    # ------------------------------------------------------------------ health
    def probe_one(self, b):
        conn = http.client.HTTPConnection(b.host, b.port, timeout=self.a.connect_timeout)
        try:
            conn.putrequest("GET", self.a.health_path, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", self.a.health_host)
            conn.putheader("Connection", "close")
            conn.endheaders()
            r = conn.getresponse()
            body = r.read(1024 * 1024)
            if not 200 <= r.status < 300:
                return False
            if not self.health_json:
                return True
            doc = json.loads(body.decode("utf-8"))
            return isinstance(doc, dict) and all(k in doc and str(doc[k]) == v for k, v in self.health_json)
        except (OSError, http.client.HTTPException, ValueError, UnicodeDecodeError):
            return False
        finally:
            conn.close()

    def round(self):
        results = {}
        threads = [threading.Thread(target=lambda b=b: results.__setitem__(b.url, self.probe_one(b)), daemon=True)
                   for b in self.backends]
        for t in threads:
            t.start()
        # One deadline for the whole round: a backend that dribbles bytes or a name lookup that hangs counts as a
        # failed probe, and the round still completes (the probe thread is a daemon and is abandoned).
        deadline = time.monotonic() + self.a.connect_timeout + max(self.a.interval, 1.0) + 2.0
        for t in threads:
            t.join(max(0.0, deadline - time.monotonic()))
        results = dict(results)
        with self.lock:
            for b in self.backends:
                ok = results.get(b.url, False)
                b.latest = ok
                b.consecutive = (max(0, b.consecutive) + 1) if ok else (min(0, b.consecutive) - 1)
                if not b.healthy and ok and b.consecutive >= self.a.rise:
                    b.healthy, b.last_change = True, now_iso()
                elif b.healthy and not ok and -b.consecutive >= self.a.fall:
                    b.healthy, b.last_change = False, now_iso()
            serving = [b for b in self.backends if b.latest]
            # Two answering is latched: the refusal holds until all but one backend have failed `fall` probes in a
            # row, so one failed probe (a pause, a busy host) never opens a window of writes to the other store.
            standing = [b for b in self.backends if -b.consecutive < self.a.fall]
            if len(serving) >= 2 or (self.state == "TWO_SERVING" and len(standing) >= 2):
                new_state, new_sel = "TWO_SERVING", None
            elif self.state == "TWO_SERVING":
                left = standing[0] if standing else None
                new_sel = left if left is not None and left.healthy else None
                new_state = "SERVING" if new_sel is not None else "NONE"
            else:
                cur = self.selected
                if cur is not None and cur.healthy:
                    new_sel = cur
                else:
                    new_sel = (next((b for b in self.backends if b.healthy and b.latest), None)
                               or next((b for b in self.backends if b.healthy), None))
                new_state = "SERVING" if new_sel is not None else "NONE"
            changed = new_state != self.state or new_sel is not self.selected
            self.state, self.selected = new_state, new_sel
            self.round_at = time.monotonic()
            if changed:
                self.since = now_iso()
            snapshot = self.status_doc()
        if changed:
            if new_state == "SERVING":
                line = f"MODULE_FRONT_SELECTED {new_sel.url}"
            elif new_state == "TWO_SERVING":
                line = (f"MODULE_FRONT_TWO_SERVING {', '.join(b.url for b in serving)}: two instances of "
                        f"{self.module} answer at once; nothing is forwarded")
            else:
                line = f"MODULE_FRONT_NONE: no instance of {self.module} is healthy"
            print(line, file=sys.stderr, flush=True)
        self.write_status(snapshot)

    def status_doc(self):
        return {"contract": STATUS_CONTRACT, "module": self.module, "state": self.state, "since": self.since,
                "selected": self.selected.url if self.selected else None, "updatedAt": now_iso(),
                "updatedAtEpoch": time.time(), "interval": self.a.interval,
                "backends": [{"url": b.url, "healthy": b.healthy, "latestProbePassed": b.latest,
                              "consecutive": b.consecutive, "lastChange": b.last_change} for b in self.backends]}

    def write_status(self, doc):
        path = self.a.status_file
        if not path:
            return
        tmp = f"{path}.{os.getpid()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=1)
            os.replace(tmp, path)
        except OSError as e:
            print(f"module_front: cannot write {path}: {e}", file=sys.stderr, flush=True)

    def health_loop(self):
        while True:
            t0 = time.monotonic()
            try:
                self.round()
            except Exception as e:  # noqa: BLE001 - the loop must never die
                print(f"module_front: health round failed: {e}", file=sys.stderr, flush=True)
            time.sleep(max(0.05, self.a.interval - (time.monotonic() - t0)))

    def target(self):
        """(backend, None) or (None, (status, code, message, extra headers))."""
        with self.lock:
            if self.state == "TWO_SERVING":
                return None, (503, "MODULE_TWO_INSTANCES_SERVING",
                              f"Two instances of {self.module} answer at once, so they are not sharing one store "
                              "under one lock; nothing is forwarded until one of them stops.", {})
            b = self.selected
            stale = self.round_at is None or time.monotonic() - self.round_at > max(10.0, 5 * self.a.interval)
            if b is None or not b.healthy or stale:
                return None, (503, "MODULE_UNAVAILABLE",
                              f"No instance of {self.module} is serving its store right now; retry shortly.",
                              {"Retry-After": "5"})
            return b, None


def keepalive(sock, idle):
    """TCP keepalive on the connection to the instance: `idle` seconds without traffic, then a probe a second, the
    connection ended after three unanswered (a reset ends it at once). The probes are the hosts' own; the instance's
    application never sees them."""
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, value in (("TCP_KEEPIDLE", max(1, int(round(idle)))), ("TCP_KEEPINTVL", 1), ("TCP_KEEPCNT", 3)):
            if hasattr(socket, name):
                sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)
    except OSError:
        pass


def abort_upstream(up):
    """End the instance's request with a reset, never a FIN: a FIN lets an instance reading Content-Length bytes take
    the bytes so far as a short body and keep them; a reset (SO_LINGER 0) makes its read fail, so it applies nothing."""
    if up.sock is not None:
        try:
            up.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        except OSError:
            pass
    up.close()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "module-front"
    front = None  # set at start

    def log_message(self, *args):   # no request is ever logged
        pass

    def log_error(self, *args):
        pass

    def handle(self):
        # A caller that resets while its request line or headers are read (an idle keep-alive connection included,
        # or a TCP health check that closes with RST) is gone: nothing to answer, nothing relayed, nothing printed.
        # Only ConnectionError: an upstream error is caught where it happens, so none is swallowed here.
        try:
            super().handle()
        except ConnectionError:
            self.close_connection = True

    # ------------------------------------------------------------------ helpers
    def refuse(self, status, code, message, extra=None):
        body = json.dumps({"code": code, "message": message}).encode("utf-8")
        self.close_connection = True
        try:
            self.send_response_only(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            self.wfile.flush()
        except OSError:
            pass

    def body_reader(self, bound):
        """A generator over the request body as it arrives, or None when there is none. Every receive is under
        `bound` (BodyInput).

        The framing is read strictly, so that the front and the instance can never disagree on where the request ends:
        a header value carrying a line break (an obs-fold), more than one Content-Length, a Content-Length that is not
        plain digits, a Transfer-Encoding other than exactly "chunked", or a chunk size that is not plain hex is a
        ValueError (400 MODULE_FRONT_BAD_REQUEST), never forwarded."""
        for _k, v in self.headers.items():
            if "\r" in v or "\n" in v:
                raise ValueError("a folded header value")
        tes = self.headers.get_all("Transfer-Encoding") or []
        cls = self.headers.get_all("Content-Length") or []
        if len(cls) > 1:
            raise ValueError("more than one Content-Length")
        if tes and [t.strip().lower() for t in ",".join(tes).split(",")] != ["chunked"]:
            raise ValueError("a Transfer-Encoding other than chunked")
        src = BodyInput(self.rfile, self.connection, bound)
        self.body_input = src       # drain() re-bounds this one reader: the relay may already have read from it
        if tes:
            def size_of(line):
                if not line:
                    raise ClientGone()
                raw = line.split(b";", 1)[0].strip()
                if not HEX.fullmatch(raw):
                    raise ValueError("a chunk size that is not plain hex")
                return int(raw, 16)
            # The first chunk size is read before anything is sent to the instance, so a malformed first chunk never
            # opens an upstream request. A later malformed chunk resets the upstream request before its body ended
            # (the front re-chunks, so the instance's read fails; never a second request).
            first = size_of(src.readline(65537))

            def chunks():
                pending = first
                while True:
                    size = pending if pending is not None else size_of(src.readline(65537))
                    pending = None
                    if size == 0:
                        while True:     # trailers, then the blank line
                            t = src.readline(65537)
                            if t in (b"\r\n", b"\n", b""):
                                return
                    left = size
                    while left:
                        part = src.read1(min(CHUNK, left))
                        if not part:
                            raise ClientGone()
                        left -= len(part)
                        yield part
                    src.readline(3)
            return "chunked", chunks()
        if cls:
            if not DIGITS.fullmatch(cls[0].strip().encode("latin-1", "replace")):
                raise ValueError("a Content-Length that is not plain digits")
            n = int(cls[0].strip())

            def fixed():
                left = n
                while left:
                    part = src.read1(min(CHUNK, left))
                    if not part:
                        raise ClientGone()
                    left -= len(part)
                    yield part
            return n, fixed()
        return None, None

    def drain(self, body=None):
        """Read a refused request's body so the client sees the answer rather than a reset, but bounded in total
        (DRAIN_LIMIT bytes, DRAIN_SECONDS from the start of the drain): a slow or endless body never holds the
        thread. The connection is closed after it.

        `body` is the relay's own body iterator when the relay already opened it (a refused or timed-out connect):
        it is drained from where the relay left it (a chunked body's first size line is already consumed), with its
        reader's bound replaced by the drain's; a fresh reader would read the first chunk's data as a size line."""
        try:
            if body is None:
                _, it = self.body_reader(DrainDeadline(DRAIN_SECONDS))
            else:
                self.body_input.bound = DrainDeadline(DRAIN_SECONDS)
                it = body
            if it is not None:
                got = 0
                for part in it:
                    got += len(part)
                    if got >= DRAIN_LIMIT:
                        break
        except (OSError, ValueError, ClientGone, DrainOver):
            pass

    def too_slow(self, f, sent):
        what = ("the front reset its request to the instance before the body ended, so the instance applied none of it"
                if sent else "nothing was sent to the instance")
        return self.refuse(408, "MODULE_FRONT_BODY_TOO_SLOW",
                           f"The request body to {f.module} arrived slower than {f.a.body_min_rate:g} bytes a second; "
                           f"{what}, and it is not retried.")

    def _relay(self):
        # Only a relayed request counts against --max-connections: every refusal (501, 503, BUSY itself, and the
        # 502 / 504 of a failed connect) drains and answers outside the count.
        f = Handler.front
        if self.headers.get("Upgrade") is not None:
            self.drain()
            return self.refuse(501, "MODULE_FRONT_UPGRADE_NOT_SUPPORTED",
                               f"The front of {f.module} relays plain HTTP requests only; a protocol upgrade is not "
                               "supported.")
        b, refusal = f.target()
        if b is None:
            self.drain()
            return self.refuse(refusal[0], refusal[1], refusal[2], refusal[3])
        with f.lock:
            over = f.active >= f.a.max_connections
            if not over:
                f.active += 1
        if over:
            self.drain()
            return self.refuse(503, "MODULE_FRONT_BUSY",
                               f"The front of {f.module} is at its connection limit; retry shortly.",
                               {"Retry-After": "1"})
        held = [True]

        def release():
            if held[0]:
                held[0] = False
                with f.lock:
                    f.active -= 1
        try:
            return self._relay_counted(f, b, release)
        finally:
            release()

    def _relay_counted(self, f, b, release):
        conn_tokens = set()
        for v in self.headers.get_all("Connection") or []:
            conn_tokens.update(t.strip().lower() for t in v.split(",") if t.strip())
        try:
            framing, body = self.body_reader(MinRate(f.a.body_min_rate, f.a.body_grace, f.a.read_timeout))
        except (ClientGone, OSError):     # before the connect only the caller's socket is read: the caller is gone
            self.close_connection = True
            return
        except BodyTooSlow:
            return self.too_slow(f, sent=False)
        except ValueError:
            return self.refuse(400, "MODULE_FRONT_BAD_REQUEST",
                               f"The request to {f.module} has a malformed body framing; it was not forwarded.")
        up = http.client.HTTPConnection(b.host, b.port, timeout=f.a.connect_timeout)
        started = done = False      # set before the try: a failed connect reaches the finally too
        try:
            try:
                up.connect()
            except socket.timeout:
                release()
                self.drain(body)
                return self.refuse(504, "MODULE_TIMEOUT",
                                   f"The instance of {f.module} did not accept the connection in time; nothing was "
                                   "sent to it.")
            except OSError:
                release()
                self.drain(body)
                return self.refuse(502, "MODULE_CONNECTION_LOST",
                                   f"The instance of {f.module} refused the connection; the request was not sent and "
                                   "is not retried.")
            up.sock.settimeout(f.a.read_timeout)
            keepalive(up.sock, f.a.upstream_keepalive)
            try:
                up.putrequest(self.command, self.path, skip_host=True, skip_accept_encoding=True)
                for k, v in self.headers.items():
                    lk = k.lower()
                    lk2 = lk.replace("_", "-")
                    if (lk in HOP_BY_HOP or lk in conn_tokens or lk2 in FORWARDING or lk2.startswith("x-forwarded-")):
                        continue
                    if framing == "chunked" and lk == "content-length":
                        continue
                    up.putheader(k, v)
                if framing == "chunked":
                    up.putheader("Transfer-Encoding", "chunked")
                up.endheaders()
                started = True
                if body is not None:
                    for part in body:
                        if framing == "chunked":
                            up.send(b"%x\r\n" % len(part) + part + b"\r\n")
                        else:
                            up.send(part)
                    if framing == "chunked":
                        up.send(b"0\r\n\r\n")
                done = True     # the whole body (a request with none is done at once) reached the instance
                self.connection.settimeout(f.a.read_timeout)   # the body is in: back to the client's idle timeout
                resp = up.getresponse()
            # The three paths below end the instance's request after its headers were sent and before its body
            # ended: each resets it (`abort_upstream`), never a FIN.
            except ClientGone:
                abort_upstream(up)
                self.close_connection = True
                return
            except BodyTooSlow:
                abort_upstream(up)
                return self.too_slow(f, sent=True)
            except ValueError:
                abort_upstream(up)
                return self.refuse(400, "MODULE_FRONT_BAD_REQUEST",
                                   f"The request to {f.module} has a malformed body framing; the instance received an "
                                   "incomplete request, which the front reset, and it is not re-sent.")
            except ConnectionError:
                return self.refuse(502, "MODULE_CONNECTION_LOST",
                                   f"The instance of {f.module} closed the connection before it answered; the request "
                                   "is not retried and may or may not have been applied.")
            except socket.timeout:
                return self.refuse(504, "MODULE_TIMEOUT",
                                   f"The instance of {f.module} sent no answer within {f.a.read_timeout:g} s; the "
                                   "request is not retried and may or may not have been applied.")
            except (OSError, http.client.HTTPException):
                return self.refuse(502, "MODULE_CONNECTION_LOST",
                                   f"The instance of {f.module} closed the connection before it answered; the request "
                                   "is not retried and may or may not have been applied.")
            self._send_response(resp)
        finally:
            # The invariant: once the headers were sent, a body not sent to its end is reset here, whatever ended
            # it (a caller reset or gone, too slow, a bad later chunk, the instance not reading, any exception); a
            # FIN only after a complete body. The per-path calls above are kept; this one covers every other path.
            if started and not done:
                abort_upstream(up)
            else:
                up.close()

    def _send_response(self, resp):
        resp_tokens = set()
        for v in resp.headers.get_all("Connection") or []:
            resp_tokens.update(t.strip().lower() for t in v.split(",") if t.strip())
        no_body = self.command == "HEAD" or resp.status in (204, 304) or 100 <= resp.status < 200
        length = resp.headers.get("Content-Length")
        chunked = not no_body and length is None and resp.chunked
        close_delimited = not no_body and length is None and not resp.chunked
        try:
            self.send_response_only(resp.status, resp.reason)
            for k, v in resp.headers.items():
                lk = k.lower()
                if lk in HOP_BY_HOP or lk in resp_tokens:
                    continue
                self.send_header(k, v)
            if chunked:
                self.send_header("Transfer-Encoding", "chunked")
            if close_delimited or resp.will_close and not chunked and length is None:
                self.close_connection = True
            if close_delimited:
                self.send_header("Connection", "close")
            self.end_headers()
            if no_body:
                self.wfile.flush()
                return
            while True:
                part = resp.read1(CHUNK) if hasattr(resp, "read1") else resp.read(CHUNK)
                if not part:
                    break
                if chunked:
                    self.wfile.write(b"%x\r\n" % len(part) + part + b"\r\n")
                else:
                    self.wfile.write(part)
            if chunked:
                self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (OSError, http.client.HTTPException):
            # The headers are out; the status cannot change. Close the client's connection so it sees a broken body.
            self.close_connection = True

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _relay


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


def parse_backend(url):
    try:
        u = urlsplit(url)
        port = u.port
    except ValueError:
        return None, f"--backend {url!r} is not a URL"
    if u.scheme != "http":
        return None, f"--backend {url!r} must be http://host:port"
    if not u.hostname:
        return None, f"--backend {url!r} names no host"
    if u.username is not None or u.password is not None or "@" in u.netloc:
        return None, f"--backend {url!r} must carry no user information"
    if u.path not in ("", "/") or u.query or u.fragment:
        return None, f"--backend {url!r} must carry no path, query or fragment"
    if port is None:
        return None, f"--backend {url!r} must name its port"
    return Backend(f"http://{u.netloc}", u.hostname, port), None


def probe_status(path):
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as e:
        print(f"module_front --probe-status: {path} is not readable: {e}", file=sys.stderr)
        return 1
    if not isinstance(doc, dict) or doc.get("contract") != STATUS_CONTRACT:
        print(f"module_front --probe-status: {path} is not a {STATUS_CONTRACT} document", file=sys.stderr)
        return 1
    try:
        age = time.time() - float(doc.get("updatedAtEpoch"))
        stale = age > max(10.0, 5 * float(doc.get("interval") or 2))
    except (TypeError, ValueError):
        stale = True
    if stale:
        print(f"module_front --probe-status: {path} was not updated recently; the front is not running",
              file=sys.stderr)
        return 1
    if doc.get("state") != "SERVING":
        print(f"module_front --probe-status: state {doc.get('state')}", file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Relay a module's callers to its one healthy instance.")
    ap.add_argument("--probe-status", metavar="FILE", help="exit 0 only while the front's state is SERVING")
    ap.add_argument("--listen", help="host:port the callers use")
    ap.add_argument("--module", help="the module's name (used in messages only)")
    ap.add_argument("--backend", action="append", default=[], help="http://host:port of one copy (two or more)")
    ap.add_argument("--health-path", help="the module's health path")
    ap.add_argument("--health-host", default="localhost", help="the Host header the probe sends")
    ap.add_argument("--health-json", action="append", default=[], metavar="KEY=VALUE",
                    help="a top-level key the health answer must carry with this value")
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--rise", type=int, default=2)
    ap.add_argument("--fall", type=int, default=2)
    ap.add_argument("--connect-timeout", type=float, default=2.0)
    ap.add_argument("--read-timeout", type=float, default=300.0)
    ap.add_argument("--upstream-keepalive", type=float, default=5.0,
                    help="seconds idle on the connection to the instance before a TCP keepalive probe")
    ap.add_argument("--max-connections", type=int, default=64, help="relayed requests at once (refusals not counted)")
    ap.add_argument("--body-min-rate", type=float, default=1024.0,
                    help="bytes a second a relayed request body must keep up after --body-grace (else 408)")
    ap.add_argument("--body-grace", type=float, default=30.0, help="seconds before --body-min-rate applies")
    ap.add_argument("--status-file")
    a = ap.parse_args(argv)
    if a.probe_status:
        return probe_status(a.probe_status)
    if not a.listen or not a.module or not a.health_path:
        return config_invalid("--listen, --module and --health-path are required")
    host, sep, port = a.listen.rpartition(":")
    if not sep or not host or not port.isdigit() or not 0 < int(port) < 65536:
        return config_invalid(f"--listen {a.listen!r} must be host:port")
    if not a.health_path.startswith("/"):
        return config_invalid(f"--health-path {a.health_path!r} must start with /")
    if not a.health_host or any(c in a.health_host for c in "\r\n /"):
        return config_invalid(f"--health-host {a.health_host!r} must be a host name")
    if len(a.backend) < 2:
        return config_invalid("at least two --backend copies are needed (a front of one copy is not a pair)")
    backends = []
    for url in a.backend:
        b, why = parse_backend(url)
        if b is None:
            return config_invalid(why)
        if any(x.url == b.url for x in backends):
            return config_invalid(f"--backend {url!r} is named twice")
        backends.append(b)
    pairs = []
    for kv in a.health_json:
        k, sep, v = kv.partition("=")
        if not sep or not k:
            return config_invalid(f"--health-json {kv!r} must be key=value")
        pairs.append((k, v))
    a.health_json = pairs
    for name in ("interval", "connect_timeout", "read_timeout", "body_min_rate", "body_grace", "upstream_keepalive"):
        if not getattr(a, name) > 0:
            return config_invalid(f"--{name.replace('_', '-')} must be positive")
    if a.rise < 1 or a.fall < 1 or a.max_connections < 1:
        return config_invalid("--rise, --fall and --max-connections must be at least 1")
    front = Front(a, backends)
    Handler.front = front
    Handler.timeout = a.read_timeout          # an idle client connection is closed after this long
    try:
        srv = Server((host, int(port)), Handler)
    except OSError as e:
        print(f"module_front: cannot listen on {a.listen}: {e}", file=sys.stderr, flush=True)
        return 71
    front.write_status(front.status_doc())
    threading.Thread(target=front.health_loop, daemon=True).start()
    print(f"module_front: {a.module} on {a.listen}, backends {', '.join(b.url for b in backends)}", file=sys.stderr,
          flush=True)
    def stop(_signum, _frame):
        # PID 1 in a container ignores SIGTERM without a handler; stop serving and exit at once.
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
