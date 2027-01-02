"""Tests for the live-test results: outside-server problems warn, they never skip or fail."""

from __future__ import annotations

import subprocess
import sys
import textwrap
import urllib.error
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import requests

from earthlens.base import (
    AuthenticationError,
    MissingCredentialsError,
    UpstreamBlockedError,
    UpstreamError,
    UpstreamUnavailableError,
)
from earthlens.testing import (
    _live,
    classify_upstream,
    raise_public_endpoint,
    raise_upstream,
)

_CONFTEST = """\
from earthlens.testing import (  # noqa: F401
    pytest_collection_modifyitems,
    pytest_report_teststatus,
    pytest_runtest_call,
    pytest_runtest_makereport,
    pytest_runtest_setup,
    pytest_sessionfinish,
    pytest_terminal_summary,
    require_marked_hosts,
)
"""

_INI = """\
[pytest]
markers =
    e2e: live end-to-end test
    quarantined: held back
    requires_host: host gate
    requires_credentials: credential gate
    own_test_data: names an object of the provider
"""


def _run_lane(
    tmp_path: Path, body: str
) -> tuple[subprocess.CompletedProcess[str], ET.Element]:
    """Run a throwaway lane wired to the shared hooks; return the result and its report."""
    (tmp_path / "conftest.py").write_text(_CONFTEST, encoding="utf-8")
    (tmp_path / "pytest.ini").write_text(_INI, encoding="utf-8")
    (tmp_path / "test_lane.py").write_text(textwrap.dedent(body), encoding="utf-8")
    report = tmp_path / "report.xml"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(tmp_path),
            "-p",
            "no:cacheprovider",
            "-v",
            f"--junitxml={report}",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return result, ET.parse(report).getroot()


def _kinds(report: ET.Element) -> dict[str, str]:
    """Return `{test name: live_kind}` from a JUnit report."""
    return {
        str(case.get("name")): str(prop.get("value"))
        for case in report.iter("testcase")
        for prop in case.iter("property")
        if prop.get("name") == "live_kind"
    }


def _http_error(status: int) -> requests.HTTPError:
    """Build a `requests` error that carries `status` on its response."""
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(f"{status} for url", response=response)


class _WithResponse(Exception):
    """An exception carrying a `response.status_code`, like `requests.HTTPError`."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.response = type("_Resp", (), {"status_code": status})()


class _WithAttribute(Exception):
    """An exception that keeps the HTTP status in an attribute of its own."""

    def __init__(self, message: str, name: str, status: int) -> None:
        super().__init__(message)
        setattr(self, name, status)


# (exception, kind) - what a third-party error amounts to; `None` is a real failure.
_CASES = [
    (Exception("504 Server Error: Gateway Timeout for url: https://x"), "unavailable"),
    (_WithResponse("boom", 503), "unavailable"),
    # 403 / AccessDenied can be a permission problem of ours, so they stay failures.
    (_WithResponse("forbidden", 403), None),
    (ConnectionError("Failed to establish a new connection"), "unavailable"),
    (TimeoutError("read timed out"), "unavailable"),
    (RuntimeError("AccessDenied: Access Denied"), None),
    (Exception("CURL error: Empty reply from server"), "unavailable"),
    (Exception("429 Client Error: Too Many Requests"), "blocked"),
    # Connection failures from SDKs whose errors are not a ConnectionError:
    # aiohttp (eea_aq), DuckDB (overture) and obspy (fdsn, wrapped by the backend).
    (
        OSError("Cannot connect to host x.net:443 ssl:default [timed out]"),
        "unavailable",
    ),
    (
        Exception("IO Error: Could not connect to server error for HTTP GET"),
        "unavailable",
    ),
    (
        RuntimeError(
            "all 1 FDSN provider query(ies) failed: 'USGS' (FDSNNoServiceException: "
            "No FDSN services could be discovered at 'https://x')"
        ),
        "unavailable",
    ),
    # dataretrieval (usgs_water), GDAL's curl (nwm) and botocore, whose errors
    # the nwm CLI verbs hand back as text.
    (
        Exception("Could not reach the service at https://x: handshake timed out"),
        "unavailable",
    ),
    (
        RuntimeError("CURL error: Connection timed out after 2034 milliseconds"),
        "unavailable",
    ),
    (RuntimeError('Connect timeout on endpoint URL: "https://x"'), "unavailable"),
    (RuntimeError('Could not connect to the endpoint URL: "https://x"'), "unavailable"),
    # The same SDKs answering, but refusing the request, stay real failures.
    (RuntimeError("An error occurred (NoSuchBucket) when calling ListObjects"), None),
    (Exception("Binder Error: Referenced column 'x' not found"), None),
    (RuntimeError("all 1 FDSN provider query(ies) failed: 'USGS' (bad query)"), None),
    (ValueError("Request for 'eac4' does not match any constraint entry"), None),
    (AssertionError("expected at least one feature"), None),
    (Exception("400 Client Error: Bad Request for url: https://x"), None),
    (_WithResponse("nope", 404), None),
    # A real assertion/ValueError whose text echoes a service phrase must fail
    # (message-sniffing is limited to third-party/wrapped exceptions).
    (AssertionError("body was 'Service Unavailable', expected features"), None),
    (ValueError("WCS returned a non-XML body; the service may be unavailable"), None),
    # urllib.error.HTTPError is a URLError subclass — a real 4xx must fail,
    # a 5xx must not; read the status from `.code`, not the network type.
    (urllib.error.HTTPError("http://x", 404, "Not Found", {}, None), None),
    (urllib.error.HTTPError("http://x", 400, "Bad Request", {}, None), None),
    (urllib.error.HTTPError("http://x", 503, "Unavailable", {}, None), "unavailable"),
]


class TestErrorClasses:
    """One parent covers every problem of an outside server."""

    @pytest.mark.parametrize("cls", [UpstreamUnavailableError, UpstreamBlockedError])
    def test_the_parent_catches_every_kind(self, cls):
        """`except UpstreamError` catches both kinds, with the status kept."""
        with pytest.raises(UpstreamError) as caught:
            raise cls("server said no", status_code=503)
        assert caught.value.status_code == 503

    def test_the_two_kinds_are_told_apart(self):
        """A blocked error is not an unavailable one, and each names its kind."""
        assert not issubclass(UpstreamBlockedError, UpstreamUnavailableError)
        assert UpstreamBlockedError("x").kind == "blocked"
        assert UpstreamUnavailableError("x").kind == "unavailable"

    def test_a_missing_key_is_an_authentication_error_but_not_upstream(self):
        """A missing key stays our problem, never the server's."""
        assert issubclass(MissingCredentialsError, AuthenticationError)
        assert not issubclass(MissingCredentialsError, UpstreamError)


class TestClassifyUpstream:
    """Third-party errors become one of our classes, or stay real failures."""

    @pytest.mark.parametrize(
        "exc, expected",
        [
            (requests.ConnectionError("refused"), UpstreamUnavailableError),
            (requests.ReadTimeout("slow"), UpstreamUnavailableError),
            (_http_error(503), UpstreamUnavailableError),
            (_http_error(429), UpstreamBlockedError),
            (UpstreamUnavailableError("throttled", 429), UpstreamBlockedError),
            (UpstreamBlockedError("queue is full"), UpstreamBlockedError),
        ],
    )
    def test_server_problems_get_their_class(self, exc, expected):
        """Each server problem maps to exactly one class, with a reason."""
        verdict = classify_upstream(exc)
        assert type(verdict) is expected, verdict
        assert str(verdict)

    @pytest.mark.parametrize(
        "exc",
        [
            _http_error(400),
            _http_error(403),
            _http_error(404),
            ValueError("bad bbox"),
            AssertionError("empty"),
        ],
    )
    def test_real_failures_are_left_alone(self, exc):
        """A definite answer or an error of our own is not a server problem."""
        assert classify_upstream(exc) is None

    @pytest.mark.parametrize("exc, kind", _CASES)
    def test_third_party_errors(self, exc, kind):
        """Every library's own error lands in the right place."""
        assert getattr(classify_upstream(exc), "kind", None) == kind

    @pytest.mark.parametrize(
        "exc, needle",
        [
            (_WithResponse("x", 503), "HTTP 503"),
            (urllib.error.HTTPError("http://x", 502, "Bad", {}, None), "HTTP 502"),
            (ConnectionError("boom"), "unreachable (ConnectionError): boom"),
            (Exception("CURL error: Empty reply from server"), "empty reply"),
            (UpstreamUnavailableError("JRC is down"), "JRC is down"),
        ],
    )
    def test_the_reason_names_the_signal(self, exc, needle):
        """The message says what the server did."""
        assert needle in str(classify_upstream(exc))

    @pytest.mark.parametrize(
        "exc, kind",
        [
            # pystac-client and openEO keep the status on the error itself.
            (_WithAttribute("<html>", "status_code", 502), "unavailable"),
            (_WithAttribute("[500] Internal", "http_status_code", 500), "unavailable"),
            (_WithAttribute("slow down", "status_code", 429), "blocked"),
            (_WithAttribute("not found", "status_code", 404), None),
            (_WithAttribute("[400] Bad", "http_status_code", 400), None),
            # GDAL only has a message; 0 means it got no answer at all.
            (RuntimeError("mosaic failed: HTTP error code : 504"), "unavailable"),
            (
                RuntimeError("GetCoverage: HTTP error code: 0 - https://x"),
                "unavailable",
            ),
            (RuntimeError("HTTP error code : 429"), "blocked"),
            (RuntimeError("HTTP error code : 404"), None),
            # aiohttp, when a download is cut off.
            (Exception("Response payload is not completed: <...>"), "unavailable"),
        ],
    )
    def test_a_status_another_library_hides(self, exc, kind):
        """The status is found where each library keeps it (#1520)."""
        assert getattr(classify_upstream(exc), "kind", None) == kind

    def test_the_cause_chain_is_followed(self):
        """An outage wrapped by a backend is still seen."""
        wrapped = ValueError("bathymetry request failed")
        wrapped.__cause__ = _WithResponse("gateway", 502)
        assert classify_upstream(wrapped).kind == "unavailable"

    def test_a_definite_answer_wins_over_an_earlier_retry(self):
        """A `404` reached after a dropped connection is still a `404`."""
        missing = _WithResponse("not found", 404)
        missing.__cause__ = ConnectionError("earlier retry failed")
        assert classify_upstream(missing) is None

    def test_a_hidden_context_stays_hidden(self):
        """`raise ... from None` is not reclassified through what it hides."""
        surfaced = AssertionError("deliberately surfaced")
        surfaced.__context__ = _WithResponse("gateway", 503)
        surfaced.__suppress_context__ = True
        assert classify_upstream(surfaced) is None


class TestRaiseHelpers:
    """A test that judges the failure itself uses the same rule."""

    def test_a_server_problem_is_raised_as_ours(self):
        """The third-party error stays reachable as the cause."""
        dropped = requests.ConnectionError("boom")
        with pytest.raises(UpstreamUnavailableError) as caught:
            raise_upstream(dropped)
        assert caught.value.__cause__ is dropped

    def test_a_real_failure_is_raised_unchanged(self):
        """A request-shaping error stays the failure it is."""
        wrong = ValueError("bad bbox")
        with pytest.raises(ValueError, match="bad bbox"):
            raise_upstream(wrong)

    def test_a_keyless_403_is_a_block(self):
        """Nothing to authenticate, so the service refuses the caller."""
        wrapped = ValueError("bathymetry request failed")
        wrapped.__cause__ = _http_error(403)
        with pytest.raises(UpstreamBlockedError, match="HTTP 403"):
            raise_public_endpoint(wrapped)

    @pytest.mark.parametrize("exc", [_http_error(404), ValueError("bad bbox")])
    def test_a_keyless_endpoint_excuses_nothing_else(self, exc):
        """A `404` or an error of ours still fails."""
        with pytest.raises(type(exc)):
            raise_public_endpoint(exc)

    def test_a_keyless_endpoint_can_be_down_too(self):
        """Any other server problem goes through the shared rule."""
        broken = _http_error(503)
        with pytest.raises(UpstreamUnavailableError, match="HTTP 503"):
            raise_public_endpoint(broken)


#: A lane whose only problems are servers and a missing key.
_CALM_LANE = """
import pytest, requests
from earthlens.base import UpstreamBlockedError
from earthlens.testing import reset_reachability_cache

reset_reachability_cache({"down.invalid": "down.invalid unreachable"})
pytestmark = pytest.mark.e2e

@pytest.fixture
def session():
    raise TimeoutError("no answer")

def test_fine():
    pass

def test_down():
    raise requests.ConnectionError("JRC refused the connection")

def test_blocked():
    raise UpstreamBlockedError("queue is full after 3 attempts")

def test_in_a_fixture(session):
    pass

@pytest.mark.requires_host("down.invalid")
def test_gated():
    raise AssertionError("must not run")

@pytest.mark.requires_credentials(False, reason="AIRNOW_API_KEY is not set")
def test_no_key():
    raise AssertionError("must not run")

@pytest.mark.requires_credentials(True, reason="unused")
def test_with_key():
    pass

@pytest.mark.xfail(reason="known defect")
def test_known():
    raise ConnectionError("refused")
"""

#: A lane with a server problem beside two failures of our own.
_RED_LANE = """
import pytest, requests
from earthlens.base import AuthenticationError

@pytest.mark.e2e
def test_down():
    raise ConnectionError("refused")

@pytest.mark.e2e
def test_bug():
    assert 1 == 2

def test_unit():
    raise ConnectionError("refused")

@pytest.mark.e2e
def test_rejected_key():
    raise AuthenticationError("Earthdata Login refused the password")

def _forbidden():
    answer = requests.Response()
    answer.status_code = 403
    return requests.HTTPError("no", response=answer)

@pytest.mark.e2e
@pytest.mark.requires_credentials(True, reason="unused")
def test_forbidden_with_a_key():
    raise ValueError("fetch failed") from _forbidden()

@pytest.mark.e2e
def test_forbidden_without_a_key():
    raise ValueError("fetch failed") from _forbidden()

class AuthenticationException(Exception):  # named like the one of paramiko
    pass

@pytest.mark.e2e
def test_rejected_sftp_login():
    raise AuthenticationException("Authentication failed.")

@pytest.mark.e2e
def test_rejected_s3_key():
    raise RuntimeError("no source: <Error><Code>InvalidAccessKeyId</Code></Error>")

@pytest.mark.e2e
@pytest.mark.requires_credentials(True, reason="unused")
def test_refused_licence():
    raise RuntimeError("job 1 ended FAILED: download: 403 Forbidden")

@pytest.mark.e2e
def test_refused_text_without_a_key():
    raise RuntimeError("job 1 ended FAILED: download: 403 Forbidden")

@pytest.mark.e2e
@pytest.mark.own_test_data
def test_scene_is_gone():
    raise ValueError("reference granule not found")

@pytest.mark.e2e
@pytest.mark.own_test_data
def test_scene_server_down():
    raise ConnectionError("refused")
"""


#: A lane whose first test waits for a server that never answers.
_HANGING_LANE = """
import time
import pytest

pytestmark = pytest.mark.e2e

@pytest.mark.timeout(0.5)
def test_hangs():
    time.sleep(30)

def test_after_it():
    pass
"""


@pytest.fixture(scope="module")
def calm(tmp_path_factory):
    """The calm lane, run once for the whole module."""
    return _run_lane(tmp_path_factory.mktemp("calm"), _CALM_LANE)


@pytest.fixture(scope="module")
def red(tmp_path_factory):
    """The red lane, run once for the whole module."""
    return _run_lane(tmp_path_factory.mktemp("red"), _RED_LANE)


@pytest.mark.slow
class TestLiveResults:
    """The result, the exit code and the report of a live lane."""

    def test_problems_that_are_not_ours_leave_the_run_green(self, calm):
        """No failure and no skip: exit code 0."""
        result, _ = calm
        assert result.returncode == 0, result.stdout
        assert " skipped" not in result.stdout
        assert " failed" not in result.stdout

    @pytest.mark.parametrize(
        "test, kind, reason",
        [
            ("test_down", "unavailable", "JRC refused the connection"),
            ("test_blocked", "blocked", "queue is full after 3 attempts"),
            ("test_in_a_fixture", "unavailable", "no answer"),
            ("test_gated", "unavailable", "down.invalid unreachable"),
            ("test_no_key", "no credentials", "AIRNOW_API_KEY is not set"),
        ],
    )
    def test_each_problem_is_named(self, calm, test, kind, reason):
        """The log line, the list at the end and the report all name it."""
        result, report = calm
        assert f"{test} {kind.upper()}" in result.stdout, result.stdout
        listed = [
            line
            for line in result.stdout.splitlines()
            if line.startswith(f"{kind.upper()} ") and f"::{test}:" in line
        ]
        assert len(listed) == 1
        assert reason in listed[0], result.stdout
        assert _kinds(report)[test] == kind

    def test_every_live_test_can_be_found_again(self, calm, red):
        """The report has the path of each live test, also of one that passed."""
        for (_, report), test in ((calm, "test_fine"), (red, "test_bug")):
            paths = {
                case.get("name"): prop.get("value")
                for case in report.iter("testcase")
                for prop in case.iter("property")
                if prop.get("name") == "live_test"
            }
            assert paths[test].endswith(f"/test_lane.py::{test}"), paths
        assert "test_unit" not in paths

    def test_other_outcomes_are_untouched(self, calm):
        """A pass stays a pass, and an `xfail` that meets an outage stays one."""
        result, report = calm
        assert "2 passed" in result.stdout
        assert "1 xfailed" in result.stdout
        assert not {"test_fine", "test_with_key", "test_known"} & set(_kinds(report))

    def test_a_failure_of_ours_is_still_red(self, red):
        """One real failure keeps the exit code, beside the named outage."""
        result, _ = red
        assert result.returncode == 1, result.stdout
        assert "10 failed" in result.stdout
        assert "2 unavailable" in result.stdout

    @pytest.mark.parametrize(
        "test, ours",
        [
            ("test_bug", False),
            ("test_rejected_key", True),
            ("test_forbidden_with_a_key", True),
            ("test_forbidden_without_a_key", False),
            ("test_rejected_sftp_login", True),
            ("test_rejected_s3_key", True),
            ("test_refused_licence", True),
            ("test_refused_text_without_a_key", False),
            ("test_scene_is_gone", True),
            ("test_scene_server_down", False),
        ],
    )
    def test_what_only_we_can_repair_is_marked(self, red, test, ours):
        """An old commit fails on it too, so it must not be compared with one."""
        marked = {
            case.get("name")
            for case in red[1].iter("testcase")
            for prop in case.iter("property")
            if prop.get("name") == "live_ours"
        }
        assert (test in marked) is ours, marked

    def test_a_hang_is_blamed_on_the_server(self):
        """What pytest-timeout raises is read as a server that does not answer."""
        stopped = pytest.fail.Exception("Timeout (>1200.0s) from pytest-timeout.")
        kind, reason = _live._live_result(stopped)
        assert kind == "unavailable"
        assert reason == "the test did not finish within 1200.0s"
        assert _live._live_result(pytest.fail.Exception("wrong value")) is None

    @pytest.mark.skipif(
        sys.platform == "win32",
        reason="pytest-timeout stops a single test only where SIGALRM exists",
    )
    def test_a_hanging_test_does_not_stop_the_next_one(self, tmp_path):
        """The lane goes on after the limit, and stays green."""
        result, report = _run_lane(tmp_path, _HANGING_LANE)
        assert result.returncode == 0, result.stdout
        assert "1 passed" in result.stdout
        assert "1 unavailable" in result.stdout
        assert _kinds(report) == {"test_hangs": "unavailable"}

    def test_a_unit_test_is_never_excused(self, red):
        """Without the `e2e` marker the same error is a plain failure."""
        assert "test_unit" not in _kinds(red[1])
