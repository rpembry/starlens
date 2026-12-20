"""Exercise the camera adapter using only a disposable synthetic source."""

import asyncio
import base64
import io
import json
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from PIL import Image

from starlens.mcp_server import create_server
from starlens.store import Inbox


@pytest.fixture
def camera(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / ".config" / "starlens" / "printer.json"
    config.parent.mkdir(parents=True)
    adapter = tmp_path / "fixture.py"
    adapter.write_text(
        "import sys, shutil\n"
        "from pathlib import Path\n"
        "out, seconds = sys.argv[1:]\n"
        "assert Path(out).is_absolute()\n"
        "assert Path(out).suffix == ('.jpg' if seconds == '0' else '.mp4')\n"
        "shutil.copyfile(Path(__file__).with_suffix(Path(out).suffix), out)\n"
    )
    Image.new("RGB", (72, 36), "blue").save(tmp_path / "fixture.jpg")
    return config, {"command": [sys.executable, str(adapter)], "name": "Test fixture"}


def peek(tmp_path, remote=False, **params):
    server = create_server(tmp_path, remote=remote)
    return asyncio.run(server.call_tool("starlens_printer_peek", params))


def test_camera_still_and_remote_opt_in(tmp_path, camera):
    config, settings = camera
    result = peek(tmp_path)
    assert result.isError and "not configured" in result.content[0].text
    assert "phone" in result.content[0].text
    config.write_text(json.dumps(settings))
    assert peek(tmp_path, remote=True).isError
    still = peek(tmp_path)
    assert not still.isError and still.content[0].mimeType == "image/jpeg"
    with Image.open(io.BytesIO(base64.b64decode(still.content[0].data))) as image:
        assert image.size == (72, 36)
    assert list(Inbox(tmp_path).root.iterdir()) == []
    config.write_text(json.dumps(settings | {"remote": "true"}))
    assert peek(tmp_path, remote=True).isError
    config.write_text(json.dumps(settings | {"remote": True}))
    assert not peek(tmp_path, remote=True).isError


@pytest.mark.parametrize("seconds", [-1, 31, 1.5, "1;bad"])
def test_duration_is_bounded(tmp_path, camera, seconds):
    config, settings = camera
    config.write_text(json.dumps(settings))
    with pytest.raises(ToolError):
        peek(tmp_path, seconds=seconds)


def test_bad_command_is_private(tmp_path, camera):
    config, _ = camera
    for command in [["relative-command"], [str(tmp_path / "nonexistent")]]:
        config.write_text(json.dumps({"command": command}))
        result = peek(tmp_path)
        assert result.isError and command[0] not in result.content[0].text
    assert not list(Inbox(tmp_path).active(None))


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
    reason="fixture video requires FFmpeg",
)
def test_clip_is_published_locally_and_hides_remote_path(tmp_path, camera):
    config, settings = camera
    config.write_text(json.dumps(settings | {"remote": True}))
    video = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x120:d=1",
            "-vcodec",
            "mpeg4",
            "-an",
            str(video),
        ],
        check=True,
    )
    for remote in (True, False):
        result = peek(tmp_path, remote=remote, seconds=1)
        assert not result.isError
        item = result.structuredContent
        assert item["source"] == "printer" and item["mime_type"] == "video/mp4"
        assert ("path" in item) is not remote
        assert json.loads(result.content[0].text) == item
        assert datetime.fromisoformat(item["expires_at"]) - datetime.fromisoformat(
            item["received_at"]
        ) == timedelta(days=3)
        assert Inbox(tmp_path).get(item["id"])[1].read_bytes() == video.read_bytes()
