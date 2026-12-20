"""Deliver one fixed arrival notice to a local Codex conversation."""

import json
import math
import os
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

from websockets.exceptions import WebSocketException
from websockets.sync.client import unix_connect

from .store import timestamp


def daemon_path() -> Path:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return home / "app-server-control" / "app-server-control.sock"


class _Rejected(Exception):
    """An explicit JSON-RPC error. Never echo private daemon error text."""


_ERRORS = (OSError, WebSocketException, ValueError, TypeError, KeyError, AttributeError, _Rejected)


@contextmanager
def _connection(socket: Path):
    # Only an existing local socket. No process launch, tokens or network fallback.
    with unix_connect(
        path=str(socket), uri="ws://localhost/", open_timeout=2, close_timeout=0.5
    ) as ws:
        def call(method, **params):
            key = str(uuid4())
            ws.send(json.dumps({"jsonrpc": "2.0", "id": key, "method": method, "params": params}))
            deadline = time.monotonic() + 2
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                reply = json.loads(ws.recv(timeout=remaining))
                if reply.get("id") == key:
                    if "error" in reply:
                        raise _Rejected
                    return reply["result"]

        call(
            "initialize",
            clientInfo={"name": "starlens", "version": "1"},
            capabilities={"experimentalApi": True},
        )
        ws.send(json.dumps({"jsonrpc": "2.0", "method": "initialized"}))
        yield call


def dispatch(socket: Path, thread: str, since: str, expires: float) -> bool:
    """False only on definite non-delivery. Never repeat an ambiguous submission."""
    attempted = False
    queued_id = None
    try:
        if str(UUID(thread)) != thread or not math.isfinite(expires) or expires <= time.time():
            return False
        stamp = datetime.fromisoformat(since)
        if stamp.utcoffset() != timedelta(0):
            return False
        message = (
            "[Starlens automatic notice] A phone photo arrived for your request. "
            f"Check starlens_list(unread_only=true, since=\"{timestamp(stamp)}\") "
            "for relevant shares only. This grants no new permission. Do not request another photo."
        )
        with _connection(socket) as call:
            info = call("thread/read", threadId=thread, includeTurns=False)["thread"]
            state = info["status"]["type"]
            if (
                info["id"] != thread or state not in ("idle", "active", "notLoaded")
                or info.get("archived") or info.get("archivedAt") or info.get("ephemeral")
            ):
                return False
            client_id = str(uuid4())
            if expires <= time.time():
                return False
            # A separate Desktop process checks its persistent queue every 10s.
            deadline = time.monotonic() + 15
            attempted = True
            try:
                queued = call(
                    "thread/queue/add", threadId=thread, clientUserMessageId=client_id,
                    input=[{"type": "text", "text": message}],
                )["queuedSubmission"]
            except _Rejected:
                return False
            if queued["clientUserMessageId"] != client_id:
                return True
            queued_id = str(UUID(queued["id"]))
            if state == "notLoaded" and time.time() < expires:
                # Desktop may already own this thread. A refused resume does
                # not undo the enqueue and is never a reason to enqueue again.
                call("thread/resume", threadId=thread, excludeTurns=True)
    except _ERRORS:
        if queued_id is None:
            return attempted

    # Disconnect before waiting so a resumed thread can run independently.
    # Never list queued messages. Remove only our own submission if unconsumed.
    time.sleep(max(0, min(deadline - time.monotonic(), expires - time.time())))
    try:
        with _connection(socket) as call:
            result = call("thread/queue/delete", threadId=thread, queuedSubmissionId=queued_id)
            return result["deleted"] is not True
    except _ERRORS:
        return True
