"""Tests for an outage page that a server sends as a normal answer (#1520)."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

from earthlens.base import UpstreamUnavailableError, outage_notice_url
from earthlens.base.http import HttpClient
from earthlens.testing import _live

#: What the JRC and Digital Earth Australia sent in December 2026, shortened.
_JRC = "https://joint-research-centre.ec.europa.eu/temporary-unavailability-services_en"
_DEA_TEXT = "The following services will be temporarily unavailable:"


def _answer(
    url: str,
    *,
    asked: str | None = "https://data.example.org/file.zip",
    text: str = "<html>hello</html>",
    content_type: str = "text/html; charset=utf-8",
) -> requests.Response:
    """Build a `200` for `url`, reached by a redirect from `asked` if given."""
    response = requests.Response()
    response.status_code = 200
    response.url = url
    response.headers["Content-Type"] = content_type
    response._content = text.encode()
    response._content_consumed = True
    if asked is not None:
        hop = requests.Response()
        hop.status_code = 302
        hop.url = asked
        response.history = [hop]
    return response


class _Outage(BaseHTTPRequestHandler):
    """Redirect every data URL to a notice on another host name."""

    def do_GET(self) -> None:
        """Answer `/notice` with the page, and everything else with the redirect."""
        if self.path == "/notice":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html>Services are temporarily unavailable.</html>")
        else:
            port = self.server.server_port
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{port}/notice")
            self.end_headers()

    def log_message(self, *args: object) -> None:
        """Keep the test log quiet."""


@pytest.fixture
def down_server():
    """The base URL of a server whose data URLs all redirect to its notice."""
    server = HTTPServer(("127.0.0.1", 0), _Outage)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


class TestOutageNoticeUrl:
    """Three signs together make an outage page; two are not enough."""

    @pytest.mark.parametrize(
        "answer",
        [
            _answer(_JRC),
            _answer("https://knowledge.dea.ga.gov.au/tech-alerts/", text=_DEA_TEXT),
            _answer("https://status.org/", text="TEMPORARY UNAVAILABILITY of services"),
        ],
    )
    def test_an_outage_page_is_found(self, answer):
        """The address or the text says the service is temporarily unavailable."""
        assert outage_notice_url(answer) == answer.url

    @pytest.mark.parametrize(
        "answer",
        [
            _answer("https://moved.org/docs/", text="We have moved"),
            _answer("https://data.example.org/maintenance", text=_DEA_TEXT),
            _answer(
                "https://cdn.org/a.json",
                text=_DEA_TEXT,
                content_type="application/json",
            ),
            _answer("https://data.example.org/", asked=None, text=_DEA_TEXT),
            object(),
        ],
        ids=["other-page", "same-host", "not-html", "no-redirect", "bare-fake"],
    )
    def test_anything_else_is_not(self, answer):
        """A moved page, a data answer or a test double is left alone."""
        assert outage_notice_url(answer) is None


class TestHttpClient:
    """The client raises for the page instead of handing it over as data."""

    def test_get_and_json_raise(self, down_server):
        """The caller learns that the host is down, not that parsing failed."""
        client = HttpClient()
        for call in (client.get, client.get_json):
            with pytest.raises(
                UpstreamUnavailableError, match="127.0.0.1 is temporarily"
            ):
                call(f"{down_server}/data.json")

    def test_download_raises_and_writes_nothing(self, down_server, tmp_path):
        """No web page lands on disk under the name of the file."""
        with pytest.raises(UpstreamUnavailableError, match="redirects to"):
            HttpClient().download(f"{down_server}/data.zip", tmp_path / "data.zip")
        assert list(tmp_path.iterdir()) == []


class TestProbe:
    """`requires_host` does not take the page for a healthy host."""

    def test_a_url_that_lands_on_the_page_is_down(self, down_server):
        """The reason names the page, so a reader can open it."""
        reason = _live._probe(f"{down_server}/data", 10.0)
        assert reason is not None
        assert "temporarily unavailable" in reason, reason
        assert "/notice" in reason

    def test_an_error_status_still_counts_as_reachable(self, monkeypatch):
        """Whether the service works is the test's business, not the probe's."""
        broken = _answer("https://x.org/", asked=None)
        broken.status_code = 500
        monkeypatch.setattr(requests, "get", lambda *args, **kwargs: broken)
        assert _live._probe("https://x.org/", 1.0) is None
