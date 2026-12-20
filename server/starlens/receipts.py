"""Conversation receipts live and expire with the media they describe."""

import hashlib
import os
import re
import stat
from datetime import datetime
from pathlib import Path

from .store import Inbox, checked_id, locked, timestamp


def checked_conversation(value: str) -> str:
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}", value)
        or not any(c.isalnum() for c in value)
    ):
        raise ValueError("Expected a stable conversation key of up to 256 characters.")
    return value


def _key(item_id: str, conversation: str) -> str:
    # Avoid storing the conversation ID or a shared identifier across items.
    return hashlib.sha256(f"{item_id}:{conversation}".encode()).hexdigest()


def _exists(marker: Path) -> bool:
    try:
        return stat.S_ISREG(marker.lstat().st_mode)
    except FileNotFoundError:
        return False


def was_seen(path: Path, conversation: str) -> bool:
    """Check the original path returned by Inbox.get without reading the media."""
    folder = path.parent
    key = _key(checked_id(folder.name), checked_conversation(conversation))
    return _exists(folder / f".seen-{key}")


def _record(inbox: Inbox, item: dict, conversation: str, *, notice: bool) -> bool:
    item_id = checked_id(item["id"])
    folder = inbox.root / item_id
    key = _key(item_id, conversation)
    seen = folder / f".seen-{key}"
    marker = folder / f".notified-{key}" if notice else seen
    if _exists(marker) or (notice and _exists(seen)):
        return False
    try:
        # Serialize with deletion, expiry and other readers. Recheck the original
        # receipt so a re-upload under the same ID cannot inherit an old view.
        with locked(folder, wait=True) as fd:
            try:
                current, _ = inbox.get(item_id)
            except ValueError:
                return False
            if any(current[k] != item[k] for k in ("received_at", "sha256")):
                return False
            if notice and _exists(seen):
                return False
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
            os.close(os.open(marker.name, flags, 0o600, dir_fd=fd))
            return True
    except (FileNotFoundError, FileExistsError, NotADirectoryError):
        return False


def mark_seen(inbox: Inbox, item: dict, conversation: str) -> bool:
    """Return True only for the first successful view of this live share."""
    return _record(inbox, item, checked_conversation(conversation), notice=False)


def release_notice(inbox: Inbox, item: dict, conversation: str) -> None:
    """Allow an ordinary hook notice after definite failure to deliver a wake."""
    item_id = checked_id(item["id"])
    key = _key(item_id, checked_conversation(conversation))
    try:
        with locked(inbox.root / item_id, wait=True) as fd:
            current, _ = inbox.get(item_id)
            if all(current[k] == item[k] for k in ("received_at", "sha256")):
                os.unlink(f".notified-{key}", dir_fd=fd)
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return


def take_notices(
    inbox: Inbox,
    conversation: str,
    *,
    since: str | None = None,
    ids: list[str] | None = None,
) -> list[dict]:
    """Claim each new unread arrival once, leaving it unread until viewed."""
    conversation = checked_conversation(conversation)
    if since is not None:
        parsed = datetime.fromisoformat(since)
        if parsed.tzinfo is None:
            raise ValueError("since requires a timezone, such as Z for UTC.")
        since = timestamp(parsed)
    if ids is not None:
        # Reject an invalid request before consuming any notices.
        ids = [checked_id(value) for value in ids]
    result = []
    for item, _ in inbox.active(ids):
        if since is not None and item["received_at"] < since:
            continue
        if _record(inbox, item, conversation, notice=True):
            result.append(item)
    result.sort(key=lambda item: (item["received_at"], item["id"]), reverse=True)
    return result
