"""Bounded, read-only preview of repeated sent-mail greeting patterns (no writes)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import urllib.parse
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from core.conversation_learning import split_authored_quoted

SENT_LIMIT = 50
PREVIEW_DEADLINE_SECONDS = 45.0
PREFER = 'IdType="ImmutableId", outlook.body-content-type="text"'
_LIST_FIELDS = ("id", "conversationId", "changeKey", "sentDateTime", "isDraft",
                "sender", "from", "toRecipients", "ccRecipients", "bccRecipients")
_DETAIL_FIELDS = _LIST_FIELDS + ("uniqueBody",)
_EMAIL_RE = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")
_GREETING_RE = re.compile(
    r"(?:Hi|Hello|Hey|Dear|Greetings|Good (?:morning|afternoon|evening))"
    r"(?: +[A-Za-z][A-Za-z'’.-]{0,29}){0,3},")
_MAX_GREETING_CHARS = 60
_MIN_INDEPENDENT = 3


def valid_recipient(value: Any) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= 254
            and bool(_EMAIL_RE.fullmatch(value)))


def _is_greeting(value: Any) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= _MAX_GREETING_CHARS
            and value == value.strip() and bool(_GREETING_RE.fullmatch(value)))


def extract_greeting(body: str) -> Optional[str]:
    """Only the first authored line, and only when it is an exact short greeting."""
    authored, _quoted = split_authored_quoted(body)
    for line in authored.splitlines():
        candidate = line.strip()
        if candidate:
            return candidate if _is_greeting(candidate) else None
    return None


def _when(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


@dataclass(frozen=True)
class VerifiedObservation:
    message_id: str
    revision: str
    thread_id: str
    date: str
    greeting: Optional[str] = None


def _unavailable(reason: str) -> dict:
    return {"available": False, "reason": reason, "teaching_grant": False}


class _IncompleteEvidence(Exception):
    """An eligible listed message could not be fully verified."""


def evaluate_greeting_pattern(
    observations: Sequence[VerifiedObservation], *, actor_id: str,
    agent_id: str, recipient: str,
) -> dict:
    """Pure evaluator over verified observations; never returns body facts."""
    if not (isinstance(actor_id, str) and actor_id.strip()
            and isinstance(agent_id, str) and agent_id.strip()
            and valid_recipient(recipient)):
        return _unavailable("invalid_scope")
    seen, rows = set(), []
    for obs in observations:
        valid = (isinstance(obs, VerifiedObservation) and all(
            isinstance(v, str) and v.strip()
            for v in (obs.message_id, obs.revision, obs.thread_id)))
        if not valid or _when(obs.date) is None:
            return _unavailable("incomplete_evidence")
        if obs.message_id in seen:
            return _unavailable("duplicate_evidence")
        seen.add(obs.message_id)
        greeting = obs.greeting if obs.greeting not in (None, "") else None
        if greeting is not None and not _is_greeting(greeting):
            return _unavailable("invalid_observation")
        rows.append((obs, _when(obs.date), greeting))
    greeted = [row for row in rows if row[2]]
    if not greeted:
        return _unavailable("no_repeated_greeting")
    threads: dict = {}
    for row in greeted:
        threads.setdefault(row[0].thread_id, []).append(row)
    representatives = {
        thread_id: max(group, key=lambda row: (row[1], row[0].message_id))
        for thread_id, group in threads.items()}
    counts = Counter(row[2] for row in representatives.values())
    top = max(counts.values())
    leaders = [value for value, count in counts.items() if count == top]
    latest = max(greeted, key=lambda row: (row[1], row[0].message_id))
    if len(leaders) != 1:
        return _unavailable("inconsistent_examples")
    greeting = leaders[0]
    if latest[2] != greeting:
        return _unavailable("conflicting_latest_greeting")
    if (any(len({row[2] for row in group}) != 1 for group in threads.values())
            or len(counts) != 1):
        return _unavailable("inconsistent_examples")
    if counts[greeting] < _MIN_INDEPENDENT:
        return _unavailable("insufficient_independent_conversations")
    chosen = sorted((row for row in representatives.values() if row[2] == greeting),
                    key=lambda row: (row[1], row[0].thread_id, row[0].message_id))
    supporting_references = [{
        "message_id": obs.message_id, "revision": obs.revision,
        "thread_id": obs.thread_id, "sent_at": obs.date, "greeting": greeting,
    } for obs, _sent, _greeting in chosen]
    payload = {"version": 1, "actor_id": actor_id, "agent_id": agent_id,
               "recipient": recipient.casefold(), "greeting": greeting,
               "supporting_references": supporting_references}
    return {
        "available": True, "reason": "repeated_greeting",
        "format_spec": {"greeting": greeting}, "recipient": recipient,
        "independent_count": len(supporting_references),
        "supporting_references": supporting_references,
        "source_revision": hashlib.sha256(json.dumps(
            payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest(),
        "suggestion_for_review": True, "teaching_grant": False,
    }


evaluate_history = evaluate_greeting_pattern


# Provider adapter: verified, bounded Graph reads through one bound service/token.
def _plain_email(value: Any) -> str:
    return value.strip().casefold() if isinstance(value, str) else ""


def _address(value: Any) -> str:
    entry = value.get("emailAddress") if isinstance(value, dict) else None
    return _plain_email(entry.get("address")) if isinstance(entry, dict) else ""


def _exact_one(message: dict, recipient: str) -> bool:
    to, cc, bcc = (message.get(key) for key in (
        "toRecipients", "ccRecipients", "bccRecipients"))
    return (isinstance(to, list) and len(to) == 1 and isinstance(cc, list) and not cc
            and isinstance(bcc, list) and not bcc
            and _address(to[0]) == recipient.casefold())


def _listed_ok(row: Any, mailbox: str, recipient: str) -> bool:
    if not isinstance(row, dict) or not all(
            isinstance(row.get(key), str) and row.get(key).strip()
            for key in ("id", "conversationId", "changeKey")):
        return False
    return (_when(row.get("sentDateTime")) is not None
            and row.get("isDraft") is False
            and _address(row.get("sender")) == mailbox
            and _address(row.get("from")) == mailbox
            and _exact_one(row, recipient))


def _verified_content(detail: Any, listed: dict, mailbox: str, recipient: str) -> Optional[str]:
    if not isinstance(detail, dict):
        return None
    if any(detail.get(key) != listed.get(key)
           for key in ("id", "changeKey", "conversationId")):
        return None
    if (detail.get("sentDateTime") != listed.get("sentDateTime")
            and _when(detail.get("sentDateTime")) != _when(listed.get("sentDateTime"))):
        return None
    if (detail.get("isDraft") is not False
            or _address(detail.get("sender")) != mailbox
            or _address(detail.get("from")) != mailbox
            or not _exact_one(detail, recipient)):
        return None
    body = detail.get("uniqueBody")
    if not isinstance(body, dict):
        return None
    if (str(body.get("contentType") or "").strip().lower() not in ("text", "text/plain")
            or not isinstance(body.get("content"), str)):
        return None
    return body["content"]


def _endpoint(path: str, params: Optional[dict] = None) -> str:
    return f"{path}?{urllib.parse.urlencode(params, safe='$,')}" if params else path


async def _collect_observations(
    service: Any, *, user_id: str, access_token: str, mailbox: str,
    recipient: str, rows: list,
) -> list:
    ids = Counter(row.get("id") for row in rows
                  if isinstance(row, dict) and isinstance(row.get("id"), str))
    observations = []
    incomplete = False
    for row in rows[:SENT_LIMIT]:
        if not _listed_ok(row, mailbox, recipient) or ids[row["id"]] != 1:
            continue
        path = "/me/mailFolders/sentitems/messages/" + urllib.parse.quote(row["id"], safe="")
        try:
            detail = await service._make_graph_request(
                user_id, _endpoint(path, {"$select": ",".join(_DETAIL_FIELDS)}),
                method="GET", access_token=access_token, extra_headers={"Prefer": PREFER})
        except asyncio.CancelledError:
            raise
        except (asyncio.TimeoutError, TimeoutError):
            raise
        except Exception:
            incomplete = True
            continue
        content = _verified_content(detail, row, mailbox, recipient)
        if content is None:
            incomplete = True
            continue
        observations.append(VerifiedObservation(
            message_id=row["id"], revision=row["changeKey"],
            thread_id=row["conversationId"], date=row["sentDateTime"],
            greeting=extract_greeting(content)))
    if incomplete:
        raise _IncompleteEvidence
    return observations


async def _read_history_preview(
    service: Any, *, actor_id: str, agent_id: str, user_id: str,
    mailbox: str, recipient: str,
) -> dict:
    token = await service._get_access_token(user_id)
    if not isinstance(token, str) or not token.strip():
        return _unavailable("mailbox_not_connected")
    headers = {"Prefer": PREFER}
    me = await service._make_graph_request(
        user_id, _endpoint("/me", {"$select": "id,mail"}),
        method="GET", access_token=token, extra_headers=headers)
    if not isinstance(me, dict):
        return _unavailable("provider_unavailable")
    if (not isinstance(me.get("id"), str) or not me["id"].strip()
            or _plain_email(me.get("mail")) != mailbox):
        return _unavailable("mailbox_mismatch")
    listing = await service._make_graph_request(
        user_id, _endpoint("/me/mailFolders/sentitems/messages", {
            "$top": SENT_LIMIT, "$orderby": "sentDateTime desc",
            "$select": ",".join(_LIST_FIELDS)}),
        method="GET", access_token=token, extra_headers=headers)
    rows = listing.get("value") if isinstance(listing, dict) else None
    if not isinstance(rows, list):
        return _unavailable("provider_unavailable")
    observations = await _collect_observations(
        service, user_id=user_id, access_token=token, mailbox=mailbox,
        recipient=recipient, rows=rows)
    return evaluate_greeting_pattern(
        observations, actor_id=actor_id, agent_id=agent_id, recipient=recipient)


async def preview_communication_history(
    service: Any, *, actor_id: str, agent_id: str, user_id: str,
    user_email: str, recipient: str,
) -> dict:
    """Read a bounded preview using one pinned token; never exposes raw errors."""
    if not valid_recipient(recipient):
        return _unavailable("invalid_recipient")
    mailbox = _plain_email(user_email)
    if not valid_recipient(mailbox):
        return _unavailable("mailbox_unavailable")
    if not all(isinstance(value, str) and value.strip()
               for value in (actor_id, agent_id, user_id)):
        return _unavailable("invalid_scope")
    try:
        return await asyncio.wait_for(
            _read_history_preview(
                service, actor_id=actor_id, agent_id=agent_id, user_id=user_id,
                mailbox=mailbox, recipient=recipient),
            timeout=PREVIEW_DEADLINE_SECONDS)
    except (asyncio.TimeoutError, TimeoutError):
        return _unavailable("provider_unavailable")
    except _IncompleteEvidence:
        return _unavailable("incomplete_evidence")
    except Exception:
        return _unavailable("provider_unavailable")
