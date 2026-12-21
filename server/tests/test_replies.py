"""Agent replies to disposable phone uploads with local and remote MCP permissions."""

import asyncio
import base64
import hashlib
import io
import json
import secrets
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

from starlens import share
from starlens.receive import create_app
from starlens.store import Inbox, bind_return, filename, timestamp


@pytest.fixture
def inbox(tmp_path):
    box = Inbox(tmp_path)
    box.prepare()
    return box


def image(fmt="JPEG"):
    data = io.BytesIO()
    Image.new("RGB", (80, 50), "navy").save(data, fmt)
    return data.getvalue()


def upload(inbox, *, key=None, token=None, source="phone", days=3):
    jpeg = image()
    parent = {
        "id": key or str(uuid4()),
        "source": source,
        "batch": str(uuid4()),
        "captured_at": timestamp(datetime.now(UTC)),
        "kind": "image",
        "mime_type": "image/jpeg",
        "bytes": len(jpeg),
        "sha256": hashlib.sha256(jpeg).hexdigest(),
    }
    with inbox.staging() as folder:
        if token:
            bind_return(folder, hashlib.sha256(token.encode("ascii")).digest())
        (folder / filename(parent["mime_type"])).write_bytes(jpeg)
        return inbox.publish(folder, parent, days)


@pytest.mark.parametrize("remote", [False, True])
def test_mcp_image_replies(inbox, tmp_path, remote):
    token = secrets.token_hex(32)
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    parent = upload(inbox, token=token)
    legacy = upload(inbox)
    local = tmp_path / "reply.png"
    local.write_bytes(image("PNG"))
    args = ["-m", "starlens.mcp_server", "--data", str(tmp_path)]
    if remote:
        args.append("--remote")
    params = StdioServerParameters(
        command=sys.executable, args=args, cwd=Path(__file__).resolve().parents[1]
    )

    async def exercise():
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            meta = {"threadId": str(uuid4())}

            async def call(tool, **args):
                result = await session.call_tool("starlens_" + tool, args, meta=meta)
                assert not result.isError
                serialized = result.model_dump_json()
                assert token not in serialized and digest not in serialized
                if remote:
                    assert str(tmp_path) not in serialized
                return result.structuredContent

            listed = (await call("list"))["items"]
            assert {x["id"]: x["can_reply"] for x in listed} == {
                parent["id"]: True,
                legacy["id"]: False,
            }
            assert (await call("get", id=parent["id"]))["can_reply"] is True
            payload = {"base64_data": base64.b64encode(local.read_bytes()).decode()}
            if remote:
                denied = await session.call_tool(
                    "starlens_share", {"reply_to": parent["id"], "path": str(local)}
                )
                assert denied.isError
            else:
                payload = {"path": str(local)}
            sent = []
            for _ in range(2):
                reply = await call("share", reply_to=parent["id"], **payload)
                assert reply["reply_to"] == parent["id"]
                assert reply["reply_to_received_at"] == parent["received_at"]
                assert reply["source"] == "agent" and reply["mime_type"] == "image/png"
                assert not reply["unread"] and ("path" in reply) is not remote
                item, path = inbox.get(reply["id"])
                assert path.read_bytes() == local.read_bytes()
                assert token not in json.dumps(item) and digest not in json.dumps(item)
                sent.append(reply["id"])
            assert len(set(sent)) == 2
            assert (await call("get", id=parent["id"]))["unread"] is True
            assert (await call("list", unread_only=True))["total"] == 2
            assert {
                x["id"]
                for x in (await call("list"))["items"]
                if x.get("reply_to") == parent["id"]
            } == set(sent)
            for invalid in (legacy["id"], sent[0], str(uuid4()), "../private"):
                rejected = await session.call_tool(
                    "starlens_share", {"reply_to": invalid, **payload}, meta=meta
                )
                assert rejected.isError
            assert (await call("list"))["total"] == 4
            return sent

    sent = asyncio.run(exercise())
    auth = secrets.token_hex(32)
    (tmp_path / "token").write_text(auth)
    with TestClient(
        create_app(tmp_path, tmp_path), headers={"Authorization": "Bearer " + auth}
    ) as client:
        receipt = client.post(
            "/v1/receipts", json={"items": [{"id": parent["id"], "token": token}]}
        )
        (status,) = receipt.json()["items"]
        assert status["seen_at"] is None
        assert [reply["id"] for reply in status["replies"]] == sent
        for key in sent:
            response = client.get(
                f"/v1/replies/{parent['id']}/{key}", headers={"X-Starlens-Return": token}
            )
            assert response.status_code == 200
            with Image.open(io.BytesIO(response.content)) as jpeg:
                assert jpeg.format == "JPEG" and jpeg.size == (80, 50)


def test_requires_live_phone_and_previewable_reply(inbox):
    token = secrets.token_hex(32)
    parent = upload(inbox, token=token)
    expired = upload(inbox, token=token, days=0)
    for source in ("agent", "printer"):
        other = upload(inbox, token=token, source=source)
        with pytest.raises(ValueError, match="live phone"):
            share.share(inbox, None, base64.b64encode(image()), 3, None, other["id"])
    with pytest.raises(ValueError, match="expired"):
        share.share(inbox, None, base64.b64encode(image()), 3, None, expired["id"])
    previous = set(inbox.root.iterdir())
    for data in (b"not an image", image()[:-15]):
        with pytest.raises(ValueError):
            share.share(inbox, None, base64.b64encode(data), 3, None, parent["id"])
    assert set(inbox.root.iterdir()) == previous


def test_parent_replaced_during_copy(inbox, monkeypatch):
    parent = upload(inbox, token=secrets.token_hex(32))

    def replace(*args):
        inbox.delete(parent["id"])
        upload(inbox, key=parent["id"], token=secrets.token_hex(32))

    monkeypatch.setattr(share, "preview", replace)
    with pytest.raises(ValueError, match="changed"):
        share.share(inbox, None, base64.b64encode(image()), 3, None, parent["id"])
    assert list(inbox.root.iterdir()) == [inbox.root / parent["id"]]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="video fixture needs ffmpeg")
def test_no_video_replies(inbox, tmp_path):
    parent = upload(inbox, token=secrets.token_hex(32))
    clip = tmp_path / "example.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=s=32x32:d=0.1",
            "-vcodec",
            "mpeg4",
            str(clip),
        ],
        check=True,
    )
    with pytest.raises(ValueError, match="supported image"):
        share.share(inbox, str(clip), None, 3, None, parent["id"])
    assert list(inbox.root.iterdir()) == [inbox.root / parent["id"]]
