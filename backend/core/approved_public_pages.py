"""Exact admin-approved public page URLs for keyless ``web_fetch``.

Opt-in only: ``ATOM_PUBLIC_PAGE_URLS`` must be a JSON array of exact public
HTTPS page URLs (no query parameters, fragments, or credentials). Invalid
configuration is treated as off.
"""
import ipaddress
import json
import os
import re
from typing import List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

ENV_VAR = "ATOM_PUBLIC_PAGE_URLS"


def _is_public_https_page_url(url: object) -> bool:
    if not isinstance(url, str) or not url or len(url) > 2048:
        return False
    if any(ch.isspace() or ord(ch) < 32 for ch in url):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port not in (None, 443):
        return False
    if not parsed.hostname:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if "@" in parsed.netloc:
        return False
    if parsed.query or parsed.fragment or "?" in url or "#" in url or ";" in url:
        return False
    host = parsed.hostname.rstrip(".").lower()
    if not host or host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and not ip.is_global:
        return False
    return True


def approved_public_page_urls() -> Tuple[str, ...]:
    """Return the deduplicated allowlist from the environment (empty = off)."""
    raw = (os.getenv(ENV_VAR) or "").strip()
    if not raw:
        return ()
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return ()
    if not isinstance(data, list):
        return ()
    urls: List[str] = []
    for item in data:
        if _is_public_https_page_url(item) and item not in urls:
            urls.append(item)
    return tuple(urls)


_URL_RE = re.compile(r"https?://[^\s\"'<>`]+", re.IGNORECASE)
_TRAILING = ".,;:!?)]}"


def urls_in_text(
    text: str,
    urls: Optional[Sequence[str]] = None,
) -> List[str]:
    """HTTP(S) URL tokens found in text, preserving exact configured URLs.

    Configured addresses are matched before surrounding punctuation is
    stripped, so URL-final ``)`` or ``.`` survives sentence/markdown wrappers.
    Longer paths and different URLs are still left as-is (and rejected).
    """
    configured = tuple(urls) if urls is not None else approved_public_page_urls()
    by_length = sorted(configured, key=len, reverse=True)
    found: List[str] = []
    for match in _URL_RE.finditer(text or ""):
        token = match.group(0)
        for url in by_length:
            if token.startswith(url) and all(
                ch in _TRAILING for ch in token[len(url):]
            ):
                found.append(url)
                break
        else:
            token = token.rstrip(_TRAILING)
            if token:
                found.append(token)
    return found


def requested_approved_public_page_url(
    message: str,
    urls: Optional[Sequence[str]] = None,
) -> Optional[str]:
    """First exact configured URL token present in the message, if any."""
    configured = tuple(urls) if urls is not None else approved_public_page_urls()
    if not message or not configured:
        return None
    approved = set(configured)
    for token in urls_in_text(message, configured):
        if token in approved:
            return token
    return None
