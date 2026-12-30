"""Regression tests for POST /request allowlisting and CORS."""

import json
import socket
import time
import urllib.error
import urllib.request
from unittest.mock import MagicMock

from qfzz.streaming.server import AudioRequestHandler, StreamingServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _request(url: str, method: str = "GET", data: bytes | None = None, headers: dict | None = None):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            body = response.read()
            return response.status, dict(response.headers), body
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


class TestStreamingRequestSecurity:
    def setup_method(self):
        self.port = _free_port()
        self.server = StreamingServer(content_dir=".", port=self.port)
        self.dj = MagicMock()
        self.player = MagicMock()
        self.server.attach_instances(self.dj, self.player)
        assert self.server.start()
        time.sleep(0.05)

    def teardown_method(self):
        self.server.stop()
        AudioRequestHandler.DJ_INSTANCE = None
        AudioRequestHandler.PLAYER_INSTANCE = None

    def test_blocked_url_is_rejected(self):
        payload = json.dumps({"url": "https://example.invalid/?q=archive.org"}).encode("utf-8")
        status, _headers, body = _request(
            f"http://127.0.0.1:{self.port}/request",
            method="POST",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        assert status == 400
        assert b"allowlisted" in body
        self.dj.request_track.assert_not_called()

    def test_lookalike_host_is_rejected(self):
        payload = json.dumps({"url": "https://archive.org.evil.example/track.mp3"}).encode("utf-8")
        status, _headers, _body = _request(
            f"http://127.0.0.1:{self.port}/request",
            method="POST",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        assert status == 400
        self.dj.request_track.assert_not_called()

    def test_allowlisted_url_is_accepted(self):
        self.dj.request_track.return_value = {
            "title": "Demo",
            "filename": "demo.mp3",
        }
        payload = json.dumps({"url": "https://archive.org/details/demo"}).encode("utf-8")
        status, _headers, body = _request(
            f"http://127.0.0.1:{self.port}/request",
            method="POST",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        assert status == 200
        assert json.loads(body.decode("utf-8"))["status"] == "queued"
        self.dj.request_track.assert_called_once_with("https://archive.org/details/demo")

    def test_cross_origin_browser_post_does_not_allow_star_or_foreign_origin(self):
        payload = json.dumps({"url": "https://archive.org/details/demo"}).encode("utf-8")
        self.dj.request_track.return_value = {"title": "Demo", "filename": "demo.mp3"}
        status, headers, _body = _request(
            f"http://127.0.0.1:{self.port}/request",
            method="POST",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Origin": "https://evil.example",
            },
        )
        assert status == 200
        allow_origin = headers.get("Access-Control-Allow-Origin")
        assert allow_origin != "*"
        assert allow_origin != "https://evil.example"
        assert allow_origin is None

    def test_documented_frontend_origin_is_allowed(self):
        status, headers, _body = _request(
            f"http://127.0.0.1:{self.port}/playlist.json",
            headers={"Origin": "http://localhost:3000"},
        )
        assert status == 200
        assert headers.get("Access-Control-Allow-Origin") == "http://localhost:3000"

    def test_cors_origins_are_configurable(self, monkeypatch):
        monkeypatch.setenv("QFZZ_CORS_ORIGINS", "https://player.example")
        status, headers, _body = _request(
            f"http://127.0.0.1:{self.port}/playlist.json",
            headers={"Origin": "https://player.example"},
        )
        assert status == 200
        assert headers.get("Access-Control-Allow-Origin") == "https://player.example"

        status, headers, _body = _request(
            f"http://127.0.0.1:{self.port}/playlist.json",
            headers={"Origin": "http://localhost:3000"},
        )
        assert status == 200
        assert headers.get("Access-Control-Allow-Origin") is None
