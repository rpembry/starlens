"""Optional, administrator-configured printer camera. No command comes from MCP."""

import asyncio
import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from mcp.server.fastmcp import FastMCP, Image
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

from .previews import photo
from .share import media_type
from .store import Inbox, timestamp


def unavailable(reason: str) -> CallToolResult:
    return CallToolResult(
        isError=True,
        content=[
            TextContent(
                type="text",
                text=f"{reason} Ask the user to take a photo with Starlens on their phone.",
            )
        ],
    )


def capture(inbox: Inbox, remote: bool, seconds: int) -> CallToolResult:
    config = Path.home() / ".config" / "starlens" / "printer.json"
    try:
        settings = json.loads(config.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return unavailable("Printer camera not configured.")
    if not isinstance(settings, dict):
        return unavailable("Invalid printer camera configuration.")
    if remote and settings.get("remote") is not True:
        return unavailable("Printer camera not configured for remote access.")
    command = settings.get("command")
    if not (
        isinstance(command, list)
        and command
        and all(isinstance(arg, str) for arg in command)
        and Path(command[0]).is_absolute()
    ):
        return unavailable("Invalid printer camera command.")

    inbox.prepare()
    with inbox.staging() as folder:
        path = folder / ("media.mp4" if seconds else "media.jpg")
        subprocess.run(
            [*command, str(path), str(seconds)],
            check=True,
            timeout=seconds + 30,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if path.is_symlink() or not path.is_file():
            return unavailable("No printer camera media received.")
        mime = media_type(path)
        if not seconds and mime == "image/jpeg":
            still = Image(data=photo(path, 1600), format="jpeg")
            return CallToolResult(content=[still.to_image_content()])
        if not seconds or mime != "video/mp4":
            return unavailable("Unexpected printer camera format.")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        item = inbox.publish(
            folder,
            {
                "id": str(uuid4()),
                "source": "printer",
                "batch": str(uuid4()),
                "captured_at": timestamp(datetime.now(UTC)),
                "mime_type": mime,
                "kind": "video",
                "bytes": path.stat().st_size,
                "sha256": digest,
            },
            days=3,
        )
        if not remote:
            item["path"] = str(inbox.get(item["id"])[1])
        return CallToolResult(
            structuredContent=item,
            content=[TextContent(type="text", text=json.dumps(item))],
        )


def register_printer(server: FastMCP, inbox: Inbox, remote: bool):
    @server.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=True,
        )
    )
    async def starlens_printer_peek(
        seconds: Annotated[int, Field(ge=0, le=30, strict=True)] = 0,
    ) -> CallToolResult:
        """On user request, view the configured printer camera.

        Zero returns a JPEG still without saving it. Use 1–30 seconds to
        add a three-day MP4 clip to the inbox and return its media ID.
        """
        try:
            return await asyncio.to_thread(capture, inbox, remote, seconds)
        except (OSError, ValueError, subprocess.SubprocessError):
            # A command failure or a config error could contain private arguments.
            return unavailable("Printer camera capture unavailable.")
