"""Private return channel scoped to individual uploads, separate from the gallery."""

import asyncio
import hashlib
import re
import stat
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, Response

from .previews import preview
from .store import (
    Conflict,
    Inbox,
    check_return,
    checked_id,
    locked,
    return_digest,
    timestamp,
)


def _digest(token: str) -> bytes:
    if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token):
        raise ValueError("Invalid return token.")
    return hashlib.sha256(token.encode("ascii")).digest()


def upload_binding(request: Request) -> bytes | None:
    values = request.headers.getlist("x-starlens-return")
    if not values:
        return None
    try:
        if len(values) != 1:
            raise ValueError
        return _digest(values[0])
    except ValueError:
        raise HTTPException(400, "Invalid return header.") from None


def can_reply(path: Path) -> bool:
    """Check for a private binding without returning the digest to an MCP client."""
    try:
        return not path.parent.is_symlink() and return_digest(path.parent) is not None
    except (OSError, Conflict):
        return False


def _seen_at(folder: Path) -> str | None:
    times = []
    for marker in folder.glob(".seen-*"):
        info = marker.lstat()
        if stat.S_ISREG(info.st_mode):
            times.append(info.st_mtime)
    return timestamp(datetime.fromtimestamp(min(times), UTC)) if times else None


def _summary(item: dict) -> dict:
    return {key: item[key] for key in ("id", "received_at", "expires_at")}


def _parent(inbox: Inbox, item_id: str, token: str) -> dict | None:
    try:
        binding = _digest(token)
        folder = inbox.root / checked_id(item_id)
        with locked(folder, wait=True):
            item, _ = inbox.get(item_id)
            if item.get("source") != "phone":
                return None
            check_return(folder, binding)
            return {**_summary(item), "seen_at": _seen_at(folder), "replies": []}
    except (ValueError, OSError, Conflict):
        return None


def _belongs_to(item: dict, parent: dict) -> bool:
    # An ID may be reused after deletion. A new upload cannot inherit old replies.
    return (
        item.get("source") == "agent"
        and item.get("kind") == "image"
        and item.get("reply_to") == parent["id"]
        and item["received_at"] >= parent["received_at"]
        and item.get("reply_to_received_at", parent["received_at"])
        == parent["received_at"]
    )


def _receipts(inbox: Inbox, entries: list) -> dict:
    parents = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        item_id = entry.get("id")
        if not isinstance(item_id, str) or item_id in parents:
            continue
        parent = _parent(inbox, item_id, entry.get("token"))
        if parent:
            parents[item_id] = parent
    if parents:
        for item, _ in inbox.active(None):
            parent = parents.get(item.get("reply_to"))
            if parent and _belongs_to(item, parent):
                parent["replies"].append(_summary(item))
        for parent in parents.values():
            parent["replies"].sort(
                key=lambda reply: (reply["received_at"], reply["id"])
            )
    return {"items": list(parents.values())}


def phone_router(inbox: Inbox) -> APIRouter:
    router = APIRouter()

    @router.post("/receipts")
    async def receipts(request: Request):
        # Do not echo submitted credentials through framework validation errors.
        try:
            data = await request.json()
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise ValueError
        except (ValueError, RecursionError):
            raise HTTPException(400, "Expected an items array.") from None
        return await asyncio.to_thread(_receipts, inbox, data["items"])

    @router.get("/replies/{parent_id}/{item_id}")
    def reply(
        parent_id: str,
        item_id: str,
        request: Request,
        max_edge: int = Query(1280, ge=64, le=2048),
    ):
        unavailable = HTTPException(404, "Reply unavailable.")
        tokens = request.headers.getlist("x-starlens-return")
        if len(tokens) != 1:
            raise unavailable
        parent = _parent(inbox, parent_id, tokens[0])
        if not parent:
            raise unavailable
        try:
            with locked(inbox.root / checked_id(item_id), wait=True):
                item, path = inbox.get(item_id)
                if not _belongs_to(item, parent):
                    raise unavailable
                jpeg = preview(item, path, max_edge)
        except (OSError, ValueError):
            raise unavailable from None
        current = _parent(inbox, parent_id, tokens[0])
        if not current or current["received_at"] != parent["received_at"]:
            raise unavailable
        return Response(
            content=jpeg, media_type="image/jpeg", headers={"X-Starlens": "1"}
        )

    return router
