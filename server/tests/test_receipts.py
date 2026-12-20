"""Exercise independent MCP workers against one disposable inbox."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from starlens.receipts import checked_conversation, mark_seen, take_notices, was_seen
from starlens.store import Inbox, filename


@pytest.fixture
def inbox(tmp_path):
    result = Inbox(tmp_path)
    result.prepare()
    return result


def publish(inbox, source="phone", mime="image/jpeg", item_id=None):
    item = {
        "id": item_id or str(uuid4()),
        "mime_type": mime,
        "source": source,
        "bytes": 1,
        "sha256": hashlib.sha256(b"x").hexdigest(),
    }
    with inbox.staging() as folder:
        (folder / filename(mime)).write_bytes(b"x")
        inbox.publish(folder, item, 3)
    return inbox.get(item["id"])


@pytest.mark.parametrize("key", [None, "", " ", "..", "a/b", "a\n", "x" * 257])
def test_invalid_keys(key, inbox):
    with pytest.raises(ValueError):
        take_notices(inbox, key)


def test_independent_conversations_and_restarts(inbox, tmp_path):
    first = checked_conversation(f"test:alpha_1.{uuid4()}")
    second = checked_conversation(str(uuid4()))
    photo, path = publish(inbox)
    assert take_notices(inbox, first) == [photo]
    assert not was_seen(path, first)
    restarted = Inbox(tmp_path)
    assert take_notices(restarted, first) == []
    assert mark_seen(restarted, photo, first)
    assert not mark_seen(inbox, photo, first)
    assert was_seen(path, first)
    assert not was_seen(path, second)
    assert take_notices(restarted, second) == [photo]
    assert not was_seen(path, second)
    assert inbox.get(photo["id"]) == (photo, path)
    for entry in path.parent.iterdir():
        for key in first, second:
            assert key not in entry.name
            assert key.encode() not in entry.read_bytes()
        if entry.name.startswith("."):
            assert entry.stat().st_mode & 0o777 == 0o600


def test_only_claim_matching_unread_shares(inbox):
    photo, _ = publish(inbox)
    clip, _ = publish(inbox, "agent", "video/mp4")
    visible, _ = publish(inbox)
    assert mark_seen(inbox, visible, "thread")
    received = datetime.fromisoformat(clip["received_at"]).astimezone(
        timezone(timedelta(hours=4))
    )
    with pytest.raises(ValueError):
        take_notices(inbox, "thread", since="2001-01-01")
    with pytest.raises(ValueError):
        take_notices(inbox, "thread", ids=[photo["id"], "../private"])
    assert take_notices(inbox, "thread", ids=[]) == []
    assert take_notices(inbox, "thread", since=received.isoformat()) == [clip]
    assert take_notices(inbox, "thread", ids=[clip["id"]]) == []
    assert take_notices(inbox, "thread", ids=[photo["id"]] * 2) == [photo]
    assert take_notices(inbox, "thread") == []


def test_simultaneous_workers_claim_only_once(inbox, tmp_path):
    item, path = publish(inbox)
    with ThreadPoolExecutor(max_workers=8) as workers:
        notices = workers.map(
            lambda _: take_notices(Inbox(tmp_path), "thread"), range(20)
        )
        assert [entry for batch in notices for entry in batch] == [item]
        assert not was_seen(path, "thread")
        readers = workers.map(
            lambda _: mark_seen(Inbox(tmp_path), item, "thread"), range(20)
        )
        assert sum(readers) == 1
    assert was_seen(path, "thread")


def test_cleanup_and_reused_id(inbox):
    item, path = publish(inbox)
    assert take_notices(inbox, "thread") == [item]
    assert mark_seen(inbox, item, "thread")
    inbox.delete(item["id"])
    assert not mark_seen(inbox, item, "other")
    assert not path.parent.exists()
    new, _ = publish(inbox, item_id=item["id"])
    assert not mark_seen(inbox, item, "thread")
    assert not was_seen(path, "thread")
    assert take_notices(inbox, "thread") == [new]
    (path.parent / "item.json").write_text(
        json.dumps(new | {"expires_at": "2000-01-01T00:00:00.000000Z"})
    )
    assert not take_notices(inbox, "other")
    assert not mark_seen(inbox, new, "thread")
    inbox.prune()
    assert not list(inbox.root.iterdir())


def test_receipts_do_not_follow_symlinks(inbox, tmp_path):
    item, path = publish(inbox)
    assert mark_seen(inbox, item, "thread")
    (marker,) = path.parent.glob(".seen-*")
    marker.unlink()
    outside = tmp_path / "elsewhere"
    outside.write_bytes(b"private")
    marker.symlink_to(outside)
    assert not was_seen(path, "thread")
    assert not mark_seen(inbox, item, "thread")
    assert outside.read_bytes() == b"private"
