"""Synthetic uploads and real stdio MCP sessions. No phone or credentials needed."""

import asyncio
import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

from starlens.receive import create_app
from starlens.store import PART_SIZE, Inbox


@pytest.fixture
def client(tmp_path):
    token = str(uuid4())
    (tmp_path / "token").write_text(token + "\n")
    with TestClient(
        create_app(tmp_path, tmp_path), headers={"Authorization": "Bearer " + token}
    ) as http:
        yield http


@pytest.fixture
def headers():
    return {
        "X-Batch": str(uuid4()),
        "X-Captured-At": "1700000000000",
        "Content-Type": "image/jpeg",
    }


@pytest.fixture
def jpeg():
    buffer = io.BytesIO()
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "Test description"
    Image.new("RGB", (180, 90), "navy").save(buffer, "JPEG", exif=exif)
    return buffer.getvalue()


def test_private_endpoints(client, headers, jpeg, tmp_path):
    url = f"/v1/media/{uuid4()}"
    response = client.get("/v1/check")
    assert response.json() == {"ok": True}
    assert response.headers["X-Starlens"] == "1"
    assert response.headers["Cache-Control"] == "no-store"
    assert client.get("/v1/check/", follow_redirects=False).status_code == 404
    assert client.get("/openapi.json").status_code == 404
    assert client.get(url).status_code == 405
    client.headers.pop("authorization")
    assert client.get("/v1/check").status_code == 401
    assert client.put(url, headers=headers, content=jpeg).status_code == 401
    headers["Authorization"] = "Bearer wrong"
    assert (
        client.put(
            url.replace("media", "parts"), headers=headers, content=jpeg
        ).status_code
        == 401
    )
    assert list(Inbox(tmp_path).root.iterdir()) == []


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"X-Retention-Days": "0"}, 400),
        ({"X-Retention-Days": "31"}, 400),
        ({"X-Batch": "bad"}, 400),
        ({"X-Captured-At": "not-a-time"}, 400),
        ({"Content-Type": "text/html"}, 415),
        ({"Content-Type": "image/../../config"}, 415),
        ({"Content-Length": "50000"}, 400),
        ({"Content-Range": "bytes 0-9/50"}, 400),
    ],
)
def test_bad_requests_leave_no_files(client, tmp_path, headers, change, status, jpeg):
    response = client.put(
        f"/v1/media/{uuid4()}", headers=headers | change, content=jpeg
    )
    assert response.status_code == status
    assert not list(Inbox(tmp_path).root.iterdir())


def test_retries_concurrency_and_expiry(client, tmp_path, headers, jpeg):
    inbox = Inbox(tmp_path)
    key = str(uuid4())
    url = f"/v1/media/{key}"

    def send(_):
        return client.put(url, headers=headers, content=jpeg)

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(send, range(3)))
    for result in results:
        assert result.status_code == 200
        assert result.headers["X-Starlens"] == "1"
        assert result.json() == results[0].json()
    assert result.json()["sha256"] == hashlib.sha256(jpeg).hexdigest()
    assert client.put(url, headers=headers, content=jpeg + b"!").status_code == 409
    item, path = inbox.get(key)
    assert path.read_bytes() == jpeg
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert item["captured_at"] == "2023-11-14T22:13:20.000000Z"
    assert datetime.fromisoformat(item["expires_at"]) - datetime.fromisoformat(
        item["received_at"]
    ) == timedelta(days=3)
    (path.parent / "item.json").write_text(
        json.dumps(item | {"expires_at": item["captured_at"]})
    )
    with pytest.raises(ValueError, match="expired"):
        inbox.get(key)
    assert not list(inbox.active(None))
    assert path.exists()
    inbox.prune()
    assert not path.exists()


def test_parts_restart_gaps_duplicates(client, tmp_path, headers):
    key = str(uuid4())
    url = f"/v1/parts/{key}"
    data = b"A" * PART_SIZE + b"tail"
    inbox = Inbox(tmp_path)
    headers.update({"Content-Type": "video/mp4", "X-Retention-Days": "5"})

    def put(start, section):
        part = f"bytes {start}-{start + len(section) - 1}/{len(data)}"
        return client.put(
            url, headers=headers | {"Content-Range": part}, content=section
        )

    assert put(0, b"partial").status_code == 400
    assert put(PART_SIZE, data[PART_SIZE:]).status_code == 409
    first = put(0, data[:PART_SIZE])
    assert first.status_code == 200 and first.headers["X-Starlens"] == "1"
    assert put(0, data[:PART_SIZE]).status_code == 200
    assert put(0, b"B" * PART_SIZE).status_code == 409
    assert not list(inbox.active(None))
    # A new app instance can finish a previous process's transfer.
    with TestClient(
        create_app(tmp_path, tmp_path), headers=client.headers
    ) as restarted:
        client = restarted
        done = put(PART_SIZE, data[PART_SIZE:])
        assert done.status_code == 200
        assert done.json()["sha256"] == hashlib.sha256(data).hexdigest()
        assert done.json() == put(PART_SIZE, data[PART_SIZE:]).json()
        assert put(0, data[:PART_SIZE]).status_code == 200
        assert put(PART_SIZE, b"nope").status_code == 409
    item, path = inbox.get(key)
    assert path.read_bytes() == data
    assert datetime.fromisoformat(item["expires_at"]) - datetime.fromisoformat(
        item["received_at"]
    ) == timedelta(days=5)
    assert list(inbox.root.iterdir()) == [path.parent]


def test_stale_files_and_path_safety(client, tmp_path):
    inbox = Inbox(tmp_path)
    outside = tmp_path / "private"
    outside.mkdir()
    key = str(uuid4())
    (inbox.root / key).symlink_to(outside)
    with pytest.raises(ValueError):
        inbox.get(key)
    with pytest.raises(ValueError):
        inbox.get("../private")
    stale = inbox.root / f".parts-{uuid4()}"
    stale.mkdir()
    ancient = time.time() - 86401
    os.utime(stale, (ancient, ancient))
    with inbox.staging() as active:
        os.utime(active, (ancient, ancient))
        inbox.prune()
        assert active.exists()
        assert not stale.exists()
    assert outside.is_dir()


def stdio_params(tmp_path, remote):
    args = ["-m", "starlens.mcp_server", "--data", str(tmp_path)]
    if remote:
        args.append("--remote")
    return StdioServerParameters(
        command=sys.executable, args=args, cwd=Path(__file__).resolve().parents[1]
    )


@pytest.mark.parametrize("remote", [False, True])
def test_real_mcp_stdio(client, headers, tmp_path, jpeg, remote):
    key = str(uuid4())
    params = stdio_params(tmp_path, remote)

    async def exercise():
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert {t.name for t in tools} == {
                "starlens_list",
                "starlens_get",
                "starlens_preview",
                "starlens_read",
                "starlens_mark_viewed",
                "starlens_notifications",
                "starlens_share",
                "starlens_printer_peek",
            }
            assert {t.name for t in tools if t.annotations.readOnlyHint} == {
                "starlens_list", "starlens_get",
            }
            start = (await session.call_tool("starlens_list", {})).structuredContent
            assert start["count"] == 0
            pending = asyncio.create_task(
                session.call_tool(
                    "starlens_list",
                    {
                        "since": start["checked_at"],
                        "wait_seconds": 5,
                        "batch": headers["X-Batch"],
                    },
                )
            )
            await asyncio.sleep(0.1)
            response = client.put(f"/v1/media/{key}", headers=headers, content=jpeg)
            assert response.status_code == 200
            result = await pending
            assert not result.isError
            (item,) = result.structuredContent["items"]
            assert item["id"] == key
            assert ("path" in item) is not remote
            if not remote:
                assert Path(item["path"]).read_bytes() == jpeg
            assert (
                item
                == (
                    await session.call_tool("starlens_get", {"id": key})
                ).structuredContent
            )
            assert (
                await session.call_tool("starlens_get", {"id": "../private"})
            ).isError
            assert (
                await session.call_tool("starlens_list", {"since": "2020-01-01"})
            ).isError
            unmatched = await session.call_tool(
                "starlens_list", {"ids": [str(uuid4())]}
            )
            assert unmatched.structuredContent["count"] == 0
            preview = await session.call_tool(
                "starlens_preview", {"id": key, "max_edge": 80}
            )
            assert preview.content[0].mimeType == "image/jpeg"
            with Image.open(
                io.BytesIO(base64.b64decode(preview.content[0].data))
            ) as image:
                assert image.size == (40, 80)
                assert not image.getexif()
            original = bytearray()
            offset = 0
            while offset is not None:
                result = await session.call_tool(
                    "starlens_read", {"id": key, "offset": offset, "length": 311}
                )
                chunk = json.loads(result.content[0].text)
                assert chunk["offset"] == len(original)
                original.extend(base64.b64decode(chunk["base64"]))
                offset = chunk["next_offset"]
            assert original == jpeg

            local = tmp_path / "camera.JPG"
            local.write_bytes(jpeg)
            path = {"path": str(local)}
            inline = {"base64_data": base64.b64encode(jpeg).decode()}
            if remote:
                assert (await session.call_tool("starlens_share", path)).isError
            for invalid in (
                {},
                path | inline,
                {"path": "relative.jpg"},
                {"base64_data": "!"},
                {
                    "base64_data": base64.b64encode(
                        b"text masquerading as media"
                    ).decode()
                },
                inline | {"retention_days": 31},
            ):
                assert (await session.call_tool("starlens_share", invalid)).isError
            options = inline if remote else path
            response = await session.call_tool(
                "starlens_share",
                options | {"retention_days": 1, "batch": headers["X-Batch"]},
            )
            assert not response.isError
            shared = response.structuredContent
            assert shared["id"] != key and shared["source"] == "agent"
            assert (
                shared["mime_type"] == "image/jpeg" and shared["batch"] == item["batch"]
            )
            assert ("path" in shared) is not remote
            assert datetime.fromisoformat(
                shared["expires_at"]
            ) - datetime.fromisoformat(shared["received_at"]) == timedelta(days=1)
            local.write_bytes(b"changed independently")
            assert Inbox(tmp_path).get(shared["id"])[1].read_bytes() == jpeg
            all_shares = (
                await session.call_tool("starlens_list", {})
            ).structuredContent
            assert [x["source"] for x in all_shares["items"]] == ["agent", "phone"]

    asyncio.run(exercise())


@pytest.mark.parametrize("remote", [False, True])
def test_conversation_receipts_stdio(client, headers, tmp_path, jpeg, remote):
    """Two conversations share a connection, while views and notices stay separate."""
    params = stdio_params(tmp_path, remote)
    a = {"sessionId": str(uuid4())}
    b = {"threadId": str(uuid4())}

    def upload(data, mime="image/jpeg"):
        key = str(uuid4())
        result = client.put(
            f"/v1/media/{key}", headers=headers | {"Content-Type": mime}, content=data
        )
        assert result.status_code == 200
        return key

    async def exercise():
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()

            async def call(tool, meta=a, **args):
                result = await session.call_tool("starlens_" + tool, args, meta=meta)
                assert not result.isError
                if remote:
                    assert str(tmp_path) not in result.model_dump_json()
                return result.structuredContent or result.content

            async def counts(meta=a, **args):
                notice = await call("notifications", meta, **args)
                assert set(notice) == {"photos", "videos", "checked_at"}
                return notice["photos"], notice["videos"]

            pending = asyncio.create_task(counts(wait_seconds=5))
            await asyncio.sleep(0.1)
            photo = upload(jpeg)
            assert await pending == (1, 0)
            assert await counts() == (0, 0)
            assert await counts(b) == (1, 0)

            # Calls lacking identity retain metadata-only compatibility. They
            # cannot use a global read state or override a different session.
            assert (await call("list", None))["unread_count"] is None
            assert "unread" not in await call("get", None, id=photo)
            for tool, args in (
                ("starlens_list", {"unread_only": True}),
                ("starlens_mark_viewed", {"ids": [photo]}),
                ("starlens_notifications", {}),
            ):
                assert (await session.call_tool(tool, args)).isError
            assert (await session.call_tool(
                "starlens_list", {"conversation_id": b["threadId"]}, meta=a
            )).isError
            await call("preview", None, id=photo)
            assert (await call("get", id=photo))["unread"]
            assert (await call("list", unread_only=True))["unread_count"] == 1
            await call("preview", id=photo)
            assert not (await call("get", id=photo))["unread"]
            assert (await call("list", unread_only=True))["total"] == 0
            assert (await call("get", b, id=photo))["unread"]
            assert (await call("get", None, conversation_id=b["threadId"], id=photo))["unread"]

            broken = upload(b"malformed photo")
            video = upload(b"synthetic clip", "video/mp4")
            failed = await session.call_tool("starlens_preview", {"id": broken}, meta=a)
            assert failed.isError and str(tmp_path) not in failed.model_dump_json()
            assert (await call("get", id=broken))["unread"]
            assert await counts() == (1, 1)
            assert await counts() == (0, 0)
            first = await call("list", unread_only=True, limit=1)
            assert first["total"] == first["unread_count"] == 2
            assert first["count"] == first["next_offset"] == 1
            second = await call("list", unread_only=True, limit=1, offset=1)
            assert second["next_offset"] is None
            assert [x["id"] for x in first["items"] + second["items"]] == [video, broken]
            assert (await call("list", ids=[photo, video]))["unread_count"] == 1

            await call("read", b, id=photo, length=1)
            assert (await call("get", b, id=photo))["unread"]
            await call("read", b, id=photo)
            assert not (await call("get", b, id=photo))["unread"]
            assert await call("mark_viewed", ids=[video, video]) == {"marked": 1}
            assert await call("mark_viewed", ids=[video]) == {"marked": 0}
            assert (await call("get", b, id=video))["unread"]
            assert await counts(b) == (1, 1)

            shared = await call("share", base64_data=base64.b64encode(jpeg).decode())
            assert shared["source"] == "agent" and not shared["unread"]
            assert (await call("get", b, id=shared["id"]))["unread"]
            assert await counts() == (0, 0)
            assert await counts(b) == (1, 0)
            assert await counts(b) == (0, 0)

    asyncio.run(exercise())


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="video test needs ffmpeg")
def test_video_frame(client, tmp_path, headers):
    from starlens.mcp_server import create_server

    video = tmp_path / "synthetic.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=320x240:d=0.5",
            "-vcodec",
            "mpeg4",
            "-an",
            str(video),
        ],
        check=True,
    )
    key = str(uuid4())
    headers["Content-Type"] = "video/mp4"
    response = client.put(
        f"/v1/media/{key}", headers=headers, content=video.read_bytes()
    )
    assert response.status_code == 200
    server = create_server(tmp_path, remote=True)
    result = asyncio.run(
        server.call_tool(
            "starlens_preview", {"id": key, "max_edge": 160, "seconds": 0.1}
        )
    )
    with Image.open(io.BytesIO(base64.b64decode(result[0].data))) as image:
        assert image.size == (160, 120)
    if shutil.which("ffprobe"):
        local = create_server(tmp_path)
        _, shared = asyncio.run(local.call_tool("starlens_share", {"path": str(video)}))
        assert shared["mime_type"] == "video/mp4" and shared["source"] == "agent"


def test_large_remote_share(tmp_path):
    from starlens.mcp_server import create_server

    photo = Image.frombytes("RGB", (1500, 1050), os.urandom(1500 * 1050 * 3))
    buf = io.BytesIO()
    photo.save(buf, format="PNG")
    contents = buf.getvalue()
    assert len(contents) > 4 * 1024 * 1024
    server = create_server(tmp_path, remote=True)
    _, shared = asyncio.run(
        server.call_tool(
            "starlens_share", {"base64_data": base64.b64encode(contents).decode()}
        )
    )
    assert shared["mime_type"] == "image/png" and "path" not in shared
    assert Inbox(tmp_path).get(shared["id"])[1].read_bytes() == contents
