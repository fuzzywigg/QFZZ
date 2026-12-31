"""
External Content Fetcher for QFZZ.
Uses yt-dlp to download audio from various hosting services (YouTube, SoundCloud, etc.)
"""

import logging
import os
import re
import uuid
from typing import Any
from urllib.parse import unquote, urljoin

import requests

from qfzz.library.allowlist import is_allowed_url, resolve_allowed_url
from yt_dlp.utils import DownloadError

from qfzz.library.ytdlp_allowlist import AllowlistYoutubeDL

logger = logging.getLogger(__name__)


def media_urls_from_info(info: dict[str, Any], base_url: str) -> list[str]:
    """Collect page and media URLs from a yt-dlp info dict."""
    urls: list[str] = []
    for key in ("webpage_url", "original_url", "url"):
        value = info.get(key)
        if value:
            urls.append(urljoin(base_url, value))
    for collection_name in ("formats", "requested_formats"):
        for item in info.get(collection_name) or []:
            value = item.get("url") if isinstance(item, dict) else None
            if value:
                urls.append(urljoin(base_url, value))
    return urls


class ContentFetcher:
    """Fetcher for external audio content."""

    def __init__(self, download_dir: str = "./qfzz_audio_content"):
        self.download_dir = download_dir
        os.makedirs(download_dir, exist_ok=True)

    def fetch_from_url(self, url: str) -> dict[str, Any] | None:
        """
        Download audio from a URL.

        Refuses URLs whose hostname is not on the trusted-domain allowlist,
        including lookalike hosts and redirect targets that leave the allowlist.
        """
        if not is_allowed_url(url):
            logger.error("Refusing non-allowlisted ingest URL: %s", url)
            return None

        resolved_url = resolve_allowed_url(url)
        if not resolved_url:
            logger.error("Refusing ingest URL after redirect allowlist check: %s", url)
            return None

        ydl_opts = {
            "format": "bestaudio/best",
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ],
            "outtmpl": f"{self.download_dir}/%(id)s.%(ext)s",
            "quiet": True,
            "no_warnings": True,
            # Add User-Agent to yt-dlp to avoid blocks
            "http_headers": {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
            },
            # Keep downloads inside yt-dlp's HTTP handlers so redirect hops stay allowlisted.
            "external_downloader": "native",
            "hls_prefer_native": True,
        }

        try:
            with AllowlistYoutubeDL(ydl_opts) as ydl:
                logger.info(f"Attempting fetch from source: {resolved_url}")
                info = ydl.extract_info(resolved_url, download=False)
                if info.get("is_live") or any(
                    isinstance(fmt, dict) and fmt.get("is_live")
                    for fmt in (info.get("formats") or []) + (info.get("requested_formats") or [])
                ):
                    logger.error("Refusing live stream ingest URL: %s", resolved_url)
                    return None
                for media_url in media_urls_from_info(info, resolved_url):
                    if not resolve_allowed_url(media_url):
                        logger.error(
                            "Refusing extracted media URL off the allowlist: %s", media_url
                        )
                        return None

                info = ydl.extract_info(resolved_url, download=True)
                for media_url in media_urls_from_info(info, resolved_url):
                    if not is_allowed_url(media_url):
                        logger.error(
                            "Refusing download whose media URL left the allowlist: %s", media_url
                        )
                        return None

                # Metadata mapping
                track_meta = {
                    "title": info.get("title", "Unknown Title"),
                    "artist": info.get("uploader", info.get("artist", "Unknown Artist")),
                    "filename": f"{info['id']}.mp3",
                    "genre": "External",
                    "duration": info.get("duration", 0),
                    "source_url": url,
                }

                logger.info(f"Successfully downloaded via yt-dlp: {track_meta['title']}")
                return track_meta

        except DownloadError as e:
            if "Blocked" in str(e):
                logger.error("Refusing blocked yt-dlp ingest: %s", e)
                return None
            logger.warning(f"yt-dlp failed: {e}. Attempting direct download fallback...")
        except Exception as e:
            logger.warning(f"yt-dlp failed: {e}. Attempting direct download fallback...")

            # Fallback for direct files (and some others if we can scrape)
            # We allow fallback if it LOOKS like a file or if the user forced it
            if True:  # Always try fallback if yt-dlp fails, worst case it fails too
                try:
                    filename = f"direct_{uuid.uuid4().hex[:8]}.mp3"
                    filepath = os.path.join(self.download_dir, filename)

                    # Add headers to direct request
                    headers = {
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
                    }

                    # Verify content type before downloading big files
                    head_resp = requests.head(
                        resolved_url, headers=headers, allow_redirects=False, timeout=5
                    )
                    content_type = head_resp.headers.get("Content-Type", "").lower()

                    if "html" in content_type and not resolved_url.lower().endswith(
                        (".mp3", ".wav", ".ogg")
                    ):
                        # It's an HTML page and we failed yt-dlp.
                        # We can't do magic here without more complex scrapers.
                        logger.error("URL is HTML and yt-dlp failed. Cannot extract audio.")
                        return None

                    current_url = resolved_url
                    response = None
                    for _ in range(6):
                        if not is_allowed_url(current_url):
                            logger.error(
                                "Refusing direct download hop off the allowlist: %s", current_url
                            )
                            return None
                        response = requests.get(
                            current_url,
                            stream=True,
                            headers=headers,
                            timeout=30,
                            allow_redirects=False,
                        )
                        if response.is_redirect or response.status_code in {
                            301,
                            302,
                            303,
                            307,
                            308,
                        }:
                            location = response.headers.get("Location")
                            response.close()
                            if not location:
                                logger.error("Refusing direct download redirect without Location")
                                return None
                            current_url = urljoin(current_url, location)
                            continue
                        break
                    else:
                        logger.error("Refusing direct download after too many redirects")
                        return None
                    response.raise_for_status()

                    with open(filepath, "wb") as f:
                        for chunk in response.iter_content(chunk_size=8192):
                            f.write(chunk)

                    # Smart Metadata Parsing
                    original_name = os.path.basename(resolved_url)
                    # Decode URL encoding
                    try:
                        clean_name = unquote(original_name)
                    except Exception:
                        clean_name = original_name

                    # Remove extension
                    clean_name = os.path.splitext(clean_name)[0]

                    # Normalize separators
                    # Replace underscores with spaces for clearer extraction, unless it looks like a specifically formatted ID
                    clean_name_spaces = clean_name.replace("_", " ").replace("-", " - ")

                    # Heuristics for Artist - Title
                    # We assume "Artist - Title" format often
                    artist = "Unknown Artist"
                    title = clean_name

                    # Try splitting by " - " (which we ensured exists for dashes)
                    parts = clean_name_spaces.split(" - ")
                    if len(parts) >= 2:
                        artist = parts[0].strip().title()
                        title = " - ".join(parts[1:]).strip().title()
                    elif " by " in clean_name_spaces.lower():
                        parts = re.split(r" by ", clean_name_spaces, flags=re.IGNORECASE)
                        title = parts[0].strip().title()
                        artist = parts[1].strip().title()

                    # Cleanup title
                    if "_" in title:
                        title = title.replace("_", " ").title()

                    # Remove common junk from title
                    title = re.sub(
                        r"\s*\(.*?\)", "", title
                    ).strip()  # Remove parenthesis content like (Original Mix)

                    track_meta = {
                        "title": title,
                        "artist": artist,
                        "filename": filename,
                        "genre": "External_Direct",
                        "duration": 0,
                        "source_url": url,
                    }
                    logger.info(f"Successfully downloaded via direct link: {title} by {artist}")
                    return track_meta

                except Exception as direct_e:
                    logger.error(f"Direct download also failed: {direct_e}")
                    return None

            return None
