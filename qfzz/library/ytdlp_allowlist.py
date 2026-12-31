"""yt-dlp request handlers that enforce the ingest allowlist on every hop."""

from __future__ import annotations

import urllib.error
import urllib.request
from urllib.parse import urljoin

import yt_dlp
from yt_dlp.downloader import get_suitable_downloader
from yt_dlp.downloader.external import ExternalFD
from yt_dlp.networking._requests import RequestsResponseAdapter, RequestsRH
from yt_dlp.networking._urllib import RedirectHandler, UrllibRH
from yt_dlp.networking.common import Request
from yt_dlp.networking.exceptions import HTTPError, RequestError, TransportError
from yt_dlp.utils import DownloadError

from qfzz.library.allowlist import MAX_REDIRECTS, REDIRECT_STATUSES, is_allowed_url


def assert_allowed_request_url(url: str | None) -> None:
    """Raise if a request URL is missing or not on the allowlist."""
    if not is_allowed_url(url):
        raise RequestError(f"Blocked non-allowlisted URL: {url}")


class AllowlistRedirectHandler(RedirectHandler):
    """urllib redirect handler that refuses the next hop before it is requested."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urljoin(req.full_url, newurl)
        if not is_allowed_url(target):
            raise urllib.error.URLError(f"Blocked redirect to non-allowlisted URL: {target}")
        return super().redirect_request(req, fp, code, msg, headers, target)


class AllowlistUrllibRH(UrllibRH):
    """urllib handler that checks every request URL and redirect hop."""

    def _create_instance(self, proxies, cookiejar, legacy_ssl_support=None):
        opener = super()._create_instance(proxies, cookiejar, legacy_ssl_support)
        # urllib keeps the first matching redirect handler. The opener already
        # has yt-dlp's RedirectHandler, so replace it instead of appending.
        for handler in list(opener.handlers):
            if isinstance(handler, RedirectHandler) and not isinstance(handler, AllowlistRedirectHandler):
                opener.handlers.remove(handler)
                for mapping in (opener.handle_error,):
                    for protocol, kinds in list(mapping.items()):
                        for kind, handlers in list(kinds.items()):
                            kinds[kind] = [h for h in handlers if h is not handler]
        opener.add_handler(AllowlistRedirectHandler())
        return opener

    def _send(self, request):
        assert_allowed_request_url(request.url)
        return super()._send(request)


class AllowlistRequestsRH(RequestsRH):
    """requests handler that disables automatic redirects and checks every hop."""

    def _send(self, request):
        current = request
        for _ in range(MAX_REDIRECTS + 1):
            assert_allowed_request_url(current.url)
            response = self._send_once(current)
            if response.status not in REDIRECT_STATUSES:
                if not 200 <= response.status < 300:
                    raise HTTPError(response)
                return response

            location = response.headers.get("Location")
            response.close()
            if not location:
                raise RequestError(f"Redirect from {current.url} missing Location header")
            next_url = urljoin(current.url, location)
            assert_allowed_request_url(next_url)
            current = Request(
                next_url,
                headers=current.headers,
                proxies=current.proxies,
                method="GET" if current.method in {"POST", "PUT"} else current.method,
            )

        raise RequestError(f"Too many redirects starting at {request.url}")

    def _send_once(self, request: Request):
        headers = self._get_headers(request)
        session = self._get_instance(
            cookiejar=self._get_cookiejar(request),
            legacy_ssl_support=request.extensions.get("legacy_ssl"),
        )
        try:
            requests_res = session.request(
                method=request.method,
                url=request.url,
                data=request.data,
                headers=headers,
                timeout=self._calculate_timeout(request),
                proxies=self._get_proxies(request),
                allow_redirects=False,
                stream=True,
            )
        except Exception as exc:
            raise TransportError(cause=exc) from exc
        return RequestsResponseAdapter(requests_res)


class AllowlistYoutubeDL(yt_dlp.YoutubeDL):
    """YoutubeDL that installs allowlist-enforcing HTTP handlers and blocks external downloaders."""

    def build_request_director(self, handlers, preferences=None):
        replaced = []
        for handler in handlers:
            key = getattr(handler, "RH_KEY", "")
            if key == "Requests":
                replaced.append(AllowlistRequestsRH)
            elif key == "Urllib":
                replaced.append(AllowlistUrllibRH)
        if not replaced:
            replaced = [AllowlistRequestsRH, AllowlistUrllibRH]
        return super().build_request_director(replaced, preferences)

    def urlopen(self, req):
        if isinstance(req, str):
            req = Request(req)
        url = getattr(req, "url", None) or getattr(req, "full_url", None)
        if not is_allowed_url(url):
            raise DownloadError(f"Blocked non-allowlisted URL: {url}")
        return super().urlopen(req)

    def dl(self, name, info, subtitle=False, test=False):
        if info.get("is_live"):
            raise DownloadError(
                "Blocked live stream download to prevent off-allowlist external fetches"
            )
        url = info.get("url")
        if url and not is_allowed_url(url):
            raise DownloadError(f"Blocked non-allowlisted URL: {url}")
        fd_cls = get_suitable_downloader(info, self.params, to_stdout=(name == "-"))
        if issubclass(fd_cls, ExternalFD):
            raise DownloadError(
                f"Blocked external downloader ({fd_cls.FD_NAME}) to enforce ingest allowlist"
            )
        return super().dl(name, info, subtitle=subtitle, test=test)
