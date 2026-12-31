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


def urls_in_text(text: str) -> List[str]:
    """HTTP(S) URL tokens found in text, trailing punctuation stripped."""
    return [
        token for token in (
            m.group(0).rstrip(_TRAILING)
            for m in _URL_RE.finditer(text or "")
        ) if token
    ]


def requested_approved_public_page_url(
    message: str,
    urls: Optional[Sequence[str]] = None,
) -> Optional[str]:
    """First exact configured URL token present in the message, if any."""
    configured = tuple(urls) if urls is not None else approved_public_page_urls()
    if not message or not configured:
        return None
    approved = set(configured)
    for token in urls_in_text(message):
        if token in approved:
            return token
    return None
