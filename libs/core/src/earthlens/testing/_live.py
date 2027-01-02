"""Live-test results: name what went wrong, so nothing hides behind a skip.

A live `e2e` test depends on servers we do not run and on keys that may not be
configured. Each of those problems gets its own result instead of `SKIPPED`:

| Result           | Raised as                  | Meaning                               |
|------------------|----------------------------|---------------------------------------|
| `UNAVAILABLE`    | `UpstreamUnavailableError` | the server is down, or never answers  |
| `BLOCKED`        | `UpstreamBlockedError`     | the server refuses to serve us        |
| `NO CREDENTIALS` | `MissingCredentialsError`  | a key is not configured               |
| `FAILED`         | anything else              | a defect of ours, or a real change    |

The first three do not fail the pytest run; they are listed at its end and
written to the JUnit report as the `live_kind` / `live_reason` properties, which
`.github/scripts/assert_tests_ran.py` turns into warnings. A failure that only we
can repair, such as a rejected key, is marked `live_ours` and stays red.

- `classify_upstream` — which of our errors a third-party exception amounts to.
- `require_reachable` (and the `requires_host` marker) — probe a host once per
  session, and report it when it does not answer.
- `requires_credentials` — the marker for a test that needs a key.
- `raise_unavailable` / `raise_upstream` / `raise_public_endpoint` — for a test
  that judges the failure itself.

Split out of the former single-module `earthlens.testing`; import from
`earthlens.testing`, not from here.
"""

from __future__ import annotations

import re
import socket
import urllib.error
from collections.abc import Generator
from typing import NoReturn

import pytest

from earthlens.base import (
    AuthenticationError,
    MissingCredentialsError,
    UpstreamBlockedError,
    UpstreamError,
    UpstreamUnavailableError,
    exception_chain,
    outage_notice_url,
    response_status,
    status_in_message,
)
from earthlens.testing._tagging import tag_items_by_directory

# HTTP statuses that mean "the service, not the request, is the problem":
# 408 request timeout, 425 too early, and every 5xx. 429 is the service limiting
# us, so it is a block rather than an outage (`_BLOCKED_HTTP_STATUS`). 403 is
# deliberately excluded: it is ambiguous (a real auth/permission regression vs a
# public endpoint throttling a CI runner), and masking an auth failure in a gate
# is worse than an occasional throttle false-red — a throttled endpoint should
# return 429 or be handled by that test.
_TRANSIENT_HTTP_STATUS: frozenset[int] = frozenset({408, 425, 500, 502, 503, 504})
_BLOCKED_HTTP_STATUS = 429

# Substrings (matched case-insensitively) that mark an availability failure in a
# wrapped or third-party exception whose type/status we cannot read directly
# (GDAL/pyogrio CURL errors, object-store "Access Denied", DNS failures).
_TRANSIENT_SIGNATURES: tuple[str, ...] = (
    "empty reply from server",
    "gateway time-out",
    "gateway timeout",
    "service unavailable",
    "temporarily unavailable",
    "temporary failure in name resolution",
    "name or service not known",
    "failed to establish a new connection",
    "max retries exceeded",
    "connection reset",
    "connection aborted",
    "remote end closed connection",
    "read timed out",
    # SDKs whose connection failure is neither a `ConnectionError` nor a
    # `requests` error: aiohttp, DuckDB's httpfs, obspy's FDSN client,
    # dataretrieval, GDAL's curl, and botocore (connect or read timeout, then
    # a refused connection or failed lookup).
    "cannot connect to host",
    "could not connect to server",
    "no fdsn services could be discovered",
    "could not reach the service at",
    "connection timed out",
    "timeout on endpoint url",
    "could not connect to the endpoint url",
    # aiohttp, when the server cuts a download off.
    "response payload is not completed",
)

#: How GDAL reports an HTTP failure. It has no error class for one, only this
#: text; `0` means the server gave no answer at all.
_GDAL_STATUS = re.compile(r"http error code ?: (\d+)")

try:  # requests is a core dependency; the guard only keeps a bare import working
    import requests as _requests

    _NETWORK_EXC: tuple[type[BaseException], ...] = (
        _requests.exceptions.ConnectionError,
        _requests.exceptions.Timeout,
        ConnectionError,
        TimeoutError,
        urllib.error.URLError,
    )
except ImportError:  # pragma: no cover - requests is always present under test
    _NETWORK_EXC = (ConnectionError, TimeoutError, urllib.error.URLError)


def _verdict_from_link(link: Exception) -> tuple[UpstreamError | None, bool]:
    """Judge one exception of a chain.

    Args:
        link: The exception to judge, without looking at its cause.

    Returns:
        `(verdict, settled)` — the error it amounts to (or `None`), and whether
        the walk should stop here. A definite HTTP answer such as a `404` settles
        the matter with no verdict: the request reached the service.
    """
    verdict: UpstreamError | None = None
    status = response_status(link)
    if status is None:
        # Anchored, so a response body echoed by a pytest-rewritten
        # `AssertionError` cannot spoof a status mid-string.
        status = status_in_message(str(link), anchored=True)
    settled = status is not None
    if isinstance(link, UpstreamError):
        # The backend already judged its own failure; keep its verdict, except
        # that a `429` is always the service limiting us.
        blocked = (
            isinstance(link, UpstreamBlockedError)
            or link.status_code == _BLOCKED_HTTP_STATUS
        )
        cls = UpstreamBlockedError if blocked else UpstreamUnavailableError
        verdict = cls(f"{type(link).__name__}: {link}", link.status_code)
    elif status == _BLOCKED_HTTP_STATUS:
        verdict = UpstreamBlockedError(f"upstream returned HTTP {status}", status)
    elif status in _TRANSIENT_HTTP_STATUS:
        verdict = UpstreamUnavailableError(f"upstream returned HTTP {status}", status)
    elif status is None and isinstance(link, _NETWORK_EXC):
        verdict = UpstreamUnavailableError(
            f"upstream unreachable ({type(link).__name__}): {link}"
        )
    elif status is None and not isinstance(link, (AssertionError, ValueError)):
        # Message-sniff only third-party/wrapped exceptions. An AssertionError
        # (pytest rewrites its message to include response text) or a ValueError
        # (a real request/logic error, e.g. a CRS or CDS-constraint failure)
        # could echo a service phrase and be excused by mistake.
        message = str(link).lower()
        gdal = _GDAL_STATUS.search(message)
        code = int(gdal[1]) if gdal is not None else None
        signature = next((s for s in _TRANSIENT_SIGNATURES if s in message), None)
        if code == _BLOCKED_HTTP_STATUS:
            verdict = UpstreamBlockedError(f"upstream returned HTTP {code}", code)
        elif code in _TRANSIENT_HTTP_STATUS:
            verdict = UpstreamUnavailableError(f"upstream returned HTTP {code}", code)
        elif code == 0:
            verdict = UpstreamUnavailableError("upstream gave GDAL no answer")
        elif signature is not None:
            verdict = UpstreamUnavailableError(f"upstream unavailable ({signature})")
    return verdict, settled or verdict is not None


def classify_upstream(exc: BaseException) -> UpstreamError | None:
    """Return the outside-server error `exc` amounts to, or `None` for a real failure.

    Third-party libraries raise their own errors for a dead or busy server, and
    those cannot inherit from ours. This walks the exception's cause/context
    chain and returns the matching member of our family: a connection or timeout
    error, a `408` / `425` / `5xx`, or a known message becomes an
    `UpstreamUnavailableError`; a `429` becomes an `UpstreamBlockedError`.

    Anything else — an assertion on the returned data, a `400` / `403` / `404`, a
    request-shaping error — stays a real failure.

    Args:
        exc: The exception raised by a live call.

    Returns:
        A new `UpstreamError` whose message names the signal, or `None`.

    Examples:
        - A dropped connection means the server is unavailable:
            ```python
            >>> import requests
            >>> from earthlens.testing import classify_upstream
            >>> verdict = classify_upstream(requests.ConnectionError("boom"))
            >>> verdict.kind, str(verdict)
            ('unavailable', 'upstream unreachable (ConnectionError): boom')

            ```
        - A rate limit means it blocks us:
            ```python
            >>> from earthlens.testing import classify_upstream
            >>> classify_upstream(Exception("429 Client Error: Too Many Requests")).kind
            'blocked'

            ```
        - A request error is neither:
            ```python
            >>> from earthlens.testing import classify_upstream
            >>> classify_upstream(ValueError("does not match any constraint")) is None
            True

            ```
    """
    verdict: UpstreamError | None = None
    for link in exception_chain(exc):
        verdict, settled = _verdict_from_link(link)
        if settled:
            break
    return verdict


def raise_unavailable(reason: str) -> NoReturn:
    """Report the current live test as `UNAVAILABLE`, naming the reason.

    For a test that finds out for itself that the server is not usable.

    Args:
        reason: What the server did, in one line.

    Raises:
        UpstreamUnavailableError: Always.

    Examples:
        - An empty answer for a window that is known to hold data:
            ```python
            >>> from earthlens.base import UpstreamError
            >>> from earthlens.testing import raise_unavailable
            >>> try:
            ...     raise_unavailable("USGS returned no rows for the window")
            ... except UpstreamError as exc:
            ...     print(exc.kind, "-", exc)
            unavailable - USGS returned no rows for the window

            ```
    """
    raise UpstreamUnavailableError(reason)


def raise_upstream(exc: BaseException) -> NoReturn:
    """Raise the outside-server error `exc` amounts to, or `exc` itself.

    Args:
        exc: The exception the test caught.

    Raises:
        UpstreamError: When `classify_upstream` recognises `exc`, with `exc` as
            its cause.
        BaseException: `exc` itself, unchanged, when it is a real failure.

    Examples:
        ```python
        >>> from earthlens.testing import raise_upstream
        >>> try:
        ...     raise_upstream(ValueError("bad bbox"))
        ... except ValueError as caught:
        ...     print(caught)
        bad bbox

        ```
    """
    verdict = classify_upstream(exc)
    if verdict is None:
        raise exc
    raise verdict from exc


def raise_public_endpoint(exc: BaseException) -> NoReturn:
    """Like `raise_upstream`, for a *keyless* service, where a `403` is a block.

    `raise_upstream` leaves a `403` alone: against an authenticated service it is
    a real credential or permission problem, and excusing it everywhere would
    hide that. Against an endpoint that takes *no* credentials it cannot be —
    there is nothing to authenticate — so a `403` there is the service blocking
    the caller (NOAA ERDDAP blacklisting a CI runner, #1168; ohsome's front
    proxy, #1025).

    Only the `403` is widened. A `404`, a `400`, or a content assertion still
    fails.

    Args:
        exc: The exception the test caught.

    Raises:
        UpstreamBlockedError: When the first HTTP status in `exc`'s chain is `403`.
        UpstreamError: When `raise_upstream` recognises another server problem.
        BaseException: `exc` unchanged, when it is a real failure.

    Examples:
        - A keyless endpoint answering `403` blocks us:
            ```python
            >>> import requests
            >>> from earthlens.testing import raise_public_endpoint
            >>> resp = requests.Response()
            >>> resp.status_code = 403
            >>> err = requests.HTTPError("forbidden", response=resp)
            >>> try:
            ...     raise_public_endpoint(err)
            ... except Exception as caught:
            ...     print(type(caught).__name__, "-", caught)
            UpstreamBlockedError - public endpoint returned HTTP 403

            ```
        - A `404` is a real answer, not a block, so it re-raises:
            ```python
            >>> import requests
            >>> from earthlens.testing import raise_public_endpoint
            >>> resp = requests.Response()
            >>> resp.status_code = 404
            >>> err = requests.HTTPError("missing", response=resp)
            >>> try:
            ...     raise_public_endpoint(err)
            ... except requests.HTTPError as caught:
            ...     print(caught)
            missing

            ```
    """
    for link in exception_chain(exc):
        status = response_status(link)
        if status is None:
            status = status_in_message(str(link), anchored=True)
        if status is not None:
            if status == 403:
                raise UpstreamBlockedError(
                    f"public endpoint returned HTTP {status}", status
                ) from exc
            break
    raise_upstream(exc)


#: Reachability verdicts keyed on the probed target: `None` when the host
#: answered, otherwise the reason it did not. Cached for the life of the
#: process so N tests against one host cost one probe, which is the whole
#: reason the per-module `skipif` idiom was tolerable in the first place.
_PROBE_CACHE: dict[str, str | None] = {}

#: Default probe timeout. Deliberately longer than the 5s several of the
#: hand-rolled helpers used: a 5s budget turns a merely slow public host into a
#: skipped test, which is the false-negative direction that hides regressions.
_PROBE_TIMEOUT = 10.0


#: pytest-socket raises `SocketBlockedError` for a blocked `socket()` and
#: `SocketConnectBlockedError` for a blocked `connect()` under `--allow-hosts`.
#: The two share no base beyond `RuntimeError`, and importing them would make
#: the plugin a hard dependency of this module, so they are matched by name.
_SOCKET_BLOCK_ERRORS = frozenset({"SocketBlockedError", "SocketConnectBlockedError"})


def _is_socket_blocked(exc: BaseException) -> bool:
    """Return whether `exc` is pytest-socket refusing the connection.

    Args:
        exc: The exception to classify.

    Returns:
        `True` when the lane's socket block raised it.
    """
    return type(exc).__name__ in _SOCKET_BLOCK_ERRORS


def _probe(target: str, timeout: float) -> str | None:
    """Return `None` when `target` answers, else the reason it did not.

    A URL is probed with a `GET`, and *any* HTTP answer counts as reachable, even
    a 500: whether the service works is the test's business, and the
    `pytest_runtest_makereport` hook already classifies that. The one exception is
    an outage page, which says itself that the host is down; reading it is why
    this is not a `HEAD`. The body is only read for such a page. A bare host
    (optionally `host:port`) is probed with a TCP connect.
    """
    reason = None
    try:
        if "://" in target:
            import requests

            response = requests.get(target, timeout=timeout, stream=True)
            notice = outage_notice_url(response)
            response.close()
            if notice is not None:
                reason = (
                    f"{target} is temporarily unavailable: it redirects to {notice}"
                )
        else:
            host, _, port = target.partition(":")
            socket.create_connection((host, int(port or 443)), timeout=timeout).close()
    except Exception as exc:  # noqa: BLE001 - any probe failure is a verdict
        # pytest-socket blocking the probe means the test is in the wrong lane,
        # not that the host is down. Let that surface as the error it is.
        if _is_socket_blocked(exc):
            raise
        reason = f"{target} unreachable ({type(exc).__name__})"
    return reason


def require_reachable(target: str, *, timeout: float = _PROBE_TIMEOUT) -> None:
    """Report the current live test as `UNAVAILABLE` when `target` does not answer.

    The single replacement for the ~30 hand-rolled `_network_ok` / `_host_ok` /
    `_online` probes that used four transports, three timeouts and — because
    they fed a module-level `pytest.mark.skipif` — ran at *import* time, so the
    `-m "not e2e"` lane opened real sockets during collection.

    Called from inside a test (or, preferably, via the `requires_host` marker)
    it runs only for selected tests and probes each target once per session.

    Args:
        target: A URL (`https://host/path`, probed with `GET`), a bare host
            (probed with a TCP connect to 443), or `host:port`.
        timeout: Seconds to wait for the probe.

    Raises:
        UpstreamUnavailableError: When the target does not answer.

    Examples:
        ```python
        >>> import pytest
        >>> from earthlens.base import UpstreamUnavailableError
        >>> from earthlens.testing import require_reachable, reset_reachability_cache
        >>> reset_reachability_cache({"down.invalid": "down.invalid unreachable"})
        >>> with pytest.raises(UpstreamUnavailableError, match="unreachable"):
        ...     require_reachable("down.invalid")
        >>> reset_reachability_cache()

        ```
    """
    if target not in _PROBE_CACHE:
        _PROBE_CACHE[target] = _probe(target, timeout)
    reason = _PROBE_CACHE[target]
    if reason is not None:
        raise_unavailable(reason)


def reset_reachability_cache(seed: dict[str, str | None] | None = None) -> None:
    """Clear (or seed) the per-session reachability verdicts.

    Args:
        seed: Verdicts to install instead — `None` for a reachable host, a
            reason string for an unreachable one. Omit to simply clear.
    """
    _PROBE_CACHE.clear()
    if seed:
        _PROBE_CACHE.update(seed)


@pytest.fixture(autouse=True)
def require_marked_hosts(request: pytest.FixtureRequest) -> None:
    """Apply every `requires_host` marker on the test before it runs.

    Lets a live test keep the one-line decorator ergonomics of the `skipif`
    idiom it replaces — `@pytest.mark.requires_host("wgms.ch")` — while the
    probe happens at run time, for selected tests only.

    Args:
        request: pytest's request object, for the item's markers.
    """
    for marker in request.node.iter_markers("requires_host"):
        timeout = marker.kwargs.get("timeout", _PROBE_TIMEOUT)
        for target in marker.args:
            require_reachable(target, timeout=timeout)


#: What to tell someone whose non-e2e test just tried to open a socket. A bare
#: `SocketBlockedError` names the symptom; this names the decision they have to
#: make. Borrowed from Airflow, whose DB-access block fails with a sentence
#: saying which marker to add rather than with a connection error.
_SOCKET_BLOCKED_HELP = (
    "{nodeid} opened a network socket, and this lane runs with "
    "`--disable-socket` because it must not touch the network.\n"
    "Either fake the transport (`earthlens.testing.fake_http` / `FakeResponse`, "
    "or an emulator on 127.0.0.1), or mark the test `@pytest.mark.e2e` so it "
    "runs in a live lane instead.\n"
    "If it is a *reachability probe*, it belongs in "
    "`@pytest.mark.requires_host(...)`, which runs only for selected tests."
)


#: What pytest-timeout fails a test with when it runs into the lane's limit.
_TIME_LIMIT = re.compile(r"^Timeout \(>(.+?)\) from pytest-timeout")

#: How a rejected key reads when the error carries no status: the type that
#: paramiko raises for an SFTP login, and the error codes of S3 in GDAL's text.
_REJECTED_KEY = re.compile(
    r"AuthenticationException|InvalidAccessKeyId|SignatureDoesNotMatch"
)

#: How a log names a refusal, e.g. the EUMETSAT Data Tailor for a licence.
_REFUSED = re.compile(r"\b403 (?:Forbidden|Unauthori[sz]ed)")

#: The result of a live test whose credentials are not configured.
_NO_CREDENTIALS = "no credentials"

#: The results that name a problem instead of failing the run, in print order.
_LIVE_KINDS: tuple[str, ...] = (
    UpstreamUnavailableError.kind,
    UpstreamBlockedError.kind,
    _NO_CREDENTIALS,
)

#: Longest reason carried into a report line; the full traceback stays in the
#: JUnit report.
_REASON_LIMIT = 300


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """Report a live test whose key is not configured, before any fixture runs.

    Also writes the test's path to the JUnit report, as the `live_test` property:
    the report itself only has a dotted module name, and
    `.github/scripts/live_recheck.py` needs the path to run the test again.

    Reads `@pytest.mark.requires_credentials(available, reason="KEY is not set")`,
    the replacement for `skipif(not _HAVE_KEY, ...)`.

    Args:
        item: The test about to be set up.

    Raises:
        MissingCredentialsError: When a marker on the test says its credentials
            are not available.
    """
    if item.get_closest_marker("e2e") is not None:
        started = item.config.invocation_params.dir
        path = (
            item.path.relative_to(started).as_posix()
            if item.path.is_relative_to(started)
            else item.path.as_posix()
        )
        inner = item.nodeid.partition("::")[2]
        item.user_properties.append(("live_test", f"{path}::{inner}"))
    for marker in item.iter_markers("requires_credentials"):
        if not marker.args[0]:
            raise MissingCredentialsError(marker.kwargs["reason"])


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Generator[None, object, object]:
    """Say what to do when a non-live test tried to open a socket.

    Rewrites pytest-socket's `SocketBlockedError`, since that error arrives in the
    lane where the author is least likely to know the lane blocks sockets at all.

    Args:
        item: The test item pytest is about to run.

    Returns:
        The wrapped hook's result.

    Raises:
        RuntimeError: With the instructions, when the socket block fired.
    """
    try:
        return (yield)
    except Exception as exc:  # noqa: BLE001 - inspect any test failure, then re-raise
        if item.get_closest_marker("e2e") is None and _is_socket_blocked(exc):
            raise RuntimeError(_SOCKET_BLOCKED_HELP.format(nodeid=item.nodeid)) from exc
        raise


def _live_result(exc: BaseException) -> tuple[str, str] | None:
    """Return the `(kind, reason)` a live test's exception amounts to.

    Args:
        exc: What the test, or one of its fixtures, raised.

    Returns:
        The kind and a one-line reason, or `None` for a real failure.
    """
    verdict = classify_upstream(exc)
    stopped = _TIME_LIMIT.search(str(exc))
    if verdict is not None:
        found = verdict.kind, str(verdict)
    elif isinstance(exc, pytest.fail.Exception) and stopped is not None:
        # The test was still waiting when the lane's limit stopped it.
        limit = f"the test did not finish within {stopped[1]}"
        found = UpstreamUnavailableError.kind, limit
    elif isinstance(exc, MissingCredentialsError):
        found = _NO_CREDENTIALS, str(exc)
    else:
        found = None
    if found is not None:
        kind, text = found
        found = kind, " ".join(text.split())[:_REASON_LIMIT]
    return found


def _only_we_can_repair(item: pytest.Item, exc: BaseException) -> bool:
    """Return whether a failure needs us, whatever the server or the commit.

    CI runs a failing live test again on an old commit, to see whether our change
    broke it. That proves nothing for a rejected key, a licence nobody accepted,
    or an object of the provider that the test names and that is gone: the old
    commit fails in the same way, and the server is still not to blame.

    Args:
        item: The test that failed.
        exc: What it raised; not a server problem.

    Returns:
        `True` for an authentication or permission error, a rejected key, a `401`,
        a `403` of a service that takes a key, and any failure of an
        `own_test_data` test.
    """
    keyed = item.get_closest_marker("requires_credentials") is not None
    refused = {401, 403} if keyed else {401}
    return item.get_closest_marker("own_test_data") is not None or any(
        isinstance(link, (AuthenticationError, PermissionError))
        or response_status(link) in refused
        or _REJECTED_KEY.search(f"{type(link).__name__}: {link}") is not None
        or (keyed and _REFUSED.search(str(link)) is not None)
        for link in exception_chain(exc)
    )


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Give a live test its real result: unavailable, blocked or no credentials.

    Covers the setup phase as well as the test, so an outage met by a fixture is
    named too. A test without the `e2e` marker, a replay included, reaches no server
    and is never excused.

    Args:
        item: The test the report belongs to.
        call: The phase that just ran, with the exception it raised.

    Returns:
        The report, carrying `live_kind` and `live_reason` when a server or a
        missing key is the cause.
    """
    report = yield
    if (
        report.failed
        and call.excinfo is not None
        and item.get_closest_marker("e2e") is not None
        and getattr(report, "live_kind", None) is None
    ):
        found = _live_result(call.excinfo.value)
        if found is not None:
            kind, reason = found
            setattr(report, "live_kind", kind)
            setattr(report, "live_reason", reason)
            # On the item: the JUnit writer reads them off the teardown report.
            item.user_properties.extend([("live_kind", kind), ("live_reason", reason)])
        elif _only_we_can_repair(item, call.excinfo.value):
            item.user_properties.append(("live_ours", "yes"))
    return report


def _live_kind(report: object) -> str | None:
    """Return the live result of a failed report, or `None` for any other report."""
    kind = getattr(report, "live_kind", None)
    return kind if getattr(report, "failed", False) else None


def pytest_report_teststatus(
    report: pytest.TestReport,
) -> tuple[str, str, tuple[str, dict[str, bool]]] | None:
    """Print a live result by its own name instead of `FAILED` or `ERROR`.

    Args:
        report: The report pytest is about to print.

    Returns:
        The category, letter and word to print, or `None` to leave it to pytest.
    """
    kind = _live_kind(report)
    status = None
    if kind is not None:
        status = kind, kind[0].upper(), (kind.upper(), {"yellow": True})
    return status


#: Marks that a session-level hook already ran, so importing it into every member
#: conftest cannot fire it more than once.
_SUMMARY_SHOWN = pytest.StashKey[bool]()


def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter, config: pytest.Config
) -> None:
    """List every live test that met a server problem or a missing key.

    Args:
        terminalreporter: Where the lines go.
        config: The session config, used to print the list once.
    """
    if config.stash.get(_SUMMARY_SHOWN, False):
        return
    config.stash[_SUMMARY_SHOWN] = True
    lines = [
        f"{kind.upper()} {report.nodeid}: {report.live_reason}"
        for kind in _LIVE_KINDS
        for report in terminalreporter.stats.get(kind, [])
    ]
    if lines:
        terminalreporter.section("live tests that could not reach a verdict")
        for line in lines:
            terminalreporter.write_line(line, yellow=True)


#: Reason stamped on a quarantined test's skip, so a reader of the log knows the
#: test was held back deliberately rather than failing to select.
_QUARANTINE_REASON = (
    "quarantined — chronically unreliable upstream; run it with `-m quarantined`"
)


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Tag each item by its directory, then hold back the quarantined ones.

    Two jobs in one hook because pytest allows a conftest only one
    `pytest_collection_modifyitems`, and both belong to every member:

    1. `tag_items_by_directory` gives each test its
       backend marker, so `-m <backend>` selects that backend's whole subtree —
       including the `test_cli.py` that used to carry only `cli`.
    2. A `quarantined` test is skipped unless the `-m` expression names the
       marker. The third option the suite lacked: a live backend whose host is
       down for weeks could previously only be deleted (losing the coverage) or
       left in a shared lane (reddening its neighbours).

    Args:
        config: The session config, read for the `-m` expression.
        items: The collected items, mutated in place.
    """
    tag_items_by_directory(items)
    if re.search(r"\bquarantined\b", config.getoption("-m", default="") or ""):
        return
    skip = pytest.mark.skip(reason=_QUARANTINE_REASON)
    for item in items:
        if item.get_closest_marker("quarantined") is not None:
            item.add_marker(skip)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Do not fail a run whose only problems are servers or missing keys.

    A real failure anywhere in the run keeps its exit code, and so does a
    collection error. Whether a missing key is acceptable is decided by
    `.github/scripts/assert_tests_ran.py`, which knows the declared exceptions.

    Args:
        session: The finished pytest session.
        exitstatus: The exit code pytest computed for the run.
    """
    reporter = session.config.pluginmanager.getplugin("terminalreporter")
    if exitstatus != pytest.ExitCode.TESTS_FAILED or reporter is None:
        return
    failed = [
        report
        for reports in reporter.stats.values()
        for report in reports
        if getattr(report, "failed", False)
    ]
    if failed and all(_live_kind(report) is not None for report in failed):
        session.exitstatus = pytest.ExitCode.OK
