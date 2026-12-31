"""Shared `requests`-based HTTP client for the REST-style backends.

Every REST / event / air-quality / biodiversity backend repeats the
same transport chores: a pooled `requests.Session`, a sensible default
`User-Agent` and `Accept-Encoding`, a per-request timeout, a
`Retry-After`-aware retry/back-off loop for `429`/`5xx`, JSON decoding,
and a streamed `download()` with a `tqdm` progress bar. `HttpClient`
owns exactly those transport concerns so a backend keeps only the
`API`-shaped parts: endpoint paths, query params, pagination envelopes,
auth-header values, and response parsing.

The retry engine is a hand-rolled loop (not `urllib3.util.retry.Retry`
mounted on an `HTTPAdapter`) generalising the loop the REST backends
(openaq first) previously hand-rolled: `Retry-After` first, else
`backoff_factor * 2**attempt`. Both the transport
(`session=`) and the wait (`sleep=`) are injectable, so the whole client
is unit-testable with a fake transport — no live network, no real
delays.

Alongside it, `HttpRangeFile` turns a range-serving URL into a
**seekable** binary file object, so a stdlib container reader
(`zipfile`, and anything else that only needs `readinto`/`seek`) can pull
one member out of a multi-gigabyte remote archive without downloading
it. It reads through an `HttpClient`, so it inherits the same retry and
throttle policy.

`requests` and `tqdm` are already core earthlens dependencies, so this
module adds none. The public imports are
`from earthlens.base.http import HttpClient, HttpRangeFile, Timeout`
(`Timeout` is the `float | tuple[float, float]` alias every timeout
parameter accepts).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import errno
import io
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, NamedTuple, TypeVar, cast
from urllib.parse import urlsplit

import requests
from loguru import logger
from tqdm import tqdm

from earthlens.base.upstream import UpstreamUnavailableError, outage_notice_url

#: A `requests`-style timeout: either a single float applied to both the
#: connect and read phases, or a `(connect, read)` pair that bounds them
#: separately. A short connect budget fails a dead or blocked host in seconds
#: — a TCP handshake that will never complete is not worth the read budget —
#: while a long read budget still lets a large transfer run to completion.
Timeout = float | tuple[float, float]

#: Per-request timeout (seconds) applied when a call passes no `timeout`.
#: A `(connect, read)` pair rather than one number: a host that is down or
#: firewalled fails its TCP handshake in 10s instead of occupying a thread for
#: a full minute, while a slow-but-alive transfer keeps the 60s read budget it
#: had before. Bounding both phases with one value made the short failure and
#: the long transfer share a budget that could only suit one of them.
#:
#: The 10s figure is measured, not chosen. DNS + TCP + TLS to the mirrors this
#: repo actually fetches from — CHC UCSB, DWD, JRC, Zenodo, Geofabrik, WorldPop,
#: CDS — completes in 0.06-0.49s, so 10s carries roughly twenty times the
#: observed worst case.
#:
#: One host looked like a counter-example and is worth recording, because it
#: argues the opposite of what it first appears to. `coastwatch.pfeg.noaa.gov`
#: needs 21.4s (reproducibly, 5/5) to connect via `socket.create_connection` —
#: over twice this budget. It is dual-stack with a dead IPv6 route, and a
#: connect timeout applies *per address*, so `requests` abandons the IPv6
#: attempt at 10s and reaches the object over IPv4 0.9s later: 10.95s in total,
#: successful. Raising the budget to 30s does not help that host, it makes it
#: slower (21.7s measured), because the wait on the dead route grows with the
#: budget. A short connect timeout is what makes dual-stack fallback quick.
#: See also `prefer_ipv4` for backends that want to skip IPv6 outright.
DEFAULT_TIMEOUT: Timeout = (10.0, 60.0)

#: Maximum retries for a retryable status before the last response's
#: error is raised.
DEFAULT_MAX_RETRIES = 5

#: Base seconds for exponential back-off when a response carries no
#: `Retry-After` header (wait = `backoff_factor * 2**attempt`).
DEFAULT_BACKOFF_FACTOR = 1.0

#: Ceiling (seconds) on any single retry wait, so a hostile or
#: misconfigured `Retry-After` cannot pin the calling thread for an
#: unbounded interval. `None` disables the cap.
DEFAULT_MAX_BACKOFF = 300.0

#: HTTP statuses that trigger a retry. `429` (rate-limited) plus the
#: transient `5xx` gateway/unavailable family.
DEFAULT_STATUS_FORCELIST: tuple[int, ...] = (429, 500, 502, 503, 504)

#: Transport-level exceptions the retry loop inspects. These are the failures
#: that never reach an HTTP status — a refused or reset connection, a DNS blip,
#: a handshake or read that timed out, a response body truncated mid-stream — so
#: `status_forcelist` cannot describe them. Membership here only means "the loop
#: looks at it"; `classify_transport_error` then decides whether it is
#: retryable at all and which budget it spends.
#:
#: `requests.RequestException` is deliberately NOT the entry here: it is the
#: base of `HTTPError` too, so retrying on it would re-issue requests for 4xx
#: responses that will never succeed.
DEFAULT_RETRY_EXCEPTIONS: tuple[type[BaseException], ...] = (
    requests.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
)

#: Transport failures that are never retried, however they are classified. A
#: certificate that does not validate and a proxy that is misconfigured are
#: deterministic: the next attempt reproduces them exactly, so retrying only
#: delays the same error by the whole back-off budget. Both subclass
#: `requests.ConnectionError`, so they would otherwise be swept in by it.
#:
#: This mirrors urllib3, whose `Retry._is_connection_error` narrows to a connect
#: *timeout* rather than accepting every connection error.
NON_RETRYABLE_EXCEPTIONS: tuple[type[BaseException], ...] = (
    requests.exceptions.SSLError,
    requests.exceptions.ProxyError,
)

#: Local-filesystem conditions that a retry cannot improve. These reach
#: `classify_transport_error` as a bare `OSError` from the streaming write
#: rather than from the socket, and the three backends that download multi-
#: gigabyte archives name `OSError` in their `retry_on_exceptions`, so without
#: this a full disk re-downloads the whole object once per retry to fail at the
#: same byte. Every entry is a standing property of the destination — no space,
#: no quota, a read-only mount, no permission — not a transient one.
_DETERMINISTIC_ERRNO_NAMES: tuple[str, ...] = (
    "ENOSPC",
    "EDQUOT",
    "EROFS",
    "EFBIG",
    "EISDIR",
    "ENOTDIR",
    "ENAMETOOLONG",
)

#: `EACCES` / `EPERM` join the set only away from Windows. On POSIX they are a
#: standing property of the destination, like the rest. On Windows they are also
#: how a *sharing violation* surfaces — another process (an indexer, antivirus,
#: Google Drive for Desktop, a handle not yet released) holding the file — which
#: is the textbook transient failure there. Measured on Windows 11: a write to a
#: locked region raises `PermissionError` with `errno=EACCES` and no `winerror`,
#: and unlinking an open file raises `errno=EACCES` with `winerror=32`, so
#: neither a `winerror` test nor the errno alone can separate the two cases.
#: Retrying a genuinely permanent permission error costs a bounded number of
#: attempts; refusing to retry a sharing violation fails a multi-gigabyte
#: download outright, and this repo's primary platform is Windows.
if sys.platform != "win32":
    _DETERMINISTIC_ERRNO_NAMES += ("EACCES", "EPERM")

#: Permission errnos on Windows, where one code covers both a permanent refusal
#: and a transient sharing violation. They stay retryable there — see
#: `_DETERMINISTIC_ERRNO_NAMES` — but on the *connect* budget rather than
#: the read one: a sharing violation clears in seconds, so a single retry
#: separates the two cases, whereas the full read budget would re-download a
#: multi-gigabyte object five times to fail at the same byte. That amplification
#: is what the deterministic set exists to prevent, and honouring Windows must
#: not reintroduce it. Empty on every other platform, where the same two errnos
#: are a standing property of the destination and join
#: `_DETERMINISTIC_ERRNO_NAMES` instead.
_TRANSIENT_PERMISSION_ERRNOS: frozenset[int] = (
    frozenset()
    if sys.platform != "win32"
    else frozenset(
        code
        for code in (getattr(errno, name, None) for name in ("EACCES", "EPERM"))
        if code is not None
    )
)

#: The errno *values* behind `_DETERMINISTIC_ERRNO_NAMES`, resolved once at
#: import. Built by name and filtered rather than written as literals because the
#: set is platform-dependent — `EDQUOT` is missing from some builds, and the two
#: permission errnos are only appended away from Windows — so a name this
#: platform does not define is simply dropped instead of failing the import.
_DETERMINISTIC_OS_ERRNOS: frozenset[int] = frozenset(
    code
    for code in (getattr(errno, name, None) for name in _DETERMINISTIC_ERRNO_NAMES)
    if code is not None
)


def _is_local_storage_error(exc: BaseException) -> bool:
    """Whether `exc` is a filesystem refusal rather than a transport failure.

    A `requests` error is excluded even though `RequestException` subclasses
    `OSError`: those carry no `errno` of their own and describe the socket, not
    the destination.

    Args:
        exc: The exception a download attempt raised.

    Returns:
        bool: True when writing the file failed for a reason the next attempt
        would hit again.

    Examples:
        - A full disk is deterministic:
            ```python
            >>> import errno
            >>> from earthlens.base.http import _is_local_storage_error
            >>> _is_local_storage_error(OSError(errno.ENOSPC, "No space left"))
            True

            ```
        - A reset socket is not, even though it is also an `OSError`:
            ```python
            >>> from earthlens.base.http import _is_local_storage_error
            >>> _is_local_storage_error(ConnectionResetError("reset"))
            False

            ```
    """
    if isinstance(exc, requests.RequestException) or not isinstance(exc, OSError):
        return False
    return exc.errno in _DETERMINISTIC_OS_ERRNOS


#: Retries allowed for a failure in the *connect* phase, counted separately from
#: `DEFAULT_READ_RETRIES`. Deliberately small: a refused connection, an
#: unresolvable name or a connect timeout almost always means the host is down
#: or blocked, and a generous budget turns a fast, clear failure into a slow
#: one. With the default connect timeout this bounds a dead host at about two
#: attempts rather than six.
DEFAULT_CONNECT_RETRIES = 1

#: Retries allowed for a failure in the *read* phase — a socket reset partway
#: through a response, a read timeout, a truncated body. This is the genuinely
#: transient case worth retrying, so it keeps the full budget. `None` means
#: "use `max_retries`".
DEFAULT_READ_RETRIES: int | None = None

#: Statuses a server uses to ask for a later retry, rather than to report that
#: it already failed. `429` and `503` (and `413`, per RFC 9110) are an explicit
#: "come back later", so replaying them is safe for any method. The remaining
#: `status_forcelist` entries — `500`, `502`, `504` — mean the server received
#: the request and may have acted on it before failing, so those are replayed
#: only for idempotent methods. Matches urllib3's `RETRY_AFTER_STATUS_CODES`.
RETRY_AFTER_STATUS_CODES: frozenset[int] = frozenset({413, 429, 503})

#: Substrings of the wrapped exception's class name identifying a failure raised
#: while *establishing* the connection. Matched by name rather than against
#: imported `urllib3` classes: the wrapped cause is an implementation detail of
#: how `requests` happens to reach the network today, so a name match keeps
#: working if that changes, and this module stays free of a second dependency on
#: `urllib3`'s exception taxonomy. (`prefer_ipv4` does import `urllib3`, for a
#: module global it can only reach that way.)
_CONNECT_CAUSE_NAMES = ("NewConnection", "NameResolution", "ConnectTimeout", "MaxRetry")

#: The same, for a failure raised once the connection was established and the
#: request had therefore been delivered.
_READ_CAUSE_NAMES = ("Protocol", "ReadTimeout", "IncompleteRead", "Decode")


def _causes(exc: BaseException) -> Iterator[BaseException]:
    """Yield a transport exception and every cause wrapped inside it.

    `requests` puts the underlying urllib3 error in `args[0]` rather than in
    `__cause__`, and that error wraps the socket error the same way, so both the
    exception chain and the arguments are walked.

    Args:
        exc: The exception to unwrap.

    Yields:
        BaseException: Each nested cause, outermost first.
    """
    seen: set[int] = set()
    queue: list[BaseException] = [exc]
    while queue:
        current = queue.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        # `reason` before the rest: `urllib3.exceptions.MaxRetryError` keeps the
        # real failure there and puts only a formatted *string* in `args`, so a
        # walk over `args` alone sees the wrapper and stops. Its own class name
        # matches the connect marker, which would then classify a delivered
        # read failure as a connect one — and connect failures are not
        # method-gated, so a `POST` would be replayed.
        for nxt in (
            getattr(current, "reason", None),
            current.__cause__,
            current.__context__,
        ):
            if isinstance(nxt, BaseException):
                queue.append(nxt)
        for arg in getattr(current, "args", ()):
            if isinstance(arg, BaseException):
                queue.append(arg)


def _phase_from_causes(exc: BaseException) -> str | None:
    """Decide the phase of a `requests.ConnectionError` from what it wraps.

    `requests` collapses both phases into this one class, so the wrapped cause
    is the only thing separating "never connected" from "connected, then the
    socket died".

    The socket-level causes are checked before the name markers, and read
    markers across *every* cause before connect ones, because a wrapper can
    match a marker itself while carrying the real reason inside it —
    `MaxRetryError` matches the connect marker and commonly wraps a read
    failure, so scanning cause-by-cause would let the wrapper outvote its own
    reason.

    Args:
        exc: The connection error to inspect.

    Returns:
        str | None: `"read"` when the request had been delivered, `"connect"`
        when it provably was not, and `None` when the causes say neither. The
        caller decides what an unknown failure costs; this function does not
        guess, because the two decisions it feeds pull in opposite directions.

    Examples:
        - A reset socket happened after the request was delivered:
            ```python
            >>> import requests
            >>> from earthlens.base.http import _phase_from_causes
            >>> _phase_from_causes(requests.ConnectionError(ConnectionResetError()))
            'read'

            ```
        - A refused connection never reached the server:
            ```python
            >>> import requests
            >>> from earthlens.base.http import _phase_from_causes
            >>> _phase_from_causes(requests.ConnectionError(ConnectionRefusedError()))
            'connect'

            ```
        - Nothing recognisable inside means no verdict, rather than a guess:
            ```python
            >>> import requests
            >>> from earthlens.base.http import _phase_from_causes
            >>> _phase_from_causes(requests.ConnectionError("mystery")) is None
            True

            ```
    """
    causes = list(_causes(exc))
    for cause in causes:
        if isinstance(cause, (ConnectionResetError, ConnectionAbortedError)):
            return "read"
        if isinstance(cause, ConnectionRefusedError):
            return "connect"
    names = [type(cause).__name__ for cause in causes]
    if any(marker in name for name in names for marker in _READ_CAUSE_NAMES):
        return "read"
    if any(marker in name for name in names for marker in _CONNECT_CAUSE_NAMES):
        return "connect"
    return None


def classify_transport_error(exc: BaseException, *, strict: bool = True) -> str | None:
    """Say whether a transport failure is retryable, and which budget it spends.

    Splits the failure the way urllib3's `Retry` does, because the two kinds
    warrant opposite policies. A **connect** failure means the request was never
    delivered, so replaying it is safe for any method but rarely productive —
    the host is usually down or blocked. A **read** failure means the server
    accepted the request and the response broke afterwards, so it may already
    have acted on it, but the failure itself is the transient one worth
    retrying.

    Args:
        exc: The exception raised by the transport.
        strict: Whether to veto failures this function considers
            never-retryable. `True` while the client is using
            `DEFAULT_RETRY_EXCEPTIONS`. `False` when the caller passed
            its own `retry_on_exceptions`, in which case naming a type *is*
            the decision to retry it and this function only chooses the
            budget — an unrecognised type then spends the read budget, the
            method-gated one.

    Returns:
        str | None: `"connect"`, `"read"`, `"unknown"` when the causes
        identify neither phase, or `None` when the failure is deterministic and
        must not be retried at all. A failure of the *destination* rather than
        the transport — a full disk, a quota, a read-only mount — is deterministic
        whatever `strict` says, because no retry policy makes the disk larger.

        The one destination failure that is not deterministic is a permission
        errno on Windows, where the same `EACCES` / `EPERM` reports both a
        standing refusal and a transient sharing violation. That answers
        `"connect"`: retryable, since a violation clears in seconds, but on the
        small budget, so a genuinely permanent one costs one extra attempt
        rather than a whole re-read. Off Windows those errnos are deterministic
        like the rest and answer `None`.

        `"unknown"` exists because the two decisions this feeds pull opposite
        ways. For the *budget*, an unidentified failure should cost little, like
        a connect failure. For *replay safety*, it must be treated like a read
        failure: a connect failure is replayed for any verb precisely because
        the request provably never arrived, and an unidentified one carries no
        such proof.

    Examples:
        - A connect timeout spends the connect budget:
            ```python
            >>> import requests
            >>> from earthlens.base.http import classify_transport_error
            >>> classify_transport_error(requests.exceptions.ConnectTimeout())
            'connect'

            ```
        - A body that stops mid-stream spends the read budget:
            ```python
            >>> import requests
            >>> from earthlens.base.http import classify_transport_error
            >>> classify_transport_error(requests.exceptions.ChunkedEncodingError())
            'read'

            ```
        - A certificate that does not validate is never retried under the
          default set:
            ```python
            >>> import requests
            >>> from earthlens.base.http import classify_transport_error
            >>> classify_transport_error(requests.exceptions.SSLError()) is None
            True

            ```
        - A full disk is never retried, even by a caller that named `OSError`
          in its own retry set:
            ```python
            >>> import errno
            >>> from earthlens.base.http import classify_transport_error
            >>> classify_transport_error(
            ...     OSError(errno.ENOSPC, "No space left on device"), strict=False
            ... ) is None
            True

            ```
        - A permission error is a possible sharing violation on Windows, so it
          is retried there on the small connect budget; anywhere else it is a
          standing property of the destination and is not retried at all:
            ```python
            >>> import errno, sys
            >>> from earthlens.base.http import classify_transport_error
            >>> locked = PermissionError(errno.EACCES, "the file is in use")
            >>> classify_transport_error(locked) == (
            ...     "connect" if sys.platform == "win32" else None
            ... )
            True

            ```
        - A caller that named a type itself gets it retried, on the read
          budget:
            ```python
            >>> import requests
            >>> from earthlens.base.http import classify_transport_error
            >>> classify_transport_error(
            ...     requests.exceptions.ContentDecodingError(), strict=False
            ... )
            'read'

            ```
        - A connection error wrapping nothing recognisable is `"unknown"`,
          not `"connect"` — it spends the cheap budget but is not exempt from
          the idempotency gate:
            ```python
            >>> import requests
            >>> from earthlens.base.http import classify_transport_error
            >>> classify_transport_error(requests.ConnectionError("mystery"))
            'unknown'

            ```
    """
    if _is_local_storage_error(exc):
        # Ahead of the `strict` gate: this holds however the caller configured
        # the retry set, because the failure is the destination's, not the
        # transport's, and a replay re-downloads the body to fail identically.
        return None
    if strict and isinstance(exc, NON_RETRYABLE_EXCEPTIONS):
        return None
    if (
        isinstance(exc, OSError)
        and not isinstance(exc, requests.RequestException)
        and exc.errno in _TRANSIENT_PERMISSION_ERRNOS
    ):
        # Windows only: retryable, because it may be a sharing violation, but on
        # the small budget — one attempt clears one, five would re-download the
        # whole object to fail identically.
        return "connect"
    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return "connect"
    if isinstance(
        exc,
        (requests.exceptions.ReadTimeout, requests.exceptions.ChunkedEncodingError),
    ):
        return "read"
    if isinstance(exc, requests.ConnectionError):
        return _phase_from_causes(exc) or "unknown"
    if isinstance(exc, requests.exceptions.Timeout):
        return "read"
    # Anything else is retryable only because the caller asked for it by name.
    return None if strict else "read"


IDEMPOTENT_METHODS: frozenset[str] = frozenset(
    {"GET", "HEAD", "OPTIONS", "TRACE", "PUT", "DELETE"}
)

#: Bytes of already-downloaded tail that a resumed request re-fetches and
#: compares against the staging file before appending anything.
#:
#: This is the only check in the resume path that reads the *body*. Every other
#: gate — the status, the `Content-Range` arithmetic, the `ETag` — tests the
#: server's claims against the server's own other claims, so a server that
#: builds a truthful `Content-Range` from the request while streaming bytes from
#: somewhere else passes all of them. Re-reading a window we already hold and
#: demanding it match byte for byte is what makes the append safe, and 64 KiB is
#: cheap against the multi-gigabyte archives resume exists for.
_RESUME_OVERLAP = 64 * 1024

#: `bytes <first>-<last>/<complete-length>`. The `*` forms a server may send on a
#: `416` are deliberately unmatched: the resume path treats any non-`206` as a
#: reason to stop resuming, so there is nothing to parse them for.
_CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+)$", re.IGNORECASE)


class _ResumeAnchor(NamedTuple):
    """The identity of the representation a resumed request must re-open.

    Captured from the first response and never updated, so every later leg is
    checked against the object the transfer started on rather than against
    whatever the server most recently said.

    Attributes:
        total: The complete length the first response advertised.
        etag: The strong entity tag that first response carried.
    """

    total: int
    etag: str


def _strong_etag(headers: Mapping[str, str]) -> str | None:
    """Return the response's entity tag, but only when it is a strong one.

    `If-Range` is only meaningful with a strong validator. A weak tag (`W/"x"`)
    marks representations that are *semantically* equivalent but may differ byte
    for byte, which is precisely the distinction a resumed download depends on,
    and `Last-Modified` is worse still: it has one-second resolution, so it
    matches across a change made within the same second as the one it records.

    Args:
        headers: The response headers.

    Returns:
        str | None: The quoted strong entity tag, or `None` when the header is
        absent, weak, or not a quoted-string.

    Examples:
        - A strong tag is returned verbatim, quotes included:
            ```python
            >>> from earthlens.base.http import _strong_etag
            >>> _strong_etag({"ETag": '"68402913-323959b10"'})
            '"68402913-323959b10"'

            ```
        - A weak tag is refused, and so is a missing one:
            ```python
            >>> from earthlens.base.http import _strong_etag
            >>> _strong_etag({"ETag": 'W/"7"'}) is None
            True
            >>> _strong_etag({}) is None
            True

            ```
    """
    etag = (headers.get("ETag") or "").strip()
    if not etag or etag[:2].upper() == "W/":
        return None
    if len(etag) < 2 or not etag.startswith('"') or not etag.endswith('"'):
        return None
    return etag


def _parse_content_range(value: str | None) -> tuple[int, int, int] | None:
    """Parse a `206`'s `Content-Range` into `(first, last, total)`.

    Args:
        value: The raw header value, if any.

    Returns:
        tuple[int, int, int] | None: The three byte counts, or `None` when the
        header is absent or not the complete `bytes a-b/c` form.

    Examples:
        - The complete form parses:
            ```python
            >>> from earthlens.base.http import _parse_content_range
            >>> _parse_content_range("bytes 100-199/13481909008")
            (100, 199, 13481909008)

            ```
        - An unsatisfied-range or unknown-total form does not:
            ```python
            >>> from earthlens.base.http import _parse_content_range
            >>> _parse_content_range("bytes */13481909008") is None
            True
            >>> _parse_content_range(None) is None
            True

            ```
    """
    if not value:
        return None
    match = _CONTENT_RANGE_RE.match(value.strip())
    if match is None:
        return None
    first, last, total = (int(part) for part in match.groups())
    return first, last, total


class _ResumeRefused(Exception):
    """A resumed leg failed one of its gates, so the resume is abandoned.

    Private and never raised out of `download`: it is caught in the attempt
    loop, which discards the staged bytes and restarts the object from zero.
    Resume then stays off for the rest of the call, so a server that answers a
    ranged request badly costs exactly one extra attempt rather than looping.
    """


def _arm_resume_anchor(
    response: requests.Response, total: int | None
) -> _ResumeAnchor | None:
    """Capture what a later ranged request would have to re-open, if anything.

    Arming is deliberately permissive: it only records that a resumed request is
    worth *attempting*. Nothing here can make an append safe, because every
    value it reads is the server's own claim — worldpop advertises
    `Accept-Ranges: bytes` and a strong `ETag`, then answers a `Range` with the
    whole object. The binding checks are on the resumed response and on the
    bytes it returns.

    Args:
        response: The first response of the transfer.
        total: The complete length `_progress_total` derived from it, if any.

    Returns:
        _ResumeAnchor | None: The frozen identity of the representation, or
        `None` when this transfer can never be resumed.
    """
    if response.status_code != 200 or not total:
        return None
    encoding = (response.headers.get("Content-Encoding") or "").strip().lower()
    if encoding and encoding != "identity":
        return None
    accepts = {
        token.strip().lower()
        for token in (response.headers.get("Accept-Ranges") or "").split(",")
    }
    if "bytes" not in accepts:
        return None
    etag = _strong_etag(response.headers)
    if etag is None:
        return None
    return _ResumeAnchor(total=total, etag=etag)


def _content_range_refusal(
    value: str | None, anchor: _ResumeAnchor, expected_first: int
) -> tuple[str | None, tuple[int, int, int] | None]:
    """Check a `206`'s `Content-Range` against the window that was asked for.

    The arithmetic half of `_resume_refusal`, split out so each of the
    three comparisons stays a statement of its own rather than a term in a
    boolean chain — none can then be short-circuited by another, and each is
    reachable from a single hand-built header.

    The parsed triple comes back alongside the verdict because the caller needs
    `first` and `last` for its own `Content-Length` check; re-parsing the header
    there would let the two reads of one string disagree.

    Args:
        value: The raw `Content-Range` header, if any.
        anchor: The representation the transfer started on.
        expected_first: The offset the request asked the window to start at.

    Returns:
        tuple[str | None, tuple[int, int, int] | None]: The refusal reason, or
        `None` when the start, the end and the total all match; and the parsed
        `(first, last, total)`, which is `None` only when the header was absent
        or malformed — a header that parsed is handed back even when it is
        refused.

    Examples:
        - A window that starts, ends and totals where it was asked to is
          accepted, and the parsed triple comes back with it:
            ```python
            >>> from earthlens.base.http import _ResumeAnchor, _content_range_refusal
            >>> anchor = _ResumeAnchor(total=1000, etag='"abc"')
            >>> _content_range_refusal("bytes 400-999/1000", anchor, 400)
            (None, (400, 999, 1000))

            ```
        - A server that ignored the offset is refused, and what it did send is
          still reported:
            ```python
            >>> from earthlens.base.http import _ResumeAnchor, _content_range_refusal
            >>> anchor = _ResumeAnchor(total=1000, etag='"abc"')
            >>> reason, parsed = _content_range_refusal("bytes 0-999/1000", anchor, 400)
            >>> reason
            'Content-Range starts at 0, expected 400'
            >>> parsed
            (0, 999, 1000)

            ```
        - A missing or unreadable header is refused with nothing to report:
            ```python
            >>> from earthlens.base.http import _ResumeAnchor, _content_range_refusal
            >>> anchor = _ResumeAnchor(total=1000, etag='"abc"')
            >>> _content_range_refusal(None, anchor, 400)
            ('no parseable Content-Range', None)

            ```

    See Also:
        _resume_refusal: The full gate sequence this is one step of.
        _parse_content_range: The header parser it reads through.
    """
    parsed = _parse_content_range(value)
    if parsed is None:
        return "no parseable Content-Range", None
    first, last, total = parsed
    if first != expected_first:
        return f"Content-Range starts at {first}, expected {expected_first}", parsed
    if last != anchor.total - 1:
        return f"Content-Range ends at {last}, expected {anchor.total - 1}", parsed
    if total != anchor.total:
        return f"Content-Range total {total}, expected {anchor.total}", parsed
    return None, parsed


def _resume_refusal(
    response: requests.Response, anchor: _ResumeAnchor, resume_at: int
) -> str | None:
    """Say why a resumed response must not be appended, or `None` if it may be.

    Each gate is a separate statement rather than a term in a boolean chain, so
    none can be short-circuited by another and each is reachable from a single
    hand-built response. That property is the point: these gates exist because
    servers were observed doing the things they reject — worldpop advertises
    `Accept-Ranges: bytes` and a strong `ETag`, then answers a `Range` with the
    whole object under a `200`.

    The three `Content-Range` comparisons live in `_content_range_refusal`
    and are consulted here in sequence with the rest.

    Args:
        response: The answer to the ranged request.
        anchor: The representation the transfer started on.
        resume_at: Bytes already staged; the window starts `_RESUME_OVERLAP`
            before this.

    Returns:
        str | None: The refusal reason, or `None` when every header check
        passes. The body still has to match the staged overlap.
    """
    if response.status_code != 206:
        # Absorbs every "the server did not honour the Range" shape at once: a
        # 200 with the whole object (worldpop, and any stale `If-Range`), a 416,
        # a redirect, an error status. None of them is consumed in place.
        return f"status {response.status_code}, expected 206"
    headers = response.headers
    encoding = (headers.get("Content-Encoding") or "").strip().lower()
    if encoding and encoding != "identity":
        return f"Content-Encoding {encoding!r} on a ranged reply"
    coding = (headers.get("Transfer-Encoding") or "").strip().lower()
    if coding and coding != "identity":
        return f"Transfer-Encoding {coding!r} on a ranged reply"
    reason, parsed = _content_range_refusal(
        headers.get("Content-Range"), anchor, resume_at - _RESUME_OVERLAP
    )
    if reason is not None:
        return reason
    etag = (headers.get("ETag") or "").strip()
    if etag and etag != anchor.etag:
        # A 206 is only permitted to describe the representation `If-Range`
        # named; one that renames it is describing a different object.
        return f"ETag {etag!r} is not the anchored {anchor.etag!r}"
    first, last, _ = parsed if parsed is not None else (0, -1, 0)
    declared = _progress_total(headers)
    if declared is not None and declared != last - first + 1:
        return f"Content-Length {declared}, expected {last - first + 1}"
    return None


#: Streaming chunk size (bytes) for `HttpClient.download` — 1 MiB.
DEFAULT_CHUNK_SIZE = 1 << 20

#: Buffer size (bytes) `HttpRangeFile.buffered` wraps the raw
#: range reader in — 1 MiB, so a container's many small structural reads
#: coalesce into few HTTP requests.
DEFAULT_RANGE_BUFFER_SIZE = 1 << 20

#: `Content-Range: bytes <first>-<last>/<total>` — the `<total>` group is
#: the object size a `206` reply carries, used when `HEAD` is unavailable.
_CONTENT_RANGE_TOTAL = re.compile(r"bytes\s+\d+-\d+/(\d+)")


def _parse_retry_after(value: str | None) -> float | None:
    """Parse a `Retry-After` header value into seconds.

    RFC 9110 §10.2.3 allows either an integer number of seconds (e.g.
    `Retry-After: 5`) or an HTTP-date
    (`Retry-After: Fri, 31 Dec 2027 23:59:59 GMT`); both forms are
    handled. A missing, non-numeric, or **negative** numeric value yields
    `None` so the caller falls back to exponential back-off (the spec
    mandates a non-negative delay; a negative one is invalid). A past
    HTTP-date clamps to `0.0` (never sleep backwards in time).

    Args:
        value: The raw `Retry-After` header value, or `None`.

    Returns:
        The delay in seconds, or `None` when absent / unparseable /
        negative.

    Examples:
        - A numeric value parses to seconds; junk or a negative yields
          `None`, and a past HTTP-date clamps to zero:
            ```python
            >>> from earthlens.base.http import _parse_retry_after
            >>> _parse_retry_after("5")
            5.0
            >>> _parse_retry_after(None) is None
            True
            >>> _parse_retry_after("soon") is None
            True
            >>> _parse_retry_after("-1") is None
            True
            >>> _parse_retry_after("Fri, 31 Dec 1999 23:59:59 GMT")
            0.0

            ```
    """
    if not value:
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        pass
    else:
        return seconds if seconds >= 0 else None
    try:
        target = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if target is None:
        return None
    now = dt.datetime.now(tz=target.tzinfo)
    return max(0.0, (target - now).total_seconds())


def redact_url(url: str) -> str:
    """Return `scheme://host` for logging, hiding any secret in the URL.

    Retry warnings must never echo the full request URL: some backends
    carry a credential in the URL itself — a path segment (FIRMS
    `MAP_KEY`), a query parameter (NREL `api_key`, WDPA `?token=`), or
    userinfo (`user:pass@host`). Everything but the (non-secret) scheme
    and host is dropped, so only `scheme://host` reaches the log.

    Args:
        url: The request URL.

    Returns:
        `"scheme://host"`, or `"<url>"` when the input has no scheme/host.

    Examples:
        - The path, query, and userinfo — where secrets ride — are
          stripped:
            ```python
            >>> from earthlens.base.http import redact_url
            >>> redact_url("https://firms.example/api/SECRETKEY/area?x=1")
            'https://firms.example'
            >>> redact_url("https://user:pass@host/p")
            'https://host'

            ```
    """
    parts = urlsplit(url)
    if not parts.scheme or not parts.hostname:
        return "<url>"
    return f"{parts.scheme}://{parts.hostname}"


def _check_magic(path: Path, magic: bytes | tuple[bytes, ...], url: str) -> None:
    """Raise unless the file at `path` starts with one of the `magic` prefixes.

    A provider that reports failure in the *body* while still returning a
    `200` (an ERDDAP error page, a portal's HTML login redirect) would
    otherwise be written out under a `.nc`/`.tif` name and only fail much
    later, when something tries to open it. Checking the leading bytes turns
    that into an immediate, readable error at the download site.

    Args:
        path: The just-written file (typically the `.part` temp).
        magic: One byte prefix, or a tuple of acceptable prefixes.
        url: The source URL, redacted before it reaches the message.

    Raises:
        ValueError: When the file starts with none of the prefixes — the
            message carries the size and the first bytes actually seen — or
            when `magic` is an empty sequence, which is a caller error.

    Examples:
        - A NetCDF-3 body passes the classic `CDF` check:
            ```python
            >>> from pathlib import Path
            >>> from tempfile import TemporaryDirectory
            >>> from earthlens.base.http import _check_magic
            >>> with TemporaryDirectory() as tmp:
            ...     nc = Path(tmp) / "grid.nc"
            ...     _ = nc.write_bytes(b"CDF\\x01rest-of-the-file")
            ...     _check_magic(nc, (b"CDF", b"\\x89HDF"), "https://host/grid.nc")

            ```
        - An HTML error page served as a `.nc` is rejected, and the message
          names the host and shows what arrived:
            ```python
            >>> from pathlib import Path
            >>> from tempfile import TemporaryDirectory
            >>> from earthlens.base.http import _check_magic
            >>> with TemporaryDirectory() as tmp:
            ...     nc = Path(tmp) / "grid.nc"
            ...     _ = nc.write_bytes(b"<html>error</html>")
            ...     _check_magic(nc, b"CDF", "https://host/grid.nc?token=secret")
            Traceback (most recent call last):
                ...
            ValueError: https://host returned a body that does not start with b'CDF' (18 bytes, starts b'<html>error</html>'). The server likely returned an error page or a redirect instead of the file.

            ```
    """
    options = (magic,) if isinstance(magic, bytes) else tuple(magic)
    if not options:
        # No prefixes to check against is a caller bug, not a bad download —
        # say which rather than dying inside `max()` on an empty sequence.
        raise ValueError(
            "expect_magic was an empty sequence; pass at least one byte "
            "prefix, or None to skip the check entirely."
        )
    with open(path, "rb") as handle:
        head = handle.read(max(max(len(m) for m in options), 24))
    if any(head.startswith(m) for m in options):
        return
    size = path.stat().st_size
    raise ValueError(
        f"{redact_url(url)} returned a body that does not start with "
        f"{magic!r} ({size} bytes, starts {head[:24]!r}). The server likely "
        f"returned an error page or a redirect instead of the file."
    )


def _progress_total(headers: Any) -> int | None:
    """Return the download progress-bar total from response headers.

    Uses `Content-Length` only when it actually describes the bytes the
    caller will receive. Four things disqualify it:

    * a `Content-Encoding` other than `identity` — the header reports the
      *compressed* size while `iter_content` yields *decompressed* bytes;
    * a `Transfer-Encoding` — RFC 9110 §6.3 requires a recipient to ignore
      `Content-Length` when one is present, and urllib3 does, so the header
      describes nothing the stream will match;
    * a duplicated header whose comma-joined values disagree;
    * a value that is absent, empty, or not ASCII digits.

    In any of those cases the total is `None`: the progress bar runs
    unbounded and callers that verify a length know not to.

    This is the single source of "how big is this body", so a wrong answer
    here becomes a wrong length check rather than only a wrong bar.

    Args:
        headers: The response headers mapping.

    Returns:
        int | None: The byte total the body will deliver, or `None` when the
        headers do not determine one.

    Examples:
        - A plain unencoded body reports its length:
            ```python
            >>> from earthlens.base.http import _progress_total
            >>> _progress_total({"Content-Length": "22"})
            22

            ```
        - A chunked body has no usable length, even when the header is
          present and well-formed:
            ```python
            >>> from earthlens.base.http import _progress_total
            >>> _progress_total(
            ...     {"Content-Length": "22", "Transfer-Encoding": "chunked"}
            ... ) is None
            True

            ```
        - A duplicated header agreeing with itself is honoured; one that
          contradicts itself is not:
            ```python
            >>> from earthlens.base.http import _progress_total
            >>> _progress_total({"Content-Length": "22, 22"})
            22
            >>> _progress_total({"Content-Length": "22, 40"}) is None
            True

            ```
    """
    encoding = (headers.get("Content-Encoding") or "").strip().lower()
    if encoding and encoding != "identity":
        return None
    # RFC 9110 §6.3: a recipient MUST ignore `Content-Length` when a transfer
    # coding is present, and urllib3 does — the body is framed by the chunked
    # encoding, not by the header. Reading it anyway yields a number the stream
    # will not match, which a length check would then report as a truncation.
    coding = (headers.get("Transfer-Encoding") or "").strip().lower()
    if coding and coding != "identity":
        return None
    raw_length = headers.get("Content-Length")
    if raw_length is None:
        return None
    # A duplicated header arrives comma-joined. Identical values are the same
    # claim stated twice and are honoured; differing ones are a contradiction
    # no reader can resolve, so the total is unknown.
    parts = [part.strip() for part in str(raw_length).split(",")]
    if not parts or not all(parts):
        return None
    # `str.isdigit` accepts superscripts and other Unicode digit forms that
    # `int()` then rejects or reads differently; a header is ASCII.
    if not all(part.isascii() and part.isdigit() for part in parts):
        return None
    values = {int(part) for part in parts}
    if len(values) != 1:
        return None
    return values.pop()


def _default_user_agent() -> str:
    """Return the default `User-Agent`, `earthlens/{version}`.

    The version is read lazily from the installed package metadata so
    importing this module never triggers a circular import against
    the `earthlens.core` package surface. The string is deliberately **non-Mozilla**:
    the DIGITAL.CSIC Anubis anti-bot wall (SPEIbase) blocks browser-like
    `User-Agent`s, and several upstreams throttle the bare python-requests
    default.

    Returns:
        The default agent string, e.g. `"earthlens/0.10.0"` (or
        `"earthlens/unknown"` when the package metadata is unavailable).
    """
    from earthlens.core import __version__

    return f"earthlens/{__version__}"


def prefer_ipv4() -> None:
    """Make every urllib3-based request in this process skip AAAA records.

    urllib3 asks `getaddrinfo` for `AF_UNSPEC` — both IPv4 (A) and IPv6 (AAAA)
    addresses — only while `urllib3.util.connection.HAS_IPV6` is true. Setting
    it false narrows resolution to `AF_INET`, so a connection only ever tries
    an IPv4 address.

    This exists for a host reached over a network with no IPv6 egress, where a
    resolved AAAA connects into a dead route and raises
    `OSError: [Errno 101] Network is unreachable` (`ENETUNREACH`) with no IPv4
    fallback — the failure mode of GitHub-hosted runners against the dual-stack
    Earthdata Login host `urs.earthdata.nasa.gov`. Forcing IPv4 drops the AAAA
    from consideration, so the dead route is never dialled.

    The switch is a `urllib3` module global, so it is **process-wide**: it
    affects every `requests` / `urllib3` connection made afterwards, not only
    the caller's. It is idempotent — calling it again is a no-op — and only
    ever removes IPv6, never restores it. Reach for it in one shared place (an
    auth path against a known dual-stack host), not per request.
    """
    import urllib3.util.connection as connection

    connection.HAS_IPV6 = False


_LoginResult = TypeVar("_LoginResult")


def is_network_unreachable(exc: BaseException | None) -> bool:
    """Return whether `exc`'s cause/context chain holds an `ENETUNREACH` error.

    A dead IPv6 route surfaces as `OSError: [Errno 101] Network is unreachable`
    wrapped several layers deep — `requests.ConnectionError` around urllib3's
    `NewConnectionError` around the `OSError`. This walks the `__cause__` /
    `__context__` chain (guarding against cycles) and reports whether any link
    is an `ENETUNREACH` `OSError`.

    The `isinstance` / `errno` check is the precise signal and is
    platform-correct (`errno.ENETUNREACH` resolves to the local value). It is
    backed by a text fallback for the common case where urllib3 embeds the
    errno in a `NewConnectionError` message rather than chaining the `OSError`;
    that fallback matches the platform errno tag (`[Errno 101]` on the Linux CI
    runners #926 targets) so an unrelated message that merely mentions an
    unreachable network cannot trip the process-wide, irreversible IPv4 flip
    downstream. The tag form is Unix-shaped and does not match a Windows
    `WinError`, but a bare Windows `OSError` is still caught by the errno check.

    Args:
        exc: The exception to inspect, or `None`.

    Returns:
        Whether an `ENETUNREACH` appears anywhere in the exception chain.
    """
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, OSError) and exc.errno == errno.ENETUNREACH:
            return True
        if f"[Errno {errno.ENETUNREACH}]" in str(exc):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def retry_login_forcing_ipv4(login: Callable[[], _LoginResult]) -> _LoginResult:
    """Run `login`, and on a dead IPv6 route force IPv4 and retry it once.

    `login` is called as-is first. If it fails with an `ENETUNREACH` — the
    dual-stack host resolved a AAAA that connects into a dead route, the #926
    failure on hosts with no IPv6 egress — `prefer_ipv4()` narrows the process
    to IPv4 and `login` is retried exactly once. Any other failure, and the
    retry's own failure, propagate unchanged.

    Forcing IPv4 only on an observed `ENETUNREACH` leaves IPv6 untouched on
    healthy dual-stack and IPv6-only networks, where the first call succeeds and
    the switch never fires.

    Args:
        login: A zero-argument callable that performs the login / dial and
            returns its result (e.g. an `earthaccess` auth handle or an
            authenticated session).

    Returns:
        Whatever `login` returns, from the first successful call or the retry.
    """
    try:
        return login()
    except Exception as exc:  # noqa: BLE001
        # Catch broadly so any ENETUNREACH shape is retried; all else re-raised.
        if not is_network_unreachable(exc):
            raise
        logger.warning(
            "Login hit a dead IPv6 route (ENETUNREACH); forcing IPv4 and "
            "retrying the dial once."
        )
        prefer_ipv4()
        return login()


def new_session() -> requests.Session:
    """Return the pooled transport `HttpClient` uses by default.

    A single indirection so the default transport is decided in one place
    rather than at 21 construction sites. A `requests.Session` keeps the
    TCP+TLS connection open across calls, which is the difference between one
    handshake per batch and one per request — and every backend that fetches
    many small files from one host pays that difference.

    Returns:
        requests.Session: A fresh pooled session.
    """
    import requests

    return requests.Session()


#: Per-thread session cache behind `thread_local_session`. A plain dict
#: on a `threading.local` so each thread gets its own sessions and never shares
#: one, keyed by caller so two providers do not end up on the same cookie jar.
_THREAD_SESSIONS = threading.local()


def thread_local_session(key: str) -> requests.Session:
    """Return this thread's pooled session for `key`, creating it on first use.

    For the download helpers that are *called* per item — one tile, one file,
    one REST page — rather than holding a client. Constructing a session inside
    such a helper pools nothing: each call gets a new connection, which is the
    handshake-per-request cost all over again. Caching one per thread fixes
    that without sharing a session between threads, which `requests` does not
    guarantee is safe. GHSL, for instance, pulls its tiles through
    `joblib.Parallel(prefer="threads")`, so each worker reuses its own
    connection across the tiles it handles.

    Args:
        key: Names the caller (e.g. `"ghsl"`). Sessions are cached per key so
            unrelated providers keep separate cookie jars and headers.

    Returns:
        requests.Session: The session for this thread and key.
    """
    cache = getattr(_THREAD_SESSIONS, "cache", None)
    if cache is None:
        cache = {}
        _THREAD_SESSIONS.cache = cache
    session = cache.get(key)
    if session is None:
        session = new_session()
        cache[key] = session
    return session


def reset_thread_local_sessions() -> None:
    """Drop this thread's cached sessions.

    The cache outlives any one request, so a caller that has swapped the
    transport underneath it needs a way to make the next
    `thread_local_session` call rebuild, rather than hand back a session
    built against the previous one.
    """
    _THREAD_SESSIONS.cache = {}


class RequestsGet:
    """Session-like adapter routing every call through the `requests` module.

    Passed as `HttpClient(session=RequestsGet())` by the backends that want a
    fresh connection per call (no pooled `requests.Session`) rather than
    connection reuse. It re-imports `requests` on every call so it dispatches
    through whatever `requests` is current — a test that monkeypatches
    `requests.get` (under any import alias; they all reference the one module)
    or injects a fake `requests` module via `sys.modules` still drives the
    transport. One shared class instead of the shim re-declared verbatim in a
    dozen backends.

    Each call fills in a default `timeout` (`DEFAULT_TIMEOUT`) when the caller
    omits one, so a bare `RequestsGet().get(url)` cannot hang indefinitely; an
    explicit `timeout=` (including the `None` that `HttpClient` passes for "no
    timeout") is left untouched.
    """

    def get(self, url: str, **kwargs: Any) -> Any:
        """Issue a `GET` via the current `requests.get`."""
        import requests

        kwargs.setdefault("timeout", DEFAULT_TIMEOUT)
        return requests.get(url, **kwargs)  # nosec B113 - default timeout applied above

    def post(self, url: str, **kwargs: Any) -> Any:
        """Issue a `POST` via the current `requests.post`."""
        import requests

        kwargs.setdefault("timeout", DEFAULT_TIMEOUT)
        return requests.post(url, **kwargs)  # nosec B113 - default timeout applied above


class HttpClient:
    """Reusable HTTP transport: session, headers, timeout, retry, download.

    Wraps a `requests.Session`, attaching default headers (a
    non-Mozilla `User-Agent` and `Accept-Encoding: gzip, deflate`) to
    every request and applying a shared timeout. The verbs
    (`get`, `post`, `request`) route through a
    `Retry-After`-aware back-off loop; `get_json` decodes the JSON
    body and `download` streams a response to disk. Both the
    session and the sleep function are injectable so the client is fully
    unit-testable without a live network.

    Default headers set at construction are merged with (and overridden
    by) any per-request `headers=`, so a backend expresses its quirks —
    openaq's `X-API-Key`, a descriptive osm contact `User-Agent` — without
    subclassing.

    Attributes:
        timeout: Per-request timeout in seconds — a single float, or a
            `(connect, read)` pair bounding the two phases separately.
        max_retries: Maximum retries on a retryable status before raising.
        backoff_factor: Base seconds for exponential back-off when no
            `Retry-After` header is present.
        status_forcelist: HTTP statuses that trigger a retry.
        max_backoff: Ceiling in seconds on any single retry wait.
        retry_on_exceptions: Transport exception types that trigger a retry.
        connect_retries: Retry budget for connect-phase failures.
        read_retries: Retry budget for read-phase failures.
        retry_unsafe_methods: Whether a read-phase failure may replay a
            non-idempotent verb such as `POST`.
        raise_for_status: Whether the final response is `raise_for_status`-ed.
        min_interval: Minimum seconds between consecutive requests.

    Examples:
        - The default agent is non-Mozilla and version-stamped:
            ```python
            >>> from earthlens.base.http import HttpClient
            >>> HttpClient().default_headers["User-Agent"].startswith("earthlens/")
            True

            ```
    """

    def __init__(
        self,
        *,
        session: requests.Session | None = None,
        user_agent: str | None = None,
        headers: dict[str, str] | None = None,
        timeout: Timeout = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_factor: float = DEFAULT_BACKOFF_FACTOR,
        status_forcelist: tuple[int, ...] = DEFAULT_STATUS_FORCELIST,
        max_backoff: float | None = DEFAULT_MAX_BACKOFF,
        retry_on_exceptions: tuple[type[BaseException], ...] | None = None,
        connect_retries: int | None = None,
        read_retries: int | None = DEFAULT_READ_RETRIES,
        retry_unsafe_methods: bool = False,
        retry_predicate: Callable[[requests.Response], bool] | None = None,
        raise_for_status: bool = True,
        min_interval: float = 0.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Build a client with default headers, timeout, and retry policy.

        Args:
            session: An existing `requests.Session` to reuse.
                Defaults to a fresh session. Injectable so tests can
                supply a fake transport.
            user_agent: The default `User-Agent` header value. Defaults
                to `earthlens/{version}` (non-Mozilla by design; see
                `_default_user_agent`).
            headers: Extra default headers merged onto every request
                (e.g. `{"X-API-Key": ...}`). Override per call with a
                request-level `headers=`.
            timeout: Per-request timeout in seconds — a single float bounds
                both the connect and read phases, or pass a `(connect, read)`
                pair to bound them separately (a short connect budget fails a
                dead host fast without shortening the read budget).
            max_retries: Maximum retries on a retryable status before the
                last response's error is raised.
            backoff_factor: Base seconds for exponential back-off when a
                response carries no `Retry-After` header.
            status_forcelist: HTTP statuses that trigger a retry.
            max_backoff: Ceiling in seconds on any single retry wait, so a
                large `Retry-After` cannot pin the thread indefinitely.
                `None` disables the cap.
            retry_on_exceptions: Exception types that also trigger a retry
                when raised by the transport. `None` (the default) uses
                `DEFAULT_RETRY_EXCEPTIONS` — a refused or reset
                connection, a timeout, a body truncated mid-stream — and is
                what selects the strict policy: the never-retry list applies
                and `connect_retries` takes its small default. Passing any
                tuple, including an equal-valued one, means the caller owns
                the policy: nothing is vetoed and `connect_retries` follows
                `max_retries`. Pass `()` to retry on status only.
            connect_retries: Retries allowed for a failure in the connect
                phase, counted separately from `read_retries`. `None` (the
                default) resolves to `DEFAULT_CONNECT_RETRIES` while
                the client uses the default exception set — a host that will
                not accept a connection rarely starts doing so within a
                back-off window — and to `max_retries` when the caller
                supplied its own `retry_on_exceptions`, since that caller
                already chose how hard to try.
            read_retries: Retries allowed for a failure after the connection
                was established — a reset mid-response, a read timeout, a
                truncated body. `None` (the default) means `max_retries`.
                This is the transient case a retry actually helps.
            retry_unsafe_methods: Whether a *read*-phase failure may replay a
                non-idempotent verb. `False` (the default) replays only the
                methods in `IDEMPOTENT_METHODS`, because a response
                that broke after the request was delivered may already have
                been acted on, so replaying a `POST` risks a double
                submission. Connect-phase failures are replayed for any
                method regardless, since the request was never delivered.
            retry_predicate: An optional callback `(response) -> bool`
                that, when it returns `True`, marks a response retryable
                even if its status is not in `status_forcelist` (e.g. a
                `200` whose body signals a rate-limit).
            raise_for_status: Whether to call `raise_for_status` on the
                final response. `False` returns the response unraised so
                the caller can inspect the status itself (e.g. to redact a
                secret-bearing URL from the error, or to branch on a
                `4xx`). Overridable per request.
            min_interval: Minimum seconds between consecutive requests
                (a proactive client-side rate limit). `0.0` (default)
                disables throttling.
            clock: Monotonic clock used for the `min_interval` throttle.
                Injectable so tests drive it deterministically.
            sleep: The sleep function used between retries and for the
                throttle. Defaults to `time.sleep`; injectable so
                tests run without real delays.
        """
        self._session = session if session is not None else new_session()
        self._user_agent = user_agent or _default_user_agent()
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor
        self.status_forcelist = tuple(status_forcelist)
        self.max_backoff = max_backoff
        # `None` means "use the default set" — an explicit sentinel rather than
        # an identity test against the constant, so a caller who re-spells the
        # same tuple, or writes `DEFAULT_RETRY_EXCEPTIONS + (Extra,)`, gets the
        # behaviour the value implies instead of one that depends on which
        # object it is.
        self._default_retry_set = retry_on_exceptions is None
        self.retry_on_exceptions = tuple(
            DEFAULT_RETRY_EXCEPTIONS
            if retry_on_exceptions is None
            else retry_on_exceptions
        )
        # The small connect budget is a property of the *default* policy. A
        # caller that brought its own `retry_on_exceptions` already chose how
        # hard to try, and silently capping its `max_retries` for one phase
        # would change a number it set deliberately.
        if connect_retries is not None:
            self.connect_retries = connect_retries
        elif self._default_retry_set:
            self.connect_retries = DEFAULT_CONNECT_RETRIES
        else:
            self.connect_retries = max_retries
        self.read_retries = max_retries if read_retries is None else read_retries
        self.retry_unsafe_methods = retry_unsafe_methods
        self._retry_predicate = retry_predicate
        self.raise_for_status = raise_for_status
        self.min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._last_request: float | None = None
        self._throttle_lock = threading.Lock()
        self._default_headers: dict[str, str] = {
            "User-Agent": self._user_agent,
            "Accept-Encoding": "gzip, deflate",
        }
        if headers:
            self._default_headers.update(headers)
        # `_default_headers` stamps the client's own `gzip, deflate` above and
        # then lets the caller's headers overwrite it, so afterwards the two are
        # indistinguishable. `download()` places an `identity` default
        # *underneath* a caller's choice and has to know which it is looking at,
        # so the distinction is recorded here while it still exists.
        self._accept_encoding_is_explicit: bool = any(
            key.lower() == "accept-encoding" for key in (headers or {})
        )

    @property
    def default_headers(self) -> dict[str, str]:
        """Return a copy of the headers merged onto every request."""
        return dict(self._default_headers)

    @property
    def session(self) -> requests.Session:
        """Return the underlying `requests.Session`."""
        return self._session

    def _merge_headers(self, headers: dict[str, str] | None) -> dict[str, str]:
        """Merge per-request `headers` over the client's defaults."""
        merged = dict(self._default_headers)
        if headers:
            merged.update(headers)
        return merged

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: Timeout | None = None,
        raise_for_status: bool | None = None,
        **kwargs: Any,
    ) -> requests.Response:
        """Send one request with the default headers, timeout, and retry.

        Args:
            method: HTTP verb (`"GET"`, `"POST"`, ...).
            url: Absolute request URL.
            headers: Per-request headers merged over the client defaults, and
                passed through verbatim. `download` adds only one header of its
                own, `Accept-Encoding: identity`, and only when neither this
                argument nor the constructor's `headers=` named it in any
                casing — the length check compares against bytes as delivered,
                which a transparently-encoded body would not match. Pass
                `{"Accept-Encoding": "gzip"}` to override that.

                A `Range` here is honoured as written: the response is accepted
                at its own `Content-Length`, and `download` does **not** check
                that the server returned the range you asked for.
            timeout: Per-request timeout override (seconds), as a single
                float or a `(connect, read)` pair. Defaults to the client's
                `timeout`.
            raise_for_status: Per-request override of the client's
                `raise_for_status` policy. `None` (default) uses the
                client setting.
            **kwargs: Extra keyword arguments forwarded to `requests`
                (`params`, `data`, `json`, `stream`, ...).

        Returns:
            requests.Response: The response (after `raise_for_status`
                unless it is disabled).

        Raises:
            requests.HTTPError: On a non-retryable error status, or after
                the retryable status is exhausted (when `raise_for_status`
                is on).
        """
        merged = self._merge_headers(headers)
        effective_timeout = self.timeout if timeout is None else timeout
        return self._request_with_retry(
            method,
            url,
            headers=merged,
            timeout=effective_timeout,
            raise_for_status=raise_for_status,
            **kwargs,
        )

    def get(self, url: str, **kwargs: Any) -> requests.Response:
        """Send a `GET` request. See `request` for arguments."""
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> requests.Response:
        """Send a `POST` request. See `request` for arguments."""
        return self.request("POST", url, **kwargs)

    def get_json(self, url: str, **kwargs: Any) -> Any:
        """Send a `GET` request and decode the JSON response body.

        Convenience over `get` for the REST endpoints that return
        JSON envelopes.

        Args:
            url: Absolute request URL.
            **kwargs: Keyword arguments forwarded to `get`
                (`params`, `headers`, `timeout`, ...).

        Returns:
            The parsed JSON body (typically a `dict` or `list`).

        Raises:
            requests.HTTPError: On a non-retryable error status, or after
                the retryable status is exhausted.
        """
        return self.get(url, **kwargs).json()

    def stream(self, url: str, **kwargs: Any) -> requests.Response:
        """Send a streaming `GET` (`stream=True`), retry-wrapped.

        Returns the open response without consuming its body, so the
        caller can iterate `iter_content`. Retries follow the same
        `Retry-After`/back-off policy as the other verbs; the retry
        decision reads only the status line, never the body.

        A body that breaks **after** this returns is therefore the
        caller's to handle: the iteration happens outside the retry loop,
        so a `ChunkedEncodingError` raised mid-stream escapes it. The
        default transport retry covers the non-streaming verbs, whose
        bodies `requests` materialises inside the loop, and
        `download`, which owns its own. A caller streaming a large
        body that needs the same protection should use `download`
        or re-request on failure itself.

        Args:
            url: Absolute request URL.
            **kwargs: Keyword arguments forwarded to `get`.

        Returns:
            requests.Response: The open streaming response.
        """
        return self.get(url, stream=True, **kwargs)

    def _stream_to_file(
        self,
        response: requests.Response,
        dest: Path,
        *,
        chunk: int,
        progress: bool,
        desc: str,
    ) -> None:
        """Write a streaming response's body to `dest` with a `tqdm` bar.

        Args:
            response: The open streaming response.
            dest: The file to write (typically a temp `.part` path).
            chunk: Streaming block size in bytes.
            progress: Whether to show the progress bar.
            desc: The bar label (the final file name).
        """
        total = _progress_total(response.headers)
        bar = tqdm(
            total=total,
            unit="B",
            unit_scale=True,
            unit_divisor=1024,
            disable=not progress,
            desc=desc,
        )
        try:
            with open(dest, "wb") as handle:
                for block in response.iter_content(chunk_size=chunk):
                    if block:
                        handle.write(block)
                        bar.update(len(block))
        finally:
            bar.close()

    def _append_resumed_body(
        self,
        response: requests.Response,
        dest: Path,
        *,
        overlap_at: int,
        overlap: int,
        total: int,
        chunk: int,
        progress: bool,
        desc: str,
    ) -> None:
        """Check the re-sent overlap against the staged file, then append.

        The overlap is read and compared **before the file is opened for
        writing**, so a server whose body does not match the bytes already on
        disk cannot modify the staging file at all. That ordering is the
        guarantee: every other resume gate compares one server claim against
        another, and a server that derives a truthful `Content-Range` from the
        request while streaming a different slice satisfies all of them.

        Args:
            response: The open `206` response, positioned at `overlap_at`.
            dest: The staging file holding the bytes downloaded so far.
            overlap_at: Offset the re-sent window starts at.
            overlap: Length of that window.
            total: The object's complete length, for the progress bar.
            chunk: Streaming block size in bytes.
            progress: Whether to show the progress bar.
            desc: The bar label.

        Raises:
            _ResumeRefused: When the body ends inside the overlap, when the
                overlap does not match the staged bytes, or when the staging
                file cannot be read back for a non-deterministic reason.
            OSError: For a deterministic filesystem refusal (a full disk, a
                read-only mount), which a restart would hit again.
        """
        blocks = response.iter_content(chunk_size=chunk)
        head = bytearray()
        remainder = b""
        for block in blocks:
            if not block:
                continue
            wanted = overlap - len(head)
            head.extend(block[:wanted])
            if len(head) >= overlap:
                remainder = block[wanted:]
                break
        if len(head) < overlap:
            raise _ResumeRefused(
                f"the resumed body ended after {len(head):,} bytes, inside the "
                f"{overlap:,}-byte overlap"
            )

        try:
            with open(dest, "rb") as handle:
                handle.seek(overlap_at)
                staged = handle.read(overlap)
        except OSError as exc:
            if exc.errno in _DETERMINISTIC_OS_ERRNOS:
                raise
            raise _ResumeRefused(
                f"the staged file could not be read back: {exc}"
            ) from exc
        if bytes(head) != staged:
            raise _ResumeRefused(
                f"the re-sent {overlap:,}-byte overlap at {overlap_at:,} does "
                f"not match the staged bytes; the server is not serving the "
                f"representation this transfer started on"
            )

        resume_at = overlap_at + overlap
        bar = tqdm(
            total=total,
            initial=resume_at,
            unit="B",
            unit_scale=True,
            unit_divisor=1024,
            disable=not progress,
            desc=desc,
        )
        try:
            with open(dest, "r+b") as handle:
                # `resume_at` is this call's own byte count for this file, so
                # the seek already lands at its end. The truncate states that
                # invariant rather than guarding a reachable state: were the
                # staged file ever longer, appending after it would leave a gap
                # no size check could see.
                handle.truncate(resume_at)
                handle.seek(resume_at)
                if remainder:
                    handle.write(remainder)
                    bar.update(len(remainder))
                for block in blocks:
                    if block:
                        handle.write(block)
                        bar.update(len(block))
        finally:
            bar.close()

    def download(
        self,
        url: str,
        dest: str | Path,
        *,
        chunk: int = DEFAULT_CHUNK_SIZE,
        progress: bool = True,
        atomic: bool = True,
        expect_magic: bytes | tuple[bytes, ...] | None = None,
        headers: dict[str, str] | None = None,
        timeout: Timeout | None = None,
        resume: bool = False,
        verify_length: bool = True,
        **kwargs: Any,
    ) -> Path:
        """Stream `url` to `dest` atomically, optionally showing a `tqdm` bar.

        Absorbs the chunk-loop the streamed-download backends each
        re-implement: streams with `stream=True`, sizes a progress bar
        from `Content-Length` when present, and writes 1 MiB blocks. When
        `atomic` (the default) it writes to a sibling `<dest>.part` and
        renames on success, and it removes the temp on any failure — so a
        crashed or interrupted download never leaves a truncated `dest`.
        The whole download is retry-wrapped: a status in `status_forcelist`
        or an exception in `retry_on_exceptions` retries the attempt (after
        cleaning the temp), honouring the `Retry-After`/back-off policy.

        By default every attempt reads the object **once, whole**, and the body
        is verified after the fact: a response that advertised a
        `Content-Length` must deliver exactly that many bytes, and a short read
        is retried from the start. Pass `resume=True` to let a retry continue a
        broken transfer instead of re-reading it; see that argument.

        Args:
            url: Absolute request URL.
            dest: Output file path. Parent directories are created.
            chunk: Streaming block size in bytes (default 1 MiB).
            progress: Show a `tqdm` progress bar. `False` (or a
                non-interactive / test context) suppresses it.
            atomic: Write to `<dest>.part` then rename on success, cleaning up
                the temp on failure — so a crashed download never leaves a
                truncated `dest` and never removes an existing one. Keep this on
                (the default) whenever an existing `dest` must survive a failed
                attempt. `False` streams straight into `dest`, which is opened
                `"wb"` and therefore **truncated up front**: a mid-stream failure
                leaves `dest` short, and any previous contents are gone. The
                failure path does not additionally delete it, but that is damage
                limitation, not a guarantee — `atomic=False` is only appropriate
                when `dest` is known to be disposable. The length check below
                runs in both modes; under `atomic=False` a failed check leaves
                the caller-owned `dest` short, because there is no staging file
                to discard.

                Two calls downloading the same `dest` concurrently share one
                `<dest>.part` and will interleave into it. Serialising that is
                the caller's job.
            expect_magic: One or more byte prefixes the body must start with
                (e.g. `b"CDF"` / `b"\\x89HDF"` for NetCDF). A body that starts
                with none of them raises `ValueError` and the partial write is
                discarded, so an HTML error page served with a 200 status never
                lands as a `.nc`. `None` (the default) skips the check.
            headers: Per-request headers merged over the client defaults.
            timeout: Per-request timeout override (seconds), as a single
                float or a `(connect, read)` pair — the latter fails a dead
                host on the short connect budget without shortening the long
                read budget a large download needs.
            resume: Continue a broken transfer with a ranged request instead
                of re-reading the object, when — and only when — the server has
                proved it can be done safely. Off by default; the whole-object
                path above is unchanged for every caller that does not opt in.
                It requires `verify_length=True`, the default — the pair
                `resume=True, verify_length=False` raises `ValueError`.

                Three things make it inert, silently, so they are listed
                together. It requires staging, so it does nothing under
                `atomic=False` unless `expect_magic` forces staging back on:
                resuming means keeping a partial file between attempts, and
                that is only safe in the private `<dest>.part` this method
                owns, never in a caller-supplied `dest` that a failed attempt
                must not damage. It stands down when a `Range` is already
                present in the merged headers — including one set on the
                client, which disables resume for every call on it — because a
                caller who owns the object boundaries should not have ours
                added on top. And a leg only arms once more than
                `_RESUME_OVERLAP` bytes have been banked since the previous leg
                started, because a leg that gains less than the overlap it
                re-fetches costs more than it saves.

                On a leg `download` also overrides two headers rather than
                merging under them: `Accept-Encoding: identity`, because a
                coded reply would make the byte offsets mean something else,
                and `If-Range`, which must name the representation the transfer
                anchored on. This is the one place caller headers are not
                honoured verbatim. A leg is likewise exempt from
                `status_forcelist` and from any `retry_predicate`: both are
                written against whole-object responses, and neither can judge —
                or even parse — a `206` fragment of one. The refusal gates
                below are the leg's own check in their place.

                A resumed request is only *attempted* when the first response
                was a `200` that advertised `Accept-Ranges: bytes`, a known
                `Content-Length`, no content coding, and a **strong** `ETag`
                (never `Last-Modified`, whose one-second resolution matches
                across a change made within the same second). It is only
                *appended* when the reply is a `206` whose `Content-Range`
                start, end and total all match what was asked for, whose `ETag`
                still names the anchored representation, and — the check none of
                the others can stand in for — whose first `_RESUME_OVERLAP`
                bytes re-send a window already on disk and match it byte for
                byte. Every other answer, a `200` with the whole body included,
                discards the staged bytes and re-reads the object; resume then
                stays off for the rest of the call.

                Only bytes *this call* wrote are ever built on, so a `.part`
                left by an earlier run is never treated as a prefix. The
                assembled file goes through the same length and `expect_magic`
                gates as a whole-object read.
            verify_length: Compare the bytes written against the
                `Content-Length` the response advertised, and raise
                `IncompleteDownloadError` on a mismatch. On by default.

                Pass `False` for a server that misreports the size of a body it
                generates on the fly, where the check would fail a download that
                is actually fine. This distrusts the advertised length in
                **both** directions: an over-long body — a mis-framed response,
                a spliced proxy body — is published too, because a length you
                do not believe cannot catch one. It also disables the salvage,
                whose whole proof is that same size equality. And it cannot be
                combined with `resume=True`, which is addressed by the length it
                distrusts: the pair raises `ValueError` before anything is sent.

                It is a separate switch from `Accept-Encoding` on purpose: a
                coded body already has no checkable length — the header counts
                encoded octets and the file counts decoded ones — so asking for
                `gzip` disables the check as a side effect, and that side effect
                should not be the only way to express the intent.
            **kwargs: Extra keyword arguments forwarded to `requests`.

        Returns:
            Path: The `dest` path the bytes were written to.

        Raises:
            ValueError: When `expect_magic` is given and the body does not
                start with any of the supplied prefixes, or when `resume=True`
                is combined with `verify_length=False` — the latter refused up
                front, before a parent directory is created or a request sent.
            UnsolicitedPartialContentError: When a `206` answers a request that
                carried no `Range` — the body is a fragment of the object, and
                repeating the request returns the same fragment, so this is
                raised rather than retried whatever the client's retry policy.
            IncompleteDownloadError: When the bytes written do not equal the
                `Content-Length` the response advertised. A short body is
                retried from the start; a long one, a repeat of the same byte
                count, a spent read or attempt budget, or a client that opted
                out of transport retry raises at once.
            requests.HTTPError: On an error status — `download` always
                calls `raise_for_status` (the client's `raise_for_status`
                flag governs the verb methods, not `download`; a file
                fetch never keeps an error body). Note the resulting
                `HTTPError` is itself subject to `retry_on_exceptions`:
                a client whose `retry_on_exceptions` includes a supertype
                of `requests.HTTPError` (e.g. `requests.RequestException`,
                as ghsl/glaciers pass) will **retry** an error status
                before raising it, mirroring their old download loops.
                This is also how a refused resume surfaces when the ranged
                reply carried an error status and the retry budget is spent:
                the status and `.response` reach the caller intact rather than
                being flattened into a transport error.
            requests.ConnectionError: When a resumed leg is refused, the retry
                budget is spent, and the ranged reply carried no error status
                to report in its place. A refusal with budget left never
                escapes at all: the staged bytes are discarded, the object is
                re-read whole, and resume stays off for the rest of the call.
            BaseException: Once the transport retry budget is spent, the last
                transport failure is re-raised as a fresh instance of its own
                type, with a message naming the attempt count and the largest
                byte count any attempt reached.
            OSError: From `mkdir`, the streaming write, `stat` or `replace`,
                unchanged. `RangeReadError` is never raised here.
        """
        if resume and not verify_length:
            # Contradictory, not merely risky. A resumed leg's `Range` end and
            # its `Content-Range` check are both derived from the advertised
            # total, and the length post-condition is the only thing that
            # proves the assembly reached it — `_resume_refusal` validates the
            # window the server claimed, never the bytes it delivered. Asking
            # to resume is asserting the total is trustworthy; asking to skip
            # the check is asserting it is not. Refuse rather than silently
            # publish a correct-prefix-but-short file.
            raise ValueError(
                "resume=True requires verify_length=True: a resumed transfer is "
                "addressed by the advertised Content-Length, so the length check "
                "is the only proof the assembled file is complete."
            )
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # `expect_magic` promises a rejected body is discarded, which is only
        # possible if `dest` has not been written yet — so a magic check forces
        # staging even when the caller passed `atomic=False`. Otherwise the
        # validation would run on a file that had already replaced a good one.
        staged = atomic or expect_magic is not None
        tmp = dest.with_name(dest.name + ".part") if staged else dest
        # Bytes of `tmp` that *this call* wrote and that a resumed request
        # may therefore build on. It is never seeded from a file found on
        # disk: a `.part` left by a killed run belongs to an unknown object,
        # and resuming onto it would publish a file assembled from two.
        banked = 0
        # Captured from the first response; frozen thereafter, so every leg
        # is checked against the representation the transfer started on.
        anchor: _ResumeAnchor | None = None
        # One strike. A server that answers a ranged request badly costs a
        # single extra attempt, never a restart/resume cycle.
        resume_off = not resume

        def discard_partial() -> None:
            """Remove the partial write, but never a caller-owned `dest`.

            When the write was staged (`atomic`, or a magic check forcing it)
            the partial lives at a private `<dest>.part`, so removing it is
            always safe. Otherwise the stream wrote straight to `dest`, which
            `_stream_to_file` has already truncated by opening it `"wb"` —
            deleting it as well would only turn a truncated file into a missing
            one, and would destroy a file this call never owned.

            An unlink that fails is logged and swallowed, never raised: this
            runs from every failure path, so a second error here would replace
            the real one on its way out.
            """
            nonlocal banked
            # Reset together: the count means "bytes of `tmp` this call
            # wrote", so it cannot outlive the file it describes.
            banked = 0
            if staged:
                # This runs from every failure path, including
                # `except BaseException`, and on Windows the unlink can raise
                # `PermissionError` when the handle has only just been released.
                # Removing the temp is a promise, but it must not become a
                # second failure that replaces the real one — so it is caught
                # and logged rather than suppressed silently, since the file it
                # promised to remove is still there.
                try:
                    tmp.unlink(missing_ok=True)
                except OSError as exc:
                    logger.debug(f"could not remove {tmp.name}: {exc}")

        merged = self._merge_headers(headers)
        # Header names are case-insensitive, and `_merge_headers` returns a
        # plain dict, so every test on them is folded explicitly.
        per_call = {key.lower() for key in (headers or {})}
        caller_sent_range = "range" in {key.lower() for key in merged}
        if "accept-encoding" not in per_call and not self._accept_encoding_is_explicit:
            # The length check below compares against the bytes as delivered, so
            # a transparently-encoded body would fail it. This sits *underneath*
            # the caller: a backend that asked for `gzip`, or for `identity` to
            # protect its own magic check, keeps what it asked for.
            merged["Accept-Encoding"] = "identity"
        effective_timeout = self.timeout if timeout is None else timeout
        attempt = 0
        # Per-kind accounting, as in `_request_with_retry`: a dead host should
        # not cost a large download six full connect attempts.
        spent = {"connect": 0, "read": 0}
        # The byte count the previous attempt reached. A second attempt landing
        # on the identical number is deterministic, not a transport blip.
        last_written: int | None = None
        best_written = 0
        # What the previous leg had banked, so per-leg progress is checkable.
        last_banked = 0
        if staged and tmp.exists():
            # Suppressed for the same reason as the salvage stat below: this is
            # a log line, and it runs before the first request, so a filesystem
            # blip here must not cost the whole download.
            with contextlib.suppress(OSError):
                logger.debug(
                    f"{redact_url(url)}: discarding a pre-existing "
                    f"{tmp.stat().st_size:,}-byte {tmp.name}"
                )

        def salvaged(expected: int | None) -> bool:
            """Whether the bytes on disk already are the whole object.

            A transfer can break after the last byte but before the stream
            frames its end. The equality is the entire proof, so this asks no
            question of the server and consults no retry policy. It also never
            raises: it is the first thing a transport handler runs, and an
            exception from inside a handler escapes past its own `try`.

            Args:
                expected: The length the response advertised, if any.

            Returns:
                bool: True when the staged file is exactly that long. False
                when the check is switched off, when the response advertised no
                length, when nothing is staged, and when the size cannot be
                read at all — an unprovable salvage is not a salvage, so the
                ordinary retry path takes over.
            """
            if not verify_length or expected is None or not tmp.exists():
                return False
            try:
                return tmp.stat().st_size == expected
            except OSError:
                # This runs as the FIRST statement of both transport `except`
                # handlers, and an exception raised inside a handler is not
                # caught by its own `try` — so an unguarded failure here would
                # leave `download` with the filesystem's errno instead of the
                # transport error, and with none of the retry budget spent.
                # Unprovable is not salvageable: fall through to the ordinary
                # retry path.
                return False

        def salvage_publishable(expected: int | None) -> bool:
            """Whether the staged bytes are the whole object *and* pass every gate.

            The salvage runs `expect_magic` itself rather than falling through to
            the publish. Without it a body that breaks after its last byte
            reaches `dest` through a weaker door than one that does not, so a
            200-served HTML error page whose `Content-Length` happens to match
            would land under a `.nc` name with the magic check never run.

            Args:
                expected: The length the response advertised, if any.

            Returns:
                bool: True when the file may be published as it stands.

            Raises:
                ValueError: When `expect_magic` is set and the staged body does
                    not start with one of the prefixes. The partial is discarded
                    first, exactly as on the whole-object path.
            """
            if not salvaged(expected):
                return False
            if expect_magic is not None:
                try:
                    _check_magic(tmp, expect_magic, url)
                except BaseException:
                    discard_partial()
                    raise
            return True

        while True:
            self._throttle()
            response: requests.Response | None = None
            expected_total: int | None = None
            status_wait: float | None = None
            # A resumed leg re-fetches `_RESUME_OVERLAP` bytes it already
            # holds, so `banked` must exceed the overlap for the leg to make
            # forward progress at all.
            resume_at = 0
            leg: _ResumeAnchor | None = None
            if (
                not resume_off
                and staged
                and anchor is not None
                and not caller_sent_range
                and _RESUME_OVERLAP < banked < anchor.total
                # Each leg re-fetches the overlap, so a leg that advanced less
                # than that cost more than it saved. Without this a server
                # dribbling a byte per leg burns the whole read budget
                # re-sending 64 KiB apiece, where a plain restart is cheaper.
                and banked - last_banked > _RESUME_OVERLAP
            ):
                resume_at, leg = banked, anchor
                last_banked = banked
            attempt_headers = merged
            if leg is not None:
                attempt_headers = {
                    **merged,
                    "Range": f"bytes={resume_at - _RESUME_OVERLAP}-{leg.total - 1}",
                    "If-Range": leg.etag,
                    # `Range` addresses the *encoded* representation while
                    # the staged count is of decoded bytes, so a coded reply
                    # would make the offsets mean different things.
                    "Accept-Encoding": "identity",
                }
            try:
                # Inside the retrying `try`: a failure here is a connect-phase
                # failure and must be retried like any other, which is why the
                # send and the body processing share one handler.
                response = self._send(
                    "GET",
                    url,
                    stream=True,
                    headers=attempt_headers,
                    timeout=effective_timeout,
                    **kwargs,
                )
                try:
                    # A resumed leg is exempt: `status_forcelist` and a
                    # `retry_predicate` are written against whole-object
                    # responses (the existing ones call `r.json()`), and handing
                    # one a `206` byte fragment would have it judge — or fail to
                    # parse — a slice of the object. The leg has its own gate.
                    retryable = leg is None and (
                        response.status_code in self.status_forcelist
                        or (
                            self._retry_predicate is not None
                            and self._retry_predicate(response)
                        )
                    )
                    if retryable and attempt < self.max_retries:
                        # Recorded, not slept on: the sleep happens after the
                        # `finally` below has released the streamed connection,
                        # rather than holding a socket open across the back-off.
                        status_wait = self._backoff_wait(
                            _parse_retry_after(response.headers.get("Retry-After")),
                            attempt,
                        )
                        logger.warning(
                            f"HTTP {response.status_code} on {redact_url(url)}; "
                            f"retry {attempt + 1}/{self.max_retries} after "
                            f"{status_wait:.1f}s"
                        )
                    else:
                        if leg is not None:
                            refusal = _resume_refusal(response, leg, resume_at)
                            if refusal is not None:
                                raise _ResumeRefused(refusal)
                            expected_total = leg.total
                            self._append_resumed_body(
                                response,
                                tmp,
                                overlap_at=resume_at - _RESUME_OVERLAP,
                                overlap=_RESUME_OVERLAP,
                                total=leg.total,
                                chunk=chunk,
                                progress=progress,
                                desc=dest.name,
                            )
                        else:
                            if response.status_code == 206 and not caller_sent_range:
                                raise UnsolicitedPartialContentError(
                                    f"{redact_url(url)} answered 206 to a request "
                                    "carrying no Range; the body is a fragment",
                                    response=response,
                                )
                            response.raise_for_status()
                            expected_total = _progress_total(response.headers)
                            if not resume_off and anchor is None and staged:
                                # Recorded before the body is read, so a break
                                # part-way through still leaves an anchor to
                                # resume against.
                                anchor = _arm_resume_anchor(response, expected_total)
                            self._stream_to_file(
                                response,
                                tmp,
                                chunk=chunk,
                                progress=progress,
                                desc=dest.name,
                            )
                        # One verification for both paths: a resumed file is
                        # published through the same size and magic gates as a
                        # whole-object read, never a weaker door.
                        written = tmp.stat().st_size
                        best_written = max(best_written, written)
                        if (
                            verify_length
                            and expected_total is not None
                            and written != expected_total
                        ):
                            raise IncompleteDownloadError(
                                f"{redact_url(url)} delivered {written:,} of "
                                f"{expected_total:,} advertised bytes",
                                written=written,
                                expected=expected_total,
                            )
                        if expect_magic is not None:
                            _check_magic(tmp, expect_magic, url)
                finally:
                    if response is not None:
                        response.close()
            except _ResumeRefused as exc:
                # Never re-armed for the rest of the call, so a server that
                # answers a ranged request badly costs exactly one extra
                # attempt rather than a restart/resume cycle.
                resume_off = True
                logger.warning(
                    f"{redact_url(url)}: refusing to resume ({exc}); discarding "
                    f"{banked:,} staged bytes and re-reading the whole object"
                )
                discard_partial()
                if attempt >= self.max_retries:
                    # A backstop, not the primary bound: `resume_off` already
                    # caps refusals at one per call. Without it the loop's
                    # termination would rest on that single flag, and a refusal
                    # would otherwise re-read the object with no budget left.
                    if response is not None and response.status_code >= 400:
                        # Report what the server actually said. Backends branch
                        # on `exc.response.status_code` to tell a missing
                        # granule (404/410) from a real failure, and a
                        # synthesised `ConnectionError` would both drop the
                        # status and reclassify a permanent error as transport.
                        response.raise_for_status()
                    raise requests.ConnectionError(
                        f"{redact_url(url)}: resume refused ({exc}) with no "
                        f"retry budget left after {attempt + 1} attempts"
                    ) from exc
                attempt += 1
                continue
            except UnsolicitedPartialContentError:
                # Deterministic: a server that volunteers partial content to a
                # Range-less request returns the same fragment next time.
                discard_partial()
                raise
            except IncompleteDownloadError as exc:
                over_delivered = (
                    exc.written is not None
                    and exc.expected is not None
                    and exc.written > exc.expected
                )
                if (
                    over_delivered
                    or not self.retry_on_exceptions
                    or exc.written == last_written
                    or spent["read"] >= self.read_retries
                    or attempt >= self.max_retries
                ):
                    discard_partial()
                    raise
                spent["read"] += 1
                last_written = exc.written
                logger.warning(
                    f"{redact_url(url)} delivered {exc.written:,} of "
                    f"{exc.expected:,} bytes; discarding and restarting, read "
                    f"retry {spent['read']}/{self.read_retries} "
                    f"(attempt {attempt + 1}/{self.max_retries})"
                )
                discard_partial()
                self._sleep(self._backoff_wait(None, attempt))
                attempt += 1
                continue
            except self.retry_on_exceptions as exc:
                if salvage_publishable(expected_total):
                    logger.debug(
                        f"{redact_url(url)} broke after the last byte; the "
                        f"{expected_total:,}-byte body is already complete"
                    )
                else:
                    kind = classify_transport_error(exc, strict=self._default_retry_set)
                    if kind is None:
                        # Deterministic - the next attempt reproduces it.
                        discard_partial()
                        raise
                    # `response is None` is exactly "the failure happened before
                    # a response object existed", which is the connect phase.
                    if kind == "connect" or (kind == "unknown" and response is None):
                        key, budget = "connect", self.connect_retries
                    else:
                        key, budget = "read", self.read_retries
                    if spent[key] >= budget or attempt >= self.max_retries:
                        discard_partial()
                        raise type(exc)(
                            f"{redact_url(url)} failed after {attempt + 1} "
                            f"attempts; best read {best_written:,} bytes"
                        ) from exc
                    spent[key] += 1
                    try:
                        staged_now = tmp.stat().st_size if tmp.exists() else 0
                    except OSError:
                        staged_now = 0
                    best_written = max(best_written, staged_now)
                    kept = 0
                    if not resume_off and staged and anchor is not None:
                        # Bank only what THIS attempt wrote: `_stream_to_file`
                        # truncated `tmp` before writing, so whatever is there
                        # now came from this call and from this representation.
                        size = staged_now
                        if _RESUME_OVERLAP < size < anchor.total:
                            kept = size
                    banked = kept
                    logger.warning(
                        f"{type(exc).__name__} ({kind}) on {redact_url(url)} after "
                        # The size on disk right now, never `best_written`: that
                        # is a high-water mark across attempts and outlives the
                        # file that produced it, so banking it would point a
                        # resumed request past the end of the staged file.
                        f"{staged_now:,} bytes; "
                        + (
                            f"keeping {kept:,} staged bytes to resume from, "
                            if kept
                            else "discarding and restarting, "
                        )
                        + f"{key} retry {spent[key]}/{budget} "
                        f"(attempt {attempt + 1}/{self.max_retries})"
                    )
                    if not kept:
                        discard_partial()
                    self._sleep(self._backoff_wait(None, attempt))
                    attempt += 1
                    continue
            except requests.RequestException:
                # Wider than the client's retry set on purpose: the salvage
                # issues no request and reads no header, so the caller's retry
                # policy is not the right gate - the size equality is the proof.
                if not salvage_publishable(expected_total):
                    discard_partial()
                    raise
                logger.debug(
                    f"{redact_url(url)} broke after the last byte; the "
                    f"{expected_total:,}-byte body is already complete"
                )
            except BaseException:
                discard_partial()
                raise
            if status_wait is not None:
                # The response is closed by now, so nothing is held open.
                self._sleep(status_wait)
                attempt += 1
                continue
            if staged:
                # Guard the rename too, so the "removes the temp on any
                # failure" promise holds if the final replace fails.
                try:
                    tmp.replace(dest)
                except BaseException:
                    discard_partial()
                    raise
            return dest

    def _throttle(self) -> None:
        """Sleep so consecutive requests are >= `min_interval` apart.

        A no-op when `min_interval` is `0`. Uses the injected monotonic
        `clock`, records the send time, and sleeps via the injected
        `sleep` so tests drive the rate limit deterministically.

        Held under a lock for the whole read-sleep-write sequence, so
        `min_interval` bounds the *aggregate* request rate rather than the
        rate per thread. Read-then-write without it is a race: every thread
        sees the same `_last_request`, each concludes the interval has
        elapsed, and they all fire together — the burst the limit exists to
        prevent.

        No backend shares one client across threads *today*: the three that
        thread (worldpop, ghsl, hdx, all `prefer="threads"`) build a fresh
        client inside each worker, and `_run_items` is a sequential loop. The
        lock is cheap and makes a shared client safe whenever one appears,
        rather than leaving a latent race for that change to trip over.
        """
        if self.min_interval <= 0:
            return
        with self._throttle_lock:
            if self._last_request is not None:
                remaining = self.min_interval - (self._clock() - self._last_request)
                if remaining > 0:
                    self._sleep(remaining)
            self._last_request = self._clock()

    def _backoff_wait(self, retry_after: float | None, attempt: int) -> float:
        """Compute one retry wait: `Retry-After` else exponential back-off.

        Applies the `max_backoff` ceiling and a non-negative floor.

        Args:
            retry_after: Parsed `Retry-After` seconds, or `None`.
            attempt: The zero-based attempt index.

        Returns:
            The clamped wait in seconds.
        """
        wait = (
            retry_after
            if retry_after is not None
            else self.backoff_factor * (2**attempt)
        )
        if self.max_backoff is not None:
            wait = min(wait, self.max_backoff)
        return max(0.0, wait)

    def _request_with_retry(
        self,
        method: str,
        url: str,
        *,
        raise_for_status: bool | None = None,
        **kwargs: Any,
    ) -> requests.Response:
        """Send one request, retrying statuses/exceptions with back-off.

        Retries while the attempt budget holds and either the response
        status is in `status_forcelist`, the `retry_predicate` marks the
        response retryable, or the transport raised one of
        `retry_on_exceptions`. Waits `Retry-After` seconds when present
        and numeric, otherwise `backoff_factor * 2**attempt` (capped by
        `max_backoff`). Honours the `min_interval` throttle before every
        send. Once non-retryable or exhausted, the response is
        `raise_for_status`-ed unless that is disabled, then returned.

        Args:
            method: HTTP verb.
            url: Absolute request URL.
            raise_for_status: Per-request override; `None` uses the
                client policy.
            **kwargs: Keyword arguments forwarded to the session.

        Returns:
            requests.Response: The final response.

        Raises:
            requests.HTTPError: On a non-retryable error status when
                `raise_for_status` is on.
            BaseException: The last transport exception, re-raised after
                the `retry_on_exceptions` budget is exhausted.
        """
        effective_raise = (
            self.raise_for_status if raise_for_status is None else raise_for_status
        )
        attempt = 0
        # Keyed by *budget*, not by classification: `connect` and `unknown`
        # draw on the same allowance, so counting them apart would let a request
        # alternating between the two spend it twice.
        spent = {"connect": 0, "read": 0}
        while True:
            self._throttle()
            try:
                response = self._send(method, url, **kwargs)
            except self.retry_on_exceptions as exc:
                kind = classify_transport_error(exc, strict=self._default_retry_set)
                if kind is None:
                    # Deterministic — the next attempt reproduces it exactly.
                    raise
                # An unidentified failure spends the cheap budget but is
                # replayed as cautiously as a read one.
                cheap = kind in {"connect", "unknown"}
                key = "connect" if cheap else "read"
                budget = self.connect_retries if cheap else self.read_retries
                # Two guards, not one: the per-kind budget shapes *which* failure
                # is worth repeating, and `max_retries` still caps the total, so
                # a request alternating between the two phases cannot make
                # `connect_retries + read_retries` attempts.
                if spent[key] >= budget or attempt >= self.max_retries:
                    raise
                # A *read* failure means the request was delivered and the
                # server may already have acted, so a non-idempotent verb is
                # replayed only when the caller vouches for it. Only a *connect*
                # failure is exempt, because it provably never arrived.
                if kind != "connect" and not (
                    self.retry_unsafe_methods or method.upper() in IDEMPOTENT_METHODS
                ):
                    logger.debug(
                        f"{type(exc).__name__} ({kind}) on {redact_url(url)}; not "
                        f"retrying a {method.upper()}: the request may have been "
                        f"delivered (pass retry_unsafe_methods=True if it is "
                        f"replay-safe)"
                    )
                    raise
                wait = self._backoff_wait(None, attempt)
                logger.warning(
                    f"{type(exc).__name__} ({kind}) on {redact_url(url)}; retry "
                    f"{spent[key] + 1}/{budget} after {wait:.1f}s"
                )
                self._sleep(wait)
                spent[key] += 1
                attempt += 1
                continue
            by_status = response.status_code in self.status_forcelist
            by_predicate = self._retry_predicate is not None and self._retry_predicate(
                response
            )
            if (
                by_status
                and response.status_code not in RETRY_AFTER_STATUS_CODES
                and not (
                    self.retry_unsafe_methods or method.upper() in IDEMPOTENT_METHODS
                )
            ):
                # `500` / `502` / `504` report that the server already had the
                # request, so replaying a non-idempotent verb risks the same
                # double submission the read-phase gate prevents. A `429` /
                # `503` / `413` is the server asking for a later attempt, which
                # is safe for any method.
                logger.debug(
                    f"HTTP {response.status_code} on {redact_url(url)}; not "
                    f"retrying a {method.upper()}: the server already had the "
                    f"request (pass retry_unsafe_methods=True if it is "
                    f"replay-safe)"
                )
                by_status = False
            # A `retry_predicate` is the caller inspecting the response and
            # saying "this one is not really a success" — often on a `200` whose
            # body carries a rate-limit. That is their judgement about their own
            # endpoint, so the verb gate does not overrule it.
            retryable = by_status or by_predicate
            if retryable and attempt < self.max_retries:
                retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                wait = self._backoff_wait(retry_after, attempt)
                logger.warning(
                    f"HTTP {response.status_code} on {redact_url(url)}; retry "
                    f"{attempt + 1}/{self.max_retries} after {wait:.1f}s"
                )
                # Release the (possibly streamed) connection before retrying;
                # a stream=True body is otherwise never consumed and its socket
                # leaks out of the pool.
                response.close()
                self._sleep(wait)
                attempt += 1
                continue
            if effective_raise:
                try:
                    response.raise_for_status()
                except requests.HTTPError:
                    # Close the final errored response too — for a streamed
                    # request the caller never receives it, so nothing else would.
                    response.close()
                    raise
            return response

    def _send(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        """Dispatch to the session's verb method, falling back to `request`.

        Routing `GET` to `session.get` (rather than a generic
        `session.request`) keeps drop-in fake transports that implement
        only `get()` working — the shape the migrated backends' tests use.

        Args:
            method: HTTP verb.
            url: Absolute request URL.
            **kwargs: Keyword arguments forwarded to the session call.

        Returns:
            requests.Response: The raw response (no status check).

        Raises:
            UpstreamUnavailableError: When the host sends the request to an outage
                page instead of answering it, so the page is never taken for data.
        """
        verb = getattr(self._session, method.lower(), None)
        if callable(verb):
            response = cast("requests.Response", verb(url, **kwargs))
        else:
            response = self._session.request(method, url, **kwargs)
        notice = outage_notice_url(response)
        if notice is not None:
            response.close()
            raise UpstreamUnavailableError(
                f"{urlsplit(url).hostname} is temporarily unavailable: "
                f"it redirects to {notice}"
            )
        return response


class IncompleteDownloadError(requests.ConnectionError):
    """A download finished with a body that did not match its advertised length.

    Raised when the bytes written do not equal the `Content-Length` the
    accepted response declared — in either direction. A short body is the
    common case (a connection that ended cleanly at the wrong place, or a
    server that under-sent its own claim); a long one means the stream and the
    header disagree about what the object is, which is no safer to publish.

    Derives from `requests.ConnectionError`, and so from `RequestException`
    and `OSError`, for two reasons: the failure *is* a transport outcome, and
    the providers' error-normalisation handlers already catch that family, so
    a truncated download reaches them as the network error it is rather than
    as an unfamiliar type that escapes their `except` clauses.

    Attributes:
        written: Bytes actually on disk when the mismatch was detected.
        expected: The length the response advertised.

    Examples:
        - The two sizes travel with the error, so a caller can decide:
            ```python
            >>> from earthlens.base.http import IncompleteDownloadError
            >>> err = IncompleteDownloadError("short body", written=8, expected=22)
            >>> err.written, err.expected
            (8, 22)

            ```
        - It is a `requests` transport error, so existing handlers catch it:
            ```python
            >>> import requests
            >>> from earthlens.base.http import IncompleteDownloadError
            >>> issubclass(IncompleteDownloadError, requests.RequestException)
            True
            >>> issubclass(IncompleteDownloadError, OSError)
            True

            ```
    """

    def __init__(
        self,
        *args: Any,
        written: int | None = None,
        expected: int | None = None,
        **kwargs: Any,
    ) -> None:
        """Record the two sizes alongside the usual `requests` error fields.

        Args:
            *args: Positional arguments forwarded to `requests.ConnectionError`.
            written: Bytes on disk when the mismatch was detected.
            expected: The length the response advertised.
            **kwargs: Keyword arguments forwarded to `requests.ConnectionError`.
        """
        super().__init__(*args, **kwargs)
        self.written = written
        self.expected = expected


class UnsolicitedPartialContentError(requests.HTTPError):
    """A `206` answered a request that carried no `Range` header.

    The body is a fragment of the object, not the object, so writing it would
    publish a partial file as a complete one. Repeating the request reproduces
    the same answer — a server that volunteers partial content does not stop
    doing so — which is why this is raised rather than retried, and why it is
    caught ahead of the retry policy rather than by it.

    Derives from `requests.HTTPError` because it is a verdict on the status
    line. Note that `HTTPError` is *not* a `ConnectionError`, so the transport
    retry set does not match it.

    Examples:
        - It is an HTTP-status error, not a transport one:
            ```python
            >>> import requests
            >>> from earthlens.base.http import UnsolicitedPartialContentError
            >>> issubclass(UnsolicitedPartialContentError, requests.HTTPError)
            True
            >>> issubclass(UnsolicitedPartialContentError, requests.ConnectionError)
            False

            ```
    """


class RangeReadError(Exception):
    """A ranged read failed at the transport level.

    Deliberately **not** an `OSError`. Container readers probe a file with
    `except OSError` around their structural reads, so a `requests` error -
    which does derive from `OSError` - would be swallowed and reported as a
    malformed container rather than as the HTTP failure it is.
    """


class HttpRangeFile(io.RawIOBase):
    """A seekable, read-only binary file over an HTTP URL, backed by `Range`.

    Implements just enough of the binary file protocol — `readinto`,
    `seek`, `tell`, `seekable`, `readable` — that the stdlib container
    readers accept it as a file object. That turns any range-serving URL
    into random-access storage, so a member can be pulled out of a
    multi-gigabyte remote archive without downloading the archive.

    The motivating case is a ZIP, which stores its central directory at
    the tail: `zipfile.ZipFile(HttpRangeFile(url).buffered())` reads the
    directory from the last few kilobytes and then inflates only the
    members asked for. Measured against an 8.84 GB Zenodo archive, the
    full member index costs 4 requests / 0.81 MB and one member a further
    2 requests / 2.1 MB — against 8.84 GB for the download-it-all
    alternative.

    Every read goes through the supplied `HttpClient`, so the
    retry / back-off / throttle / `User-Agent` policy is the one the rest
    of earthlens uses, and tests inject a fake session instead of a
    network.

    Two correctness guards matter and are enforced:

    * A server that **ignores** `Range` answers `200` with the whole
      body. Silently accepting that would mis-seek every later read (and
      quietly transfer the entire object), so a non-`206` reply raises.
    * A **compressed** transfer would return a byte count unrelated to
      the requested range, so `Accept-Encoding: identity` is sent on
      every read, overriding the client's default `gzip, deflate`.

    Attributes:
        url: The resolved (post-redirect) URL bytes are fetched from.
        size: Total object size in bytes.
        request_count: Range requests issued so far — for cost logging.
        bytes_read: Total bytes transferred so far — for cost logging.

    Examples:
        - Random access over a fake transport, no network:
            ```python
            >>> import io
            >>> import requests
            >>> from earthlens.base.http import HttpClient, HttpRangeFile
            >>> body = bytes(range(256))
            >>> class FakeSession:
            ...     headers = {}
            ...     def head(self, url, **kwargs):
            ...         r = requests.Response()
            ...         r.status_code = 200
            ...         r.url = url
            ...         r.headers["Content-Length"] = str(len(body))
            ...         return r
            ...     def get(self, url, **kwargs):
            ...         first, last = kwargs["headers"]["Range"][6:].split("-")
            ...         r = requests.Response()
            ...         r.status_code = 206
            ...         r._content = body[int(first) : int(last) + 1]
            ...         return r
            >>> handle = HttpRangeFile(
            ...     "https://example.org/blob", client=HttpClient(session=FakeSession())
            ... )
            >>> handle.size
            256
            >>> handle.seek(-4, io.SEEK_END)
            252
            >>> handle.read(4)
            b'\\xfc\\xfd\\xfe\\xff'
            >>> handle.request_count  # the HEAD that sized it, plus the read
            2

            ```
    """

    def __init__(
        self,
        url: str,
        *,
        client: HttpClient | None = None,
        size: int | None = None,
        timeout: Timeout | None = None,
    ) -> None:
        """Open the remote object and resolve its length.

        Args:
            url: The object URL. Redirects are followed once here and the
                final URL reused for every read, so a redirecting host is
                not re-negotiated on each range request.
            client: Transport to read through. Defaults to a fresh
                `HttpClient`. Inject one to share a session, carry
                auth headers, or supply a fake transport in tests.
            size: Total object size when the caller already knows it (e.g.
                from a catalog row). Skips the size probe entirely — one
                fewer round trip.
            timeout: Per-request timeout override in seconds — a single float
                or a `(connect, read)` pair — applied to the size probe and
                every read. The pair fails a dead host on the short connect
                budget without shortening the read budget a range read needs.

        Raises:
            ValueError: When the object's size cannot be determined —
                neither a `HEAD` `Content-Length` nor a `Content-Range`
                on a one-byte probe yielded a length, so no offset
                arithmetic is possible.
        """
        self._owns_client = client is None
        self._client = client if client is not None else HttpClient()
        self._timeout = timeout
        self._pos = 0
        self.request_count = 0
        self.bytes_read = 0
        self.url = url
        self.size = size if size is not None else self._probe_size(url)

    def _probe_size(self, url: str) -> int:
        """Resolve the object length, preferring `HEAD` over a byte probe.

        `HEAD` is one cheap round trip and is what a well-behaved static
        host answers. Some hosts reject it (`405`) or omit
        `Content-Length`, so the fallback is a `Range: bytes=0-0` `GET`
        whose `206` carries `Content-Range: bytes 0-0/<total>`. The
        fallback doubles as a range-support check: a host that cannot
        satisfy a one-byte range cannot back this file object at all.

        Args:
            url: The object URL, before redirects are followed.

        Returns:
            int: The total object size in bytes.

        Raises:
            ValueError: When neither route yields a length.
        """
        try:
            response = self._client.request(
                "HEAD",
                url,
                allow_redirects=True,
                # Same reason the reads send it: a host that negotiates gzip
                # would report the *compressed* length, and every range offset
                # would then be computed against the wrong total.
                headers={"Accept-Encoding": "identity"},
                timeout=self._timeout,
                raise_for_status=False,
            )
        except requests.RequestException:
            # A HEAD that fails still cost a round trip; count it so the stats
            # do not depend on whether the server answered.
            self.request_count += 1
            response = None
        else:
            self.request_count += 1
        if response is not None and response.ok:
            # Trust the redirect chain HEAD walked, so the reads skip it.
            self.url = response.url or url
            length = response.headers.get("Content-Length")
            if length is not None and length.isdigit():
                return int(length)

        probe = self._client.get(
            url,
            headers={"Range": "bytes=0-0", "Accept-Encoding": "identity"},
            timeout=self._timeout,
        )
        self.request_count += 1
        self.bytes_read += len(probe.content)
        self.url = probe.url or url
        match = _CONTENT_RANGE_TOTAL.search(probe.headers.get("Content-Range", ""))
        if match is None:
            raise ValueError(
                f"cannot determine the size of {redact_url(url)}: the server "
                f"returned neither a HEAD Content-Length nor a Content-Range "
                f"on a byte probe, so it cannot be read by range."
            )
        return int(match.group(1))

    def readable(self) -> bool:
        """Return `True` — the object is read-only but always readable."""
        return True

    def seekable(self) -> bool:
        """Return `True` — random access is the point of this file object."""
        return True

    def writable(self) -> bool:
        """Return `False` — a remote object is never written through this."""
        return False

    def tell(self) -> int:
        """Return the current byte offset (no request is issued)."""
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        """Move the read cursor without touching the network.

        Args:
            offset: Byte offset relative to `whence`.
            whence: `io.SEEK_SET` (0, from the start), `io.SEEK_CUR` (1,
                from the current position), or `io.SEEK_END` (2, from the
                end — a negative `offset` is the usual way to reach a
                container's trailing index).

        Returns:
            int: The new absolute offset. Seeking past the end is allowed (as
                for a local file); the next read simply returns nothing.

        Raises:
            ValueError: On an unknown `whence`.
            OSError: When the result would be a negative offset. That is caller
                arithmetic gone wrong, and silently flooring it to `0` would
                hand back the wrong bytes. `OSError` specifically, because
                container readers guard their structural probes with
                `except OSError` and a `ValueError` would escape that guard.
        """
        if whence == io.SEEK_SET:
            target = offset
        elif whence == io.SEEK_CUR:
            target = self._pos + offset
        elif whence == io.SEEK_END:
            target = self.size + offset
        else:
            raise ValueError(f"invalid whence {whence!r}; expected 0, 1 or 2.")
        if target < 0:
            # `OSError`, not `ValueError`: `zipfile` probes a small archive by
            # seeking back further than its length and guards that with
            # `except OSError`. A `ValueError` escapes the guard and surfaces as
            # a confusing seek error instead of "this is not a ZIP".
            raise OSError(
                errno.EINVAL,
                f"cannot seek to a negative offset ({target}); "
                f"whence={whence} offset={offset} against size {self.size}.",
            )
        self._pos = target
        return self._pos

    def readinto(self, buffer: Any) -> int:
        """Fill `buffer` from the current offset with a single ranged `GET`.

        The read is clamped to the object's end, so a caller asking for
        more than remains gets a short read rather than an error — the
        contract `io.BufferedReader` expects.

        Args:
            buffer: A writable buffer (`bytearray` / `memoryview`) to
                fill. Its length is the number of bytes requested.

        Returns:
            int: Bytes written into `buffer`; `0` at (or past) the end of
                the object.

        Raises:
            ValueError: When the server answers something other than
                `206 Partial Content` — it ignored the `Range` header, so
                the returned bytes are not the requested window and every
                subsequent offset would be wrong.
            RangeReadError: When the transport itself fails. Deliberately
                not an `OSError`, so a container reader's `except OSError`
                probe cannot swallow a live HTTP failure and report it as a
                malformed archive.
        """
        want = len(buffer)
        if want <= 0 or self._pos >= self.size:
            return 0
        last = min(self._pos + want, self.size) - 1
        try:
            response = self._client.get(
                self.url,
                headers={
                    "Range": f"bytes={self._pos}-{last}",
                    # The client's default `gzip, deflate` would make the body
                    # length unrelated to the requested window.
                    "Accept-Encoding": "identity",
                },
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            # `requests` errors derive from `OSError`, and container readers
            # such as `zipfile` swallow `OSError` while probing - which turns a
            # live 404 or 503 into "this file is not a ZIP". Re-raised as a
            # non-`OSError` so the real status reaches the caller.
            raise RangeReadError(
                f"range read of {redact_url(self.url)} failed: {exc}"
            ) from exc
        if response.status_code != 206:
            raise ValueError(
                f"{redact_url(self.url)} ignored the Range header "
                f"(status {response.status_code}, expected 206); it cannot be "
                f"read by range."
            )
        # Trust the offsets, not the reply length. A server that answers `206`
        # with more bytes than the range asked for would otherwise grow a
        # `bytearray` caller's buffer (assigning past its length is legal) and
        # advance `_pos` by the wrong amount, desyncing every later read.
        received = response.content
        data = received[:want]
        buffer[: len(data)] = data
        self.request_count += 1
        # The bytes that crossed the wire, not the window kept: an over-sending
        # server costs the full body and the stats should say so.
        self.bytes_read += len(received)
        self._pos += len(data)
        return len(data)

    def close(self) -> None:
        """Release the underlying transport.

        Only closes the session when this object created it; an injected
        client is the caller's to manage and may be shared with other readers.
        """
        if self._owns_client:
            # A fake transport injected by a test need not implement `close`.
            closer = getattr(self._client.session, "close", None)
            if callable(closer):
                closer()
        super().close()

    def buffered(
        self, buffer_size: int = DEFAULT_RANGE_BUFFER_SIZE
    ) -> io.BufferedReader:
        """Wrap this file in an `io.BufferedReader`.

        A container reader walks its index in many small reads, and one
        HTTP request per read would be pathological. Buffering coalesces
        them: reading a whole ZIP central directory costs a handful of
        requests instead of hundreds. Always read through this rather
        than the raw object.

        Args:
            buffer_size: Read-ahead buffer in bytes (default 1 MiB).

        Returns:
            io.BufferedReader: The buffered view over this file.

        Examples:
            - The buffered handle is what a container reader is given:
                ```python
                >>> import zipfile
                >>> from earthlens.base.http import HttpRangeFile
                >>> open_remote_zip = lambda url: zipfile.ZipFile(
                ...     HttpRangeFile(url).buffered()
                ... )
                >>> callable(open_remote_zip)
                True

                ```
        """
        return io.BufferedReader(self, buffer_size=buffer_size)
