"""Synthetic phone uploads, read receipts and image replies with per-upload access."""

import base64
import hashlib
import io
import json
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from starlens.phone import can_reply
from starlens.receipts import mark_seen, take_notices
from starlens.receive import create_app
from starlens.share import share
from starlens.store import PART_SIZE, Inbox, timestamp


@pytest.fixture
def client(tmp_path):
    credential = secrets.token_urlsafe()
    (tmp_path / "token").write_text(credential)
    with TestClient(
        create_app(tmp_path, tmp_path),
        headers={"Authorization": "Bearer " + credential},
    ) as http:
        yield http


@pytest.fixture
def jpeg():
    data = io.BytesIO()
    exif = Image.Exif()
    exif[270] = "private annotation"
    Image.new("RGB", (320, 160), "teal").save(data, "JPEG", exif=exif)
    return data.getvalue()


def upload(client, key, token, body, *, part=None):
    headers = {
        "Content-Type": "image/jpeg",
        "X-Captured-At": "1700000000000",
        "X-Batch": key,
    }
    if token is not None:
        headers["X-Starlens-Return"] = token
    route = "media"
    if part is not None:
        route = "parts"
        start = part * PART_SIZE
        end = min(len(body), start + PART_SIZE)
        headers["Content-Range"] = f"bytes {start}-{end-1}/{len(body)}"
        body = body[start:end]
    return client.put(f"/v1/{route}/{key}", content=body, headers=headers)


def receipts(client, *pairs):
    response = client.post(
        "/v1/receipts",
        json={"items": [{"id": key, "token": token} for key, token in pairs]},
    )
    assert response.status_code == 200
    assert response.headers["X-Starlens"] == "1"
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()["items"]


def test_return_binding_is_private_and_cannot_change(client, tmp_path, jpeg):
    inbox = Inbox(tmp_path)
    key, token = str(uuid4()), secrets.token_hex(32)
    digest = hashlib.sha256(token.encode("ascii")).digest()
    for invalid in ("a" * 63, "f" * 65, "G" * 64, "A" * 64):
        result = upload(client, key, invalid, jpeg)
        assert result.status_code == 400 and invalid not in result.text
    first = upload(client, key, token, jpeg)
    assert first.status_code == 200
    assert set(first.json()) == {"id", "bytes", "sha256", "expires_at"}
    assert upload(client, key, token, jpeg).json() == first.json()
    assert upload(client, key, None, jpeg).status_code == 409
    changed = secrets.token_hex(32)
    assert upload(client, key, changed, jpeg).status_code == 409
    assert upload(client, key, changed, jpeg, part=0).status_code == 409
    item, path = inbox.get(key)
    assert can_reply(path)
    binding = path.parent / ".return-sha256"
    assert binding.read_bytes() == digest
    assert binding.stat().st_mode & 0o777 == 0o600
    assert token not in json.dumps(item) and digest.hex() not in json.dumps(item)
    assert not receipts(client, (key, changed), ("invalid", token), (key, None))

    old = str(uuid4())
    assert upload(client, old, None, jpeg).status_code == 200
    assert upload(client, old, None, jpeg).status_code == 200
    assert upload(client, old, token, jpeg).status_code == 409
    assert not can_reply(inbox.get(old)[1])
    assert not receipts(client, (old, token))


def test_only_one_return_binding_can_win_a_race(client, jpeg):
    key = str(uuid4())
    tokens = [secrets.token_hex(32) for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as workers:
        one = workers.submit(upload, client, key, tokens[0], jpeg)
        two = workers.submit(upload, client, key, tokens[1], jpeg, part=0)
        statuses = [one.result().status_code, two.result().status_code]
    assert sorted(statuses) == [200, 409]
    assert receipts(client, (key, tokens[statuses.index(200)]))[0]["id"] == key
    assert not receipts(client, (key, tokens[statuses.index(409)]))


def test_first_part_binds_all_retries(client, tmp_path):
    key, token, other = str(uuid4()), secrets.token_hex(32), secrets.token_hex(32)
    body = b"a" * PART_SIZE + b"tail"
    assert upload(client, key, token, body, part=0).status_code == 200
    assert not receipts(client, (key, token))
    assert upload(client, key, other, body).status_code == 409
    assert upload(client, key, other, body, part=0).status_code == 409
    assert upload(client, key, other, body, part=1).status_code == 409
    assert upload(client, key, None, body, part=1).status_code == 409
    with TestClient(
        create_app(tmp_path, tmp_path), headers=client.headers
    ) as restarted:
        done = upload(restarted, key, token, body, part=1)
        assert done.status_code == 200
        assert upload(restarted, key, token, body, part=1).json() == done.json()
        assert upload(restarted, key, other, body, part=1).status_code == 409
        assert receipts(restarted, (key, token))[0]["id"] == key
        assert not receipts(restarted, (key, other))
    old = str(uuid4())
    assert upload(client, old, None, body, part=0).status_code == 200
    assert upload(client, old, token, body, part=1).status_code == 409
    assert upload(client, old, None, body, part=1).status_code == 200
    assert not receipts(client, (old, token))


def test_only_earliest_read_time_is_returned(client, tmp_path, jpeg):
    key, token = str(uuid4()), secrets.token_hex(32)
    assert upload(client, key, token, jpeg).status_code == 200
    inbox = Inbox(tmp_path)
    item, path = inbox.get(key)
    take_notices(inbox, "different-thread")
    (path.parent / ".seen-invalid").symlink_to(tmp_path / "token")
    expected = {
        "id": key,
        "received_at": item["received_at"],
        "expires_at": item["expires_at"],
        "seen_at": None,
        "replies": [],
    }
    assert receipts(client, (key, token)) == [expected]
    mark_seen(inbox, item, "first-thread")
    first = next(path.parent.glob(".seen-" + "?" * 64))
    mark_seen(inbox, item, "second-thread")
    os.utime(first, (1700000000, 1700000000))
    expected["seen_at"] = timestamp(datetime.fromtimestamp(1700000000, UTC))
    assert receipts(client, (key, token), (key, token)) == [expected]


def test_only_live_matching_agent_image_replies(client, tmp_path, jpeg):
    inbox = Inbox(tmp_path)
    key, token = str(uuid4()), secrets.token_hex(32)
    other, other_token = str(uuid4()), secrets.token_hex(32)
    assert upload(client, key, token, jpeg).status_code == 200
    assert upload(client, other, other_token, jpeg).status_code == 200

    def image(parent):
        return share(
            inbox, None, base64.b64encode(jpeg).decode(), 2, None, reply_to=parent
        )

    first, second = image(key), image(key)
    unrelated = [image(other), image(None), other]
    for change in [
        {"kind": "video"},
        {"source": "phone"},
        {"source": "printer"},
        {"reply_to_received_at": "2000-01-01T00:00:00.000000Z"},
        {"expires_at": "2000-01-01T00:00:00.000000Z"},
    ]:
        wrong = image(key)
        item, path = inbox.get(wrong)
        (path.parent / "item.json").write_text(json.dumps(item | change))
        unrelated.append(wrong)
    (status,) = receipts(client, (key, token))
    assert [reply["id"] for reply in status["replies"]] == [first, second]
    assert all(set(r) == {"id", "received_at", "expires_at"} for r in status["replies"])
    assert not receipts(client, (key, other_token), (other, token), (first, token))
    prefix = f"/v1/replies/{key}/"
    headers = {"X-Starlens-Return": token}
    for wrong in unrelated:
        assert client.get(prefix + wrong, headers=headers).status_code == 404
    url = prefix + first
    assert client.get(url).status_code == 404
    assert (
        client.get(url, headers={"X-Starlens-Return": other_token}).status_code == 404
    )
    assert client.get(url + "?max_edge=63", headers=headers).status_code == 422
    assert client.get(url + "?max_edge=2049", headers=headers).status_code == 422
    response = client.get(url + "?max_edge=64", headers=headers)
    assert response.status_code == 200 and response.headers["X-Starlens"] == "1"
    assert response.headers["Content-Type"] == "image/jpeg"
    assert response.headers["Cache-Control"] == "no-store"
    with Image.open(io.BytesIO(response.content)) as preview:
        assert preview.size == (64, 32)
        assert not preview.getexif()

    inbox.delete(key)
    assert not receipts(client, (key, token))
    assert client.get(url, headers=headers).status_code == 404
    assert upload(client, key, token, jpeg).status_code == 200
    assert not receipts(client, (key, token))[0]["replies"]
    assert client.get(url, headers=headers).status_code == 404
    new = image(key)
    item, path = inbox.get(key)
    item["expires_at"] = "2000-01-01T00:00:00.000000Z"
    (path.parent / "item.json").write_text(json.dumps(item))
    assert not receipts(client, (key, token))
    assert client.get(prefix + new, headers=headers).status_code == 404


def test_requires_upload_auth_and_avoids_echoing_tokens(client, jpeg):
    key, token = str(uuid4()), secrets.token_hex(32)
    assert upload(client, key, token, jpeg).status_code == 200
    for data in ({"items": token}, {"token": token}, [token]):
        bad = client.post("/v1/receipts", json=data)
        assert bad.status_code == 400 and token not in bad.text
    assert client.get("/gallery").status_code == 404
    client.headers.pop("authorization")
    body = {"items": [{"id": key, "token": token}]}
    assert client.post("/v1/receipts", json=body).status_code == 401
    assert (
        client.get(
            f"/v1/replies/{key}/{uuid4()}", headers={"X-Starlens-Return": token}
        ).status_code
        == 401
    )
