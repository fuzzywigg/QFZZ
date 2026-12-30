"""Trusted ingest hosts and URL checks for QFZZ content fetching."""

from __future__ import annotations

import logging
from urllib.parse import urljoin, urlparse

import requests

logger = logging.getLogger(__name__)

# Existing trusted public-domain / CC sources used by ContentFetcher.
# Subdomains are accepted so archive.org CDN hosts such as
# dn710807.ca.archive.org and ia800123.us.archive.org remain reachable.
TRUSTED_DOMAINS: tuple[str, ...] = (
    "archive.org",
    "us.archive.org",
    "ca.archive.org",
    "freemusicarchive.org",
    "musopen.org",
    "librivox.org",
    "wikipedia.org",
    "wikimedia.org",
    "upload.wikimedia.org",
    "gutenberg.org",
    "jamendo.com",
    "cctrax.com",
    "filmmusic.io",
    "incompetech.com",
    "audionautix.com",
    "purple-planet.com",
    "bensound.com",
    "free-stock-music.com",
    "tribeofnoise.com",
    "loc.gov",
    "nasa.gov",
    "esa.int",
)


class AllowlistProbeError(Exception):
    """Raised when a redirect probe cannot be completed."""


ALLOWED_SCHEMES = frozenset({"http", "https"})
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
MAX_REDIRECTS = 5
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
)


def hostname_is_trusted(hostname: str | None) -> bool:
    """Return True when hostname is exactly a trusted domain or a subdomain of one."""
    if not hostname:
        return False
    host = hostname.lower().rstrip(".")
    if not host or host.startswith("[") or ":" in host:
        return False
    for domain in TRUSTED_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return True
    return False


def is_allowed_url(url: str | None) -> bool:
    """Return True when URL uses http(s) and its hostname is on the allowlist."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        return False
    if parsed.username or parsed.password:
        return False
    return hostname_is_trusted(parsed.hostname)


def resolve_allowed_url(url: str, timeout: float = 5.0) -> str | None:
    """
    Follow redirects while requiring every hop to stay on the allowlist.

    Returns the final URL when the chain is allowed. Returns None when the
    original URL or any redirect target is blocked, the probe fails, or the
    chain is too long.
    """
    current = url.strip()
    headers = {"User-Agent": DEFAULT_USER_AGENT}

    for _ in range(MAX_REDIRECTS + 1):
        if not is_allowed_url(current):
            logger.warning("Blocked ingest URL (host not allowlisted): %s", current)
            return None

        try:
            location = _redirect_location(current, headers=headers, timeout=timeout)
        except AllowlistProbeError:
            logger.warning("Blocked ingest URL (redirect probe failed closed): %s", current)
            return None
        if location is None:
            return current
        if not location:
            logger.warning("Blocked ingest URL (redirect missing Location): %s", current)
            return None
        current = urljoin(current, location)

    logger.warning("Blocked ingest URL (too many redirects): %s", url)
    return None


def _redirect_location(url: str, headers: dict[str, str], timeout: float) -> str | None:
    """Return the next redirect Location, or None when the response is not a redirect."""
    try:
        # Probe with GET so hosts that redirect only GET responses are still checked.
        response = requests.get(
            url,
            headers=headers,
            allow_redirects=False,
            timeout=timeout,
            stream=True,
        )
        response.close()
    except requests.RequestException as exc:
        logger.warning("Redirect probe failed for %s: %s", url, exc)
        raise AllowlistProbeError(str(exc)) from exc

    if response.status_code in REDIRECT_STATUSES or response.is_redirect:
        location = response.headers.get("Location")
        if not location:
            logger.warning("Redirect from %s missing Location header", url)
            return ""
        return location
    return None
