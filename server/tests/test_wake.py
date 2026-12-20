"""The caller is a disposable conversation. No live Codex process or gallery."""

import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from starlens import wake
from starlens.notify import notice
from starlens.receipts import mark_seen, take_notices, was_seen
from starlens.store import Inbox, filename, timestamp


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    box = Inbox(tmp_path)
    box.prepare()
    box.launches = []
    box.sent = []
    box.owner = str(uuid4())
    monkeypatch.setattr(wake, "launch", lambda *args: box.launches.append(args))
    monkeypatch.setattr(wake, "dispatch", lambda *args: box.sent.append(args) or True)
    return box


def add(box, source="phone", kind="image", old=False):
    item = {"id": str(uuid4()), "kind": kind, "mime_type": kind + "/test",
            "source": source, "sha256": "test", "bytes": 1,
            "captured_at": timestamp(datetime.now(UTC) - timedelta(days=int(old)))}
    with box.staging() as folder:
        (folder / filename(item["mime_type"])).write_bytes(b"x")
        return box.publish(folder, item, 1)


def run(box):
    wake.wait(*box.launches[-1], Path("/unused"))


def test_one_wake_and_no_duplicate_request(inbox):
    add(inbox)
    action = wake.request(inbox, inbox.owner, "request")
    assert action["status"] == "waiting"
    assert (datetime.fromisoformat(action["expires_at"]) -
            datetime.fromisoformat(action["since"])).total_seconds() == 600
    assert wake.request(inbox, inbox.owner, "request") == action
    assert len(inbox.launches) == 1
    for verb in ["request", "cancel", "status"]:
        assert wake.request(inbox, str(uuid4()), verb)["status"] == "busy"
    photo = add(inbox)
    add(inbox)
    run(inbox)
    run(inbox)
    assert len(inbox.sent) == 1 and inbox.sent[0][1] == inbox.owner
    assert inbox.sent[0][2] == action["since"]
    assert wake.request(inbox, inbox.owner, "status")["status"] == "inactive"
    assert not was_seen(inbox.get(photo["id"])[1], inbox.owner)
    assert len(take_notices(inbox, inbox.owner)) == 2


def test_skip_existing_clips_and_agent_uploads(inbox, monkeypatch):
    add(inbox)
    wake.request(inbox, inbox.owner, "request")
    add(inbox, "agent")
    add(inbox, "printer")
    add(inbox, kind="video")
    add(inbox, old=True)
    sleeps = []
    def later(_):
        assert not sleeps
        sleeps.append(True)
        add(inbox)
    monkeypatch.setattr(wake.time, "sleep", later)
    run(inbox)
    assert sleeps and len(inbox.sent) == 1


def test_failed_wake_leaves_ordinary_notice_available(inbox, monkeypatch):
    wake.request(inbox, inbox.owner, "request")
    monkeypatch.setattr(wake, "dispatch", lambda *args: False)
    item = add(inbox)
    run(inbox)
    assert take_notices(inbox, inbox.owner) == [item]
    assert wake.request(inbox, inbox.owner, "status")["status"] == "inactive"


@pytest.mark.parametrize("action", ["cancel", "expire", "seen", "notified", "replace"])
def test_no_late_or_duplicate_delivery(inbox, monkeypatch, action):
    record = wake.request(inbox, inbox.owner, "request")
    item = add(inbox)
    if action in ("cancel", "replace"):
        assert wake.request(inbox, inbox.owner, "cancel")["status"] == "cancelled"
        if action == "replace":
            wake.request(inbox, inbox.owner, "request")
            wake.wait(*inbox.launches[0], Path("/unused"))
            assert not inbox.sent and wake.request(inbox, inbox.owner, "status")["status"] == "waiting"
            return
    elif action == "expire":
        expires = datetime.fromisoformat(record["expires_at"]).timestamp()
        monkeypatch.setattr(wake.time, "time", lambda: expires)
    elif action == "seen":
        mark_seen(inbox, item, inbox.owner)
    else:
        take_notices(inbox, inbox.owner)
    add(inbox)
    run(inbox)
    assert not inbox.sent and not (inbox.root.parent / ".photo-request").exists()


def test_launch_failure_does_not_reserve_the_inbox(inbox, monkeypatch):
    def fail(*args):
        raise OSError
    monkeypatch.setattr(wake, "launch", fail)
    with pytest.raises(ValueError):
        wake.request(inbox, inbox.owner, "request")
    assert wake.request(inbox, inbox.owner, "status")["status"] == "inactive"


def test_count_only_no_interference(inbox):
    event = {"hook_event_name": "UserPromptSubmit", "session_id": inbox.owner, "prompt": "private"}
    first = add(inbox)
    assert notice(inbox, event | {"agent_id": "child"}) is None
    result = notice(inbox, event)
    assert "1 photo" in result["hookSpecificOutput"]["additionalContext"]
    assert not any(s in json.dumps(result) for s in ["private", first["id"], inbox.owner])
    assert notice(inbox, event) is None
    add(inbox, kind="video")
    result = notice(inbox, event | {"hook_event_name": "PostToolUse"})
    assert "1 video" in result["hookSpecificOutput"]["additionalContext"]
    assert "photo" not in result["hookSpecificOutput"]["additionalContext"]


@pytest.mark.parametrize("remote", [False, True])
def test_only_local_thread_can_request(tmp_path, remote):
    args = ["-m", "starlens.mcp_server", "--data", str(tmp_path), "--codex-wake"]
    if remote:
        args.append("--remote")
    params = StdioServerParameters(command=sys.executable, args=args, cwd=Path(__file__).resolve().parents[1])
    tool = "starlens_request_photo"

    async def exercise():
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            names = {t.name for t in (await session.list_tools()).tools}
            assert (tool in names) is not remote
            if remote:
                return
            assert (await session.call_tool(tool, {"action": "status"})).isError
            assert (await session.call_tool(tool, {"action": "status"}, meta={
                "threadId": str(uuid4()), "sessionId": str(uuid4())})).isError
            response = await session.call_tool(tool, {"action": "status"}, meta={"threadId": str(uuid4())})
            assert response.structuredContent == {"status": "inactive"}

    asyncio.run(exercise())
