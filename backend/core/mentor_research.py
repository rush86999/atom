"""Pure normalization of a trusted search-provider response into review evidence.

The input is the JSON-like payload returned by ``provider.web_search`` (Tavily-shaped):
``{"results": [{"title", "url", "content", ...}], "answer": ..., "error": ...}``.
Nothing here fetches URLs, reads application state, or verifies provider claims.
"""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Mapping
from typing import Any, List, Literal, NamedTuple, Optional, Set, Tuple, TypedDict
from urllib.parse import urlsplit

MAX_SOURCES = 5
MAX_EXCERPT_CHARS = 200
MAX_TITLE_CHARS = 160
MAX_DATE_CHARS = 64
MAX_URL_CHARS = 2048
#: Encoded evidence envelope shared with task_lifecycle persistence.
MAX_EVIDENCE_BYTES = 16384
#: Persistence bounds the server-stamped actor identity to this many chars.
EVIDENCE_ACTOR_MAX_CHARS = 200

Status = Literal["no_results", "unavailable", "sources_found"]
_UrlKey = Tuple[str, str, str, str]


def encoded_evidence_bytes(value: Any) -> int:
    """Return the ASCII-safe encoded byte length used by persistence."""
    blob = json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=None)
    return len(blob.encode("utf-8"))


def _evidence_provenance_reserve_bytes() -> int:
    """Worst-case bytes added by persistence-owned provenance fields.

    Mirrors ``_normalize_question_research_evidence``: evidence_id (36
    chars), attached_at (UTC ISO timestamp, at most 32 chars) and attached_by
    (actor id bounded to ``EVIDENCE_ACTOR_MAX_CHARS``). Escaped JSON can
    spend 12 bytes on one astral character, so use that worst case rather
    than an ASCII estimate.
    """
    base = {"notice": None, "sources": [], "status": "unavailable"}
    stamped = {
        **base,
        "evidence_id": "0" * 36,
        "attached_at": "0" * 32,
        "attached_by": "\U0010ffff" * EVIDENCE_ACTOR_MAX_CHARS,
    }
    return encoded_evidence_bytes(stamped) - encoded_evidence_bytes(base)


_EVIDENCE_PROVENANCE_RESERVE_BYTES = _evidence_provenance_reserve_bytes()
_PROVIDER_EVIDENCE_MAX_BYTES = (
    MAX_EVIDENCE_BYTES - _EVIDENCE_PROVENANCE_RESERVE_BYTES
)


class _SourceFields(TypedDict):
    url: str
    title: str
    publisher_host: str
    excerpt: str


class SourceEvidence(_SourceFields, total=False):
    """One bounded citation; ``published_date`` is omitted unless the provider supplied one."""

    published_date: str


class EvidenceResult(TypedDict):
    status: Status
    sources: List[SourceEvidence]
    notice: str


class _UrlInfo(NamedTuple):
    url: str
    publisher: str
    key: _UrlKey


_REVIEW_NOTICE = (
    "At most five sources shown; provider answer and ranking metadata omitted. "
    "Excerpts are unverified leads that may be incomplete, outdated, or conflicting. "
    "Check each linked page."
)
_NO_RESULTS_NOTICE = (
    "The provider returned no usable source records. This does not establish that the "
    "topic has no answer or that no relevant sources exist."
)
_UNAVAILABLE_NOTICE = (
    "Search evidence is unavailable because the provider response could not be used. "
    "This does not establish that no relevant sources exist."
)

_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
_LOCAL_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".lan",
    ".home",
    ".home.arpa",
    ".corp",
    ".intranet",
    ".localdomain",
)


def _clean_text(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())
    return text or None


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[:limit]
    cut = text[: limit - 3].rstrip()
    return f"{cut}..." if cut else text[:limit]


def _public_host(host: str) -> Optional[str]:
    host = host.lower()
    if host.endswith("."):
        host = host[:-1]
    if not host or host.endswith(".") or "%" in host:
        return None

    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        if isinstance(address, ipaddress.IPv6Address) and address.is_site_local:
            return None
        if (
            not address.is_global
            or address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            return None
        return address.compressed

    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None
    if len(ascii_host) > 253:
        return None
    labels = ascii_host.split(".")
    if len(labels) < 2 or not all(_LABEL.fullmatch(label) for label in labels):
        return None
    if labels[-1].isdigit():  # non-canonical numeric IPv4 forms such as "127.1"
        return None
    if ascii_host == "localhost" or ascii_host.endswith(_LOCAL_SUFFIXES):
        return None
    return ascii_host


def _validated_url(value: Any) -> Optional[_UrlInfo]:
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not url or len(url) > MAX_URL_CHARS:
        return None
    if any(ch.isspace() or not ch.isprintable() or ch == "\\" for ch in url):
        return None

    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
        has_userinfo = parts.username is not None or parts.password is not None
    except ValueError:
        return None

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.netloc or host is None:
        return None
    if has_userinfo or "@" in parts.netloc or port == 0:
        return None

    publisher = _public_host(host)
    if publisher is None:
        return None

    netloc = f"[{publisher}]" if ":" in publisher else publisher
    default_port = 443 if scheme == "https" else 80
    if port is not None and port != default_port:
        netloc = f"{netloc}:{port}"
    key = (scheme, netloc, parts.path or "/", parts.query)
    return _UrlInfo(url=url, publisher=publisher, key=key)


def _date_from(record: Mapping[str, Any]) -> Optional[str]:
    for key in ("published_date", "publishedDate", "date"):
        text = _clean_text(record.get(key))
        if text is not None and len(text) <= MAX_DATE_CHARS:
            return text
    return None


def _source_from_record(record: Any) -> Optional[Tuple[_UrlKey, SourceEvidence]]:
    if not isinstance(record, Mapping):
        return None

    title = _clean_text(record.get("title"))
    raw_excerpt = (
        record.get("content")
        if "content" in record
        else record.get("excerpt", record.get("snippet"))
    )
    excerpt = _clean_text(raw_excerpt)
    url_info = _validated_url(record.get("url"))
    if title is None or excerpt is None or url_info is None:
        return None

    source: SourceEvidence = {
        "url": url_info.url,
        "title": _shorten(title, MAX_TITLE_CHARS),
        "publisher_host": url_info.publisher,
        "excerpt": _shorten(excerpt, MAX_EXCERPT_CHARS),
    }
    date = _date_from(record)
    if date is not None:
        source["published_date"] = date
    return url_info.key, source


def _result(status: Status, sources: List[SourceEvidence], notice: str) -> EvidenceResult:
    return {"status": status, "sources": sources, "notice": notice}


def normalize_provider_response(response: Any) -> EvidenceResult:
    """Normalize a trusted search-provider payload into bounded evidence for review.

    ``status`` is ``"unavailable"`` when the payload is missing, malformed, or carries a
    provider error; ``"no_results"`` when a results list yielded no usable public source
    record; and ``"sources_found"`` when at least one unique public source survived.
    Only each source's exact link (``url``), ``title``, ``publisher_host``, bounded
    ``excerpt``, and optional ``published_date`` are kept. Answers, ranking metadata, raw
    content, malformed records, non-public links, duplicate links, and records beyond the
    fifth are omitted. A source whose encoded evidence would exceed the shared 16 KiB
    envelope (leaving room for persistence provenance) is also omitted whole so a URL is
    never truncated or rewritten.
    """
    if not isinstance(response, Mapping):
        return _result("unavailable", [], _UNAVAILABLE_NOTICE)
    if response.get("error") not in (None, "", False):
        return _result("unavailable", [], _UNAVAILABLE_NOTICE)

    raw_results = response.get("results")
    if not isinstance(raw_results, list):
        return _result("unavailable", [], _UNAVAILABLE_NOTICE)

    sources: List[SourceEvidence] = []
    seen: Set[_UrlKey] = set()
    for record in raw_results:
        parsed = _source_from_record(record)
        if parsed is None:
            continue
        key, source = parsed
        if key in seen:
            continue
        candidate_sources = sources + [source]
        candidate = _result(
            "sources_found", candidate_sources, _REVIEW_NOTICE)
        if encoded_evidence_bytes(candidate) > _PROVIDER_EVIDENCE_MAX_BYTES:
            continue
        seen.add(key)
        sources = candidate_sources
        if len(sources) == MAX_SOURCES:
            break

    if not sources:
        return _result("no_results", [], _NO_RESULTS_NOTICE)
    return _result("sources_found", sources, _REVIEW_NOTICE)


__all__ = [
    "EVIDENCE_ACTOR_MAX_CHARS",
    "MAX_EVIDENCE_BYTES",
    "MAX_EXCERPT_CHARS",
    "MAX_SOURCES",
    "EvidenceResult",
    "SourceEvidence",
    "encoded_evidence_bytes",
    "normalize_provider_response",
]
