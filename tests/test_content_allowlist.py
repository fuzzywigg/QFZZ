"""Regression tests for trusted-host allowlisting and redirect checks."""

from unittest.mock import MagicMock, patch

from qfzz.library.allowlist import hostname_is_trusted, is_allowed_url, resolve_allowed_url
from qfzz.library.fetcher import ContentFetcher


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
    @patch("qfzz.library.allowlist.requests.head")
    def test_redirect_to_untrusted_host_is_blocked(self, mock_head):
        redirect = MagicMock()
        redirect.status_code = 302
        redirect.is_redirect = True
        redirect.headers = {"Location": "https://evil.example/steal.mp3"}
        mock_head.return_value = redirect

        assert resolve_allowed_url("https://archive.org/download/demo/track.mp3") is None

    @patch("qfzz.library.allowlist.requests.head")
    def test_redirect_within_allowlist_is_followed(self, mock_head):
        redirect = MagicMock()
        redirect.status_code = 302
        redirect.is_redirect = True
        redirect.headers = {"Location": "https://ia800123.us.archive.org/track.mp3"}

        final = MagicMock()
        final.status_code = 200
        final.is_redirect = False
        final.headers = {}
        mock_head.side_effect = [redirect, final]

        assert (
            resolve_allowed_url("https://archive.org/download/demo/track.mp3")
            == "https://ia800123.us.archive.org/track.mp3"
        )


class TestContentFetcherAllowlist:
    def test_fetcher_refuses_blocked_url_without_download(self, tmp_path):
        fetcher = ContentFetcher(download_dir=str(tmp_path))
        with patch("qfzz.library.fetcher.yt_dlp.YoutubeDL") as mock_ydl:
            result = fetcher.fetch_from_url("https://example.invalid/?q=archive.org")
        assert result is None
        mock_ydl.assert_not_called()

    @patch(
        "qfzz.library.fetcher.resolve_allowed_url", return_value="https://archive.org/details/demo"
    )
    @patch("qfzz.library.fetcher.yt_dlp.YoutubeDL")
    def test_fetcher_downloads_allowlisted_url(self, mock_ydl, _mock_resolve, tmp_path):
        ydl = MagicMock()
        ydl.extract_info.return_value = {
            "id": "demo",
            "title": "Demo Track",
            "uploader": "Archive",
            "duration": 12,
            "webpage_url": "https://archive.org/details/demo",
        }
        mock_ydl.return_value.__enter__.return_value = ydl

        fetcher = ContentFetcher(download_dir=str(tmp_path))
        result = fetcher.fetch_from_url("https://archive.org/details/demo")

        assert result is not None
        assert result["title"] == "Demo Track"
        ydl.extract_info.assert_called_once_with("https://archive.org/details/demo", download=True)

    @patch("qfzz.library.fetcher.resolve_allowed_url", return_value=None)
    def test_fetcher_refuses_redirect_off_allowlist(self, _mock_resolve, tmp_path):
        fetcher = ContentFetcher(download_dir=str(tmp_path))
        with patch("qfzz.library.fetcher.yt_dlp.YoutubeDL") as mock_ydl:
            result = fetcher.fetch_from_url("https://archive.org/download/demo/track.mp3")
        assert result is None
        mock_ydl.assert_not_called()
