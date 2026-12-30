"""Regression tests for trusted-host allowlisting and redirect checks."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock, patch

import pytest
import requests

from qfzz.library.allowlist import hostname_is_trusted, is_allowed_url, resolve_allowed_url
from qfzz.library.fetcher import ContentFetcher
from qfzz.library.ytdlp_allowlist import AllowlistYoutubeDL


class TestAllowlistMatching:
    def test_exact_trusted_host_is_allowed(self):
        assert is_allowed_url("https://archive.org/details/demo")
        assert hostname_is_trusted("archive.org")

    def test_trusted_subdomain_is_allowed(self):
        assert is_allowed_url("https://ia800123.us.archive.org/track.mp3")

    def test_query_string_mention_is_rejected(self):
        assert not is_allowed_url("https://example.invalid/?q=archive.org")

    def test_lookalike_host_is_rejected(self):
        assert not is_allowed_url("https://archive.org.evil.example/track.mp3")
        assert not is_allowed_url("https://notarchive.org/track.mp3")

    def test_non_http_scheme_is_rejected(self):
        assert not is_allowed_url("file:///etc/passwd")
        assert not is_allowed_url("ftp://archive.org/track.mp3")


class TestRedirectAllowlist:
    @patch("qfzz.library.allowlist.requests.get")
    def test_redirect_to_untrusted_host_is_blocked(self, mock_get):
        redirect = MagicMock()
        redirect.status_code = 302
        redirect.is_redirect = True
        redirect.headers = {"Location": "https://evil.example/steal.mp3"}
        mock_get.return_value = redirect

        assert resolve_allowed_url("https://archive.org/download/demo/track.mp3") is None

    @patch("qfzz.library.allowlist.requests.get")
    def test_redirect_within_allowlist_is_followed(self, mock_get):
        redirect = MagicMock()
        redirect.status_code = 302
        redirect.is_redirect = True
        redirect.headers = {"Location": "https://ia800123.us.archive.org/track.mp3"}

        final = MagicMock()
        final.status_code = 200
        final.is_redirect = False
        final.headers = {}
        mock_get.side_effect = [redirect, final]

        assert (
            resolve_allowed_url("https://archive.org/download/demo/track.mp3")
            == "https://ia800123.us.archive.org/track.mp3"
        )

    @patch("qfzz.library.allowlist.requests.get", side_effect=requests.ConnectionError("offline"))
    def test_probe_network_error_fails_closed(self, _mock_get):
        assert resolve_allowed_url("https://archive.org/download/demo/track.mp3") is None


class TestContentFetcherAllowlist:
    def test_fetcher_refuses_blocked_url_without_download(self, tmp_path):
        fetcher = ContentFetcher(download_dir=str(tmp_path))
        with patch("qfzz.library.fetcher.AllowlistYoutubeDL") as mock_ydl:
            result = fetcher.fetch_from_url("https://example.invalid/?q=archive.org")
        assert result is None
        mock_ydl.assert_not_called()

    @patch(
        "qfzz.library.fetcher.resolve_allowed_url", return_value="https://archive.org/details/demo"
    )
    @patch("qfzz.library.fetcher.AllowlistYoutubeDL")
    def test_fetcher_downloads_allowlisted_url(self, mock_ydl, _mock_resolve, tmp_path):
        ydl = MagicMock()
        ydl.extract_info.return_value = {
            "id": "demo",
            "title": "Demo Track",
            "uploader": "Archive",
            "duration": 12,
            "webpage_url": "https://archive.org/details/demo",
            "url": "https://ia800123.us.archive.org/demo.mp3",
        }
        mock_ydl.return_value.__enter__.return_value = ydl

        fetcher = ContentFetcher(download_dir=str(tmp_path))
        result = fetcher.fetch_from_url("https://archive.org/details/demo")

        assert result is not None
        assert result["title"] == "Demo Track"
        assert ydl.extract_info.call_args_list[0].kwargs.get("download") is False or (
            ydl.extract_info.call_args_list[0].args[1] is False
        )
        ydl.extract_info.assert_any_call("https://archive.org/details/demo", download=True)

    @patch(
        "qfzz.library.fetcher.resolve_allowed_url",
        side_effect=lambda url: None if "evil.example" in url else url,
    )
    @patch("qfzz.library.fetcher.AllowlistYoutubeDL")
    def test_fetcher_refuses_extracted_media_off_allowlist(self, mock_ydl, _mock_resolve, tmp_path):
        ydl = MagicMock()
        ydl.extract_info.return_value = {
            "id": "demo",
            "title": "Demo Track",
            "webpage_url": "https://archive.org/details/demo",
            "url": "https://evil.example/steal.mp3",
        }
        mock_ydl.return_value.__enter__.return_value = ydl

        fetcher = ContentFetcher(download_dir=str(tmp_path))
        result = fetcher.fetch_from_url("https://archive.org/details/demo")

        assert result is None
        ydl.extract_info.assert_called_once_with("https://archive.org/details/demo", download=False)

    @patch("qfzz.library.fetcher.resolve_allowed_url", return_value=None)
    def test_fetcher_refuses_redirect_off_allowlist(self, _mock_resolve, tmp_path):
        fetcher = ContentFetcher(download_dir=str(tmp_path))
        with patch("qfzz.library.fetcher.AllowlistYoutubeDL") as mock_ydl:
            result = fetcher.fetch_from_url("https://archive.org/download/demo/track.mp3")
        assert result is None
        mock_ydl.assert_not_called()


class TestAllowlistYoutubeDL:
    def test_urlopen_rejects_non_allowlisted_request(self):
        ydl = AllowlistYoutubeDL({"quiet": True})
        try:
            with pytest.raises(Exception, match="Blocked non-allowlisted URL"):
                ydl.urlopen("https://evil.example/steal.mp3")
        finally:
            ydl.close()

    def test_redirect_to_disallowed_host_is_never_requested(self, monkeypatch):
        monkeypatch.setattr("qfzz.library.allowlist.TRUSTED_DOMAINS", ("127.0.0.1",))

        forbidden_hits = {"count": 0}

        class AllowedHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{forbidden_port}/steal.mp3")
                self.end_headers()

            def log_message(self, format, *args):
                return

        class ForbiddenHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                forbidden_hits["count"] += 1
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"stolen")

            def log_message(self, format, *args):
                return

        allowed_server = ThreadingHTTPServer(("127.0.0.1", 0), AllowedHandler)
        forbidden_server = ThreadingHTTPServer(("127.0.0.1", 0), ForbiddenHandler)
        forbidden_port = forbidden_server.server_address[1]
        allowed_thread = threading.Thread(target=allowed_server.serve_forever, daemon=True)
        forbidden_thread = threading.Thread(target=forbidden_server.serve_forever, daemon=True)
        allowed_thread.start()
        forbidden_thread.start()

        ydl = AllowlistYoutubeDL({"quiet": True, "nocheckcertificate": True})
        try:
            with pytest.raises(Exception, match="Blocked non-allowlisted URL"):
                ydl.urlopen(f"http://127.0.0.1:{allowed_server.server_address[1]}/start")
            assert forbidden_hits["count"] == 0
        finally:
            ydl.close()
            allowed_server.shutdown()
            forbidden_server.shutdown()
            allowed_server.server_close()
            forbidden_server.server_close()
