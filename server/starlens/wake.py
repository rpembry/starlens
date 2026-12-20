"""One bounded, local Codex follow-up for an explicit phone photo request."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from .codex_queue import daemon_path, dispatch
from .receipts import release_notice, take_notices
from .store import Inbox, locked, timestamp

WINDOW = 600


def _stamp(when):
    return timestamp(datetime.fromtimestamp(when, UTC))


def _owner(thread):
    if not isinstance(thread, str) or str(UUID(thread)) != thread:
        raise ValueError("A local Codex conversation is required.")
    return hashlib.sha256(thread.encode("ascii")).hexdigest()


def _current(path):
    if path.is_symlink():
        raise ValueError("Invalid request state.")
    try:
        record = json.loads(path.read_text(encoding="ascii"))
    except FileNotFoundError:
        return None
    if record["expires"] <= time.time():
        path.unlink()
        return None
    return record


def launch(inbox, thread, nonce):
    # Keep the short-lived waiter independent of lazy MCP connections. No
    # resident watcher, shell command string, user prompt, or network listener.
    socket = daemon_path()
    if not socket.is_socket():
        raise ValueError("The local Codex daemon is not available.")
    subprocess.run([
        "/usr/bin/systemd-run", "--user", "--quiet", "--collect",
        "--service-type=exec", "--property=RuntimeMaxSec=625s",
        "--property=UMask=0077", "--property=NoNewPrivileges=yes",
        "--working-directory=" + str(Path(__file__).resolve().parents[1]),
        sys.executable, "-E", "-s", "-m", "starlens.wake",
        "--data", str(inbox.root.parent), "--thread", thread,
        "--nonce", nonce, "--socket", str(socket),
    ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=5, check=True)


def request(inbox: Inbox, thread: str, action: str) -> dict:
    owner = _owner(thread)
    if action not in ("request", "cancel", "status"):
        raise ValueError("Use request, cancel or status.")
    inbox.prepare()
    state = inbox.root.parent / ".photo-request"
    # A phone upload has no target conversation. Never broadcast it as an
    # answer to multiple questions or silently replace a different request.
    with locked(state.parent, wait=True):
        current = _current(state)
        if current and current["owner"] != owner:
            return {"status": "busy", "detail": "Another conversation is awaiting the next phone photo."}
        if action == "cancel" and current:
            state.unlink()
            return {"status": "cancelled"}
        if not current and action != "request":
            return {"status": "inactive"}
        if not current:
            now = time.time()
            current = {"owner": owner, "nonce": str(uuid4()), "since": _stamp(now),
                       "expires": now + WINDOW}
            temp = state.with_name(".request-" + current["nonce"])
            try:
                with temp.open("x", encoding="ascii") as f:
                    os.fchmod(f.fileno(), 0o600)
                    json.dump(current, f)
                temp.replace(state)
                launch(inbox, thread, current["nonce"])
            except (OSError, ValueError, subprocess.SubprocessError):
                temp.unlink(missing_ok=True)
                state.unlink(missing_ok=True)
                raise ValueError("Could not start the photo request. Check local Codex and user systemd.") from None
        return {"status": "waiting", "since": current["since"],
                "expires_at": _stamp(current["expires"])}


def wait(inbox: Inbox, thread: str, nonce: str, socket: Path):
    owner = _owner(thread)
    state = inbox.root.parent / ".photo-request"
    deadline = time.monotonic() + WINDOW
    while time.monotonic() < deadline:
        with locked(state.parent, wait=True):
            record = _current(state)
            if not record or record["nonce"] != nonce or record["owner"] != owner:
                return
            candidates = [
                item for item, _ in inbox.active(None)
                if item["source"] == "phone" and item["kind"] == "image"
                and item["received_at"] >= record["since"]
                and item["captured_at"] >= record["since"]
            ]
            if candidates:
                # Consume the request even when a prompt hook or direct preview
                # got there first. No second shot or retry can wake it again.
                state.unlink()
                first = min(candidates, key=lambda i: (i["received_at"], i["id"]))
                notices = take_notices(inbox, thread, since=record["since"], ids=[first["id"]])
                if not notices:
                    return
                break
        time.sleep(0.75)
    else:
        return
    if time.time() >= record["expires"] or not dispatch(socket, thread, record["since"], record["expires"]):
        release_notice(inbox, notices[0], thread)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--thread", required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--nonce", required=True)
    parser.add_argument("--socket", type=Path, required=True)
    args = parser.parse_args()
    wait(Inbox(args.data), args.thread, args.nonce, args.socket)


if __name__ == "__main__":
    main()
