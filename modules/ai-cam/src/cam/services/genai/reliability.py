"""One retry point for every model call (ADR-0043).

Each live provider makes ONE attempt at a time and describes a failed one as an
`UpstreamFailure`: codes only, because the provider is the only place that sees
the provider's own words, and they stop there. `call()` decides whether to try
again, how long to wait first and how long the next attempt may take, all
inside one deadline fixed when the request arrived. The SDK's own retries are
off, so retries never stack, and the mock providers never come here, so
offline output is unchanged.

Nothing here imports the genai app: the providers use this module, and the app
installs its middleware.
"""
from __future__ import annotations

import contextvars
import email.utils
import logging
import random
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timezone
from typing import TypeVar

from cam.common.errors import ApiError
from cam.common.failures import safe_code, safe_id
from cam.common.http import CALLER_TIMEOUT_HEADER, caller_margin

log = logging.getLogger("cam.genai.reliability")

# Hooks, replaced by tests: the monotonic clock every deadline is measured on,
# the sleep between attempts, the wall clock an HTTP-date Retry-After is read
# against, and the jitter.
_clock = time.monotonic
_sleep = time.sleep
_wall = time.time
_rng = random.random

BACKOFF_BASE_SECONDS = 1.0
BACKOFF_CAP_SECONDS = 20.0
# The longest Retry-After honoured. A provider asking for longer gets a failure
# now, never a retry sooner than it asked for.
RETRY_AFTER_MAX_SECONDS = 30.0
# Never sooner than this after a Retry-After, even one of 0.
RETRY_AFTER_MIN_SECONDS = 0.5
# After the first attempt no new one starts with less than this left, or the
# attempt cap where that is shorter: an attempt that cannot finish is a bill
# with no answer.
MIN_ATTEMPT_SECONDS = 10.0
# No attempt is given less than this, the first included, and no call's whole
# budget is shorter. Once the deadline has passed, no attempt starts at all.
MIN_TIMEOUT_SECONDS = 1.0

# The statuses worth another attempt, because the request was not the problem.
# 409 is not one, though the SDK used to retry it: a conflict conflicts again.
RETRYABLE_STATUSES = frozenset({408, 429, 500, 502, 503, 504, 529})

# The code a stop switch raises (W4). Reserved: whoever sends it, it is never
# retried.
STOPPED_CODE = "model_calls_stopped"

REFUSAL_MESSAGE = "the model declined this request; section flagged for manual drafting"

# The code a provider failure carries when the prompt is longer than the model
# accepts (D-19). Never retried: the same prompt is rejected again. The caller
# splits the part or halves the budget instead.
PROMPT_TOO_LONG = "prompt_too_long"
PROMPT_TOO_LONG_MESSAGE = "the prompt is longer than the model accepts"

# What providers and model servers say when a prompt is over their context
# window, case folded. Matched only, never kept: the message is the provider's
# own words (D-9).
_TOO_LONG_CODES = frozenset({"context_length_exceeded", "string_above_max_length"})
_TOO_LONG_WORDS = ("prompt is too long", "maximum context length", "context length",
                   "context window", "exceed context limit", "exceeds the context",
                   "too many tokens", "input is too long",
                   "input length and max_tokens exceed")

# Called before every attempt with keyword arguments `attempt`, `endpoint` and
# `requested_model`; a hook may raise UpstreamFailure to end the call there. The
# hooks run before the time left is measured, so the time they take is the
# attempt's own, and an attempt the deadline then refuses is never sent.
# Empty for now: the seam the stop switch and the approved-model list (W4) hang on.
attempt_hooks: list[Callable[..., None]] = []

# The only headers a failure keeps: how long to wait, and whether to try at all.
_KEPT_HEADERS = ("retry-after-ms", "retry-after", "x-should-retry")

# When the call in flight must be finished, on the monotonic clock. Set per
# request by CallerTimeoutMiddleware; None outside a request.
_request_deadline: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "genai_request_deadline", default=None)

T = TypeVar("T")


def monotonic() -> float:
    """The clock every deadline is measured on, for a provider timing a stream."""
    return _clock()


CUT_OFF_CODE = "reply_cut_off"
CUT_OFF_MESSAGE = ("the model's reply stopped at its length limit before it was finished, "
                   "so it was not used")


class UpstreamFailure(Exception):
    """One failed attempt, described by codes only.

    `reason` is one of `cam.common.failures.REASONS`. The exception's message
    is the reason and nothing else, the code and the request id are kept only
    if they pass their shape checks, and of the response's headers only the
    three that say when, and whether, to try again are kept.
    """

    def __init__(self, reason: str, *, status: int | None = None, code: object = None,
                 request_id: object = None, headers: Mapping | None = None):
        super().__init__(reason)
        self.reason = reason
        self.status = status
        self.code = safe_code(code)
        self.request_id = safe_id(request_id)
        self.headers: dict[str, str] = {}
        for name in _KEPT_HEADERS:
            value = headers.get(name) if headers is not None else None
            if value is not None:
                self.headers[name] = str(value)


@dataclass(frozen=True)
class Policy:
    """How one provider's calls are retried, read from its settings once."""

    max_attempts: int = 4
    attempt_timeout: float = 120.0
    deadline_seconds: float = 150.0

    @classmethod
    def from_settings(cls, settings) -> "Policy":
        return cls(
            # a call is at least its one attempt; out-of-range values are W3's
            # startup check to refuse
            max_attempts=max(1, int(getattr(settings, "genai_max_attempts", 4))),
            attempt_timeout=float(settings.genai_timeout_seconds),
            deadline_seconds=float(getattr(settings, "genai_deadline_seconds", 150.0)))

    @property
    def shortest_attempt(self) -> float:
        return min(MIN_ATTEMPT_SECONDS, self.attempt_timeout)


_ASCII_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def _ascii_number(value: object) -> float | None:
    """A non-negative decimal in ASCII digits, or None. `float()` alone would read
    a superscript "²", Arabic-Indic digits and an exponent (retrieval/engine.py
    learnt this about Retry-After first)."""
    if isinstance(value, bytes):
        try:
            value = value.decode("ascii")
        except UnicodeDecodeError:
            return None
    if not isinstance(value, str) or not _ASCII_NUMBER.fullmatch(value):
        return None
    return float(value)


def parse_caller_timeout(raw: object) -> float | None:
    """Seconds from CALLER_TIMEOUT_HEADER, or None when it is absent, zero or
    unreadable. An unreadable header is treated as no header."""
    seconds = _ascii_number(raw)
    return seconds if seconds is not None and seconds > 0 else None


def call_budget(deadline_seconds: float, caller_timeout: float | None) -> float:
    """Seconds one call may take: the deadline setting, or less where the caller
    waits less, always keeping `caller_margin` back for genai's own reply.
    Floored at a second."""
    budget = float(deadline_seconds)
    if caller_timeout is not None:
        budget = min(budget, caller_timeout - caller_margin(caller_timeout))
    return max(MIN_TIMEOUT_SECONDS, budget)


def request_deadline(policy: Policy) -> float:
    """When the call in flight must be finished, on the monotonic clock: as fixed
    when its request arrived, or, outside a request, now plus the deadline."""
    fixed = _request_deadline.get()
    if fixed is not None:
        return fixed
    return _clock() + call_budget(policy.deadline_seconds, None)


def parse_retry_after(headers: Mapping, now: float) -> float | None:
    """Seconds the provider asked to be left alone for, or None.

    `retry-after-ms` is read first, then `retry-after` as delay-seconds or as an
    HTTP-date measured against `now` on the wall clock. Anything that is not
    ASCII, and anything negative, is ignored.
    """
    ms = _ascii_number(headers.get("retry-after-ms"))
    if ms is not None:
        return ms / 1000.0
    raw = headers.get("retry-after")
    if not isinstance(raw, str) or not raw.isascii():
        return None
    seconds = _ascii_number(raw)
    if seconds is not None:
        return seconds
    try:
        when = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    delay = when.timestamp() - now
    return delay if delay >= 0 else None


def phase_timeouts(total: float) -> dict[str, float]:
    """One attempt's `total` seconds split across the phases a transport times
    separately, so that together they cannot outlast it. Connecting, waiting for
    a pooled connection and sending get short caps; reading the answer gets the
    rest, never less than a second, or half of a total under 2 s. A floor of a
    whole second there had the four adding up to more than the attempt."""
    connect = min(10.0, total / 4)
    pool = min(5.0, total / 8)
    write = min(10.0, total / 8)
    return {"connect": connect, "read": max(min(1.0, total / 2), total - connect - pool - write),
            "write": write, "pool": pool}


def safe_ids(*candidates: object) -> str | None:
    """The first candidate that passes `safe_id`: a provider's request id can come
    from any of several headers, and a malformed one is skipped, not cleaned."""
    for value in candidates:
        value = safe_id(value)
        if value:
            return value
    return None


def error_code(body: object) -> str | None:
    """`error.code`, else `error.type`, from a provider's JSON error body, whichever
    is a short ASCII code. A body that is not JSON has none."""
    error = body.get("error") if isinstance(body, Mapping) else None
    if not isinstance(error, Mapping):
        return None
    for key in ("code", "type"):
        value = error.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        code = safe_code(value)
        if code:
            return code
    return None


def too_long(status: object, body: object) -> bool:
    """Whether a provider's error says the prompt is longer than the model
    accepts: a 413, or a 400 whose `error.code` names it or whose message (under
    `error`, or at the top, as a vLLM server answers) says so. The message is
    read here and nowhere else, and never kept."""
    if status == 413:
        return True
    if status != 400 or not isinstance(body, Mapping):
        return False
    error = body.get("error")
    error = error if isinstance(error, Mapping) else {}
    code = error.get("code")
    if isinstance(code, str) and code.strip().lower() in _TOO_LONG_CODES:
        return True
    for message in (error.get("message"), body.get("message")):
        if isinstance(message, str):
            folded = message.casefold()
            if any(words in folded for words in _TOO_LONG_WORDS):
                return True
    return False


def call_record(attempts: int, *, request_id: object = None, reported_model: object = None,
                requested_model: object = None, cache_read_input_tokens: object = None,
                cache_creation_input_tokens: object = None) -> dict:
    """What a live call returns about itself: the attempts it took, the provider's
    request id, the model the provider says answered and the model asked for, and
    how many prompt tokens the provider's cache served and stored (ADR-0048).
    An id or a name that fails `safe_id` is left out, and so is a cache figure
    that is not a whole number above 0, so a call that cached nothing records
    exactly what it always did."""
    record: dict = {"attempts": attempts}
    for key, value in (("request_id", request_id), ("reported_model", reported_model),
                       ("requested_model", requested_model)):
        value = safe_id(value)
        if value:
            record[key] = value
    for key, value in (("cache_read_input_tokens", cache_read_input_tokens),
                       ("cache_creation_input_tokens", cache_creation_input_tokens)):
        # bool is an int, and `true` is not a token count
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            record[key] = value
    return record


def _retryable(failure: UpstreamFailure) -> bool:
    if failure.code == STOPPED_CODE:
        return False
    if failure.headers.get("x-should-retry", "").strip().lower() == "false":
        return False
    if failure.reason in ("timeout", "connection"):
        return True
    return failure.reason == "status" and failure.status in RETRYABLE_STATUSES


def _delay(failure: UpstreamFailure, made: int, end: float, policy: Policy) -> float | None:
    """Seconds to wait before the next attempt, or None to fail now."""
    room = end - _clock() - policy.shortest_attempt
    asked = parse_retry_after(failure.headers, _wall())
    if asked is not None:
        wait = max(asked, RETRY_AFTER_MIN_SECONDS)
        # never sooner than asked: a wait too long, or one that leaves no room
        # for the next attempt, fails the call now
        if asked > RETRY_AFTER_MAX_SECONDS or wait > room:
            return None
        return wait
    if room <= 0:
        return None
    backoff = (min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (made - 1))
               * (0.5 + 0.5 * _rng()))
    # no sleep runs past the deadline: a backoff that would is shortened to
    # leave the next attempt its room
    return min(backoff, room)


def describe(failure: UpstreamFailure) -> str:
    """A failure in codes, for a log line."""
    if failure.reason == "status":
        what = " ".join(str(part) for part in (failure.status, failure.code) if part)
    else:
        what = failure.reason + (f" {failure.code}" if failure.code else "")
    return what + (f", request {failure.request_id}" if failure.request_id else "")


def to_api_error(failure: UpstreamFailure, attempts: int, endpoint: str = "model") -> ApiError:
    """The envelope a failed call answers with. Its text names the status and the
    code and never the provider's words, and `details` is
    {attempts, reason, status, code, request_id}."""
    details = {"attempts": attempts, "reason": failure.reason, "status": failure.status,
               "code": failure.code, "request_id": failure.request_id}
    what = f"{endpoint} endpoint"
    tries = f"{attempts} attempt{'' if attempts == 1 else 's'}"
    if failure.reason == "refusal":
        return ApiError(502, "model_refusal", REFUSAL_MESSAGE, details)
    if failure.reason == "cut_off":
        # never retried: the same prompt runs to the same limit (D-23)
        return ApiError(502, CUT_OFF_CODE, CUT_OFF_MESSAGE, details)
    if failure.code == PROMPT_TOO_LONG:
        # the caller can act on this: split the part or halve the budget
        return ApiError(413, PROMPT_TOO_LONG, PROMPT_TOO_LONG_MESSAGE, details)
    if failure.reason == "stopped":
        return ApiError(503, STOPPED_CODE, "model calls are stopped"
                        + (f" after {tries}" if attempts else ""), details)
    if failure.reason == "unreadable":
        message = f"{what} returned an unreadable response"
    elif failure.reason == "mismatch":
        message = f"{what} returned a mismatched vector count"
    elif failure.reason == "timeout":
        # with no attempt made, the deadline passed before the first one could start
        message = (f"{what} timed out after {tries}" if attempts
                   else f"{what} timed out before the first attempt")
    elif failure.reason == "connection":
        message = f"{what} unreachable after {tries}"
    else:
        code = f" ({failure.code})" if failure.code else ""
        message = f"{what} returned {failure.status}{code} after {tries}"
    return ApiError(502, "genai_upstream_error", message, details)


def call(attempt: Callable[[float], T], policy: Policy, *, endpoint: str = "model",
         requested_model: str | None = None, deadline: float | None = None,
         earlier_attempts: int = 0) -> tuple[T, int]:
    """Run `attempt(timeout)` until it succeeds or its failure is final, and return
    its result with the number of attempts made.

    `deadline` is for a call made of several requests, such as an embedding's
    batches, which share one; otherwise the request's own applies. The later
    requests of such a call pass `earlier_attempts`, the attempts the earlier
    ones made: their first attempt is then held to the shortest-attempt floor,
    as every retry is, and a request the floor refuses ends the call as a
    timeout that counts them. Raises the ApiError `to_api_error` builds.
    """
    end = request_deadline(policy) if deadline is None else deadline
    made = 0
    last: UpstreamFailure | None = None
    while True:
        # The hooks first: the time they take is the attempt's own, so what is
        # left is measured after them and the attempt cannot run past the deadline
        try:
            for hook in attempt_hooks:
                hook(attempt=made + 1, endpoint=endpoint, requested_model=requested_model)
        except UpstreamFailure as failure:
            raise to_api_error(failure, made, endpoint) from None
        left = end - _clock()
        if made and left < policy.shortest_attempt:
            raise to_api_error(last, made, endpoint)
        if not made and (left <= 0 or (earlier_attempts and left < policy.shortest_attempt)):
            # nothing is sent: the deadline has passed, or, after the call's
            # earlier requests, too little of it is left for an attempt to finish
            raise to_api_error(UpstreamFailure("timeout"), earlier_attempts, endpoint)
        made += 1
        try:
            return attempt(max(MIN_TIMEOUT_SECONDS, min(policy.attempt_timeout, left))), made
        except UpstreamFailure as failure:
            last = failure
        if not _retryable(last) or made >= policy.max_attempts:
            raise to_api_error(last, made, endpoint)
        delay = _delay(last, made, end, policy)
        if delay is None:
            raise to_api_error(last, made, endpoint)
        log.warning("%s call: attempt %d of %d failed (%s); retrying in %.1fs",
                    endpoint, made, policy.max_attempts, describe(last), delay)
        _sleep(delay)


class CallerTimeoutMiddleware:
    """Pure-ASGI middleware that fixes the model-call deadline when a request
    arrives, in a contextvar every provider call reads: the CorrelationMiddleware
    pattern, which reaches sync endpoints too. The time the rules service and the
    prompt assembly take therefore comes out of the call's budget, as it comes
    out of the caller's wait."""

    def __init__(self, app, settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        caller = parse_caller_timeout(headers.get(CALLER_TIMEOUT_HEADER.lower().encode()))
        budget = call_budget(float(getattr(self.settings, "genai_deadline_seconds", 150.0)),
                             caller)
        token = _request_deadline.set(_clock() + budget)
        try:
            await self.app(scope, receive, send)
        finally:
            _request_deadline.reset(token)
