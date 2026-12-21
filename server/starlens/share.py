"""Copy agent-provided media into the same expiring inbox as phone uploads."""

import base64
import hashlib
import io
import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from PIL import Image, UnidentifiedImageError

from .phone import can_reply
from .previews import PHOTO_FORMATS, preview
from .store import Inbox, checked_id, filename, locked, timestamp


def video_type(path: Path) -> str:
    with path.open("rb") as video:
        probe = subprocess.run(
            [
                "ffprobe",
                "-loglevel",
                "error",
                "-protocol_whitelist",
                "fd",
                "-i",
                "fd:",
                "-select_streams",
                "V:0",
                "-show_entries",
                "format=format_name:stream=codec_name,width,height:format_tags=major_brand",
                "-of",
                "json",
            ],
            stdin=video,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=True,
        )
    details = json.loads(probe.stdout)
    if not details.get("streams"):
        raise ValueError
    stream = details["streams"][0]
    if not stream.get("width") or not stream.get("height"):
        raise ValueError
    container = details["format"]
    formats = container["format_name"].split(",")
    if "mp4" in formats:
        brand = container.get("tags", {}).get("major_brand", "")
        if brand.startswith("qt"):
            return "video/quicktime"
        if brand.startswith("3gp"):
            return "video/3gpp"
        return "video/mp4"
    if "webm" in formats:
        if stream.get("codec_name") in {"vp8", "vp9", "av1"}:
            return "video/webm"
        return "video/x-matroska"
    if "avi" in formats:
        return "video/x-msvideo"
    if "mpeg" in formats:
        return "video/mpeg"
    raise ValueError


def media_type(path: Path, *, image_only=False) -> str:
    try:
        try:
            with Image.open(path, formats=PHOTO_FORMATS) as image:
                mime = image.get_format_mimetype()
                image.verify()
                return mime
        except UnidentifiedImageError:
            if image_only:
                raise
            return video_type(path)
    except (
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        subprocess.SubprocessError,
    ):
        if image_only:
            raise ValueError("A phone reply requires a supported image.") from None
        raise ValueError(
            "Expected a supported photo or video. Videos require ffprobe."
        ) from None


def _recipient(inbox: Inbox, item_id: str) -> dict:
    item, path = inbox.get(item_id)
    if item["source"] != "phone" or not can_reply(path):
        raise ValueError("Choose a live phone item with can_reply=true.")
    return item


def share(
    inbox: Inbox,
    path: str | None,
    base64_data: str | None,
    retention_days: int,
    batch: str | None,
    reply_to: str | None = None,
) -> str:
    if (path is None) == (base64_data is None):
        raise ValueError("Supply exactly one local path or plain base64_data.")
    batch = checked_id(batch) if batch is not None else str(uuid4())
    if reply_to is not None:
        parent = _recipient(inbox, reply_to)
    if path is not None:
        source = Path(path)
        if not source.is_absolute() or not source.is_file():
            raise ValueError("Expected an absolute path to a regular file.")
    inbox.prepare()
    with inbox.staging() as folder:
        staged = folder / "incoming"
        digest = hashlib.sha256()
        if path is None:
            data = io.BytesIO(base64.b64decode(base64_data, validate=True))
        else:
            data = source.open("rb")
        with data, staged.open("xb") as out:
            while chunk := data.read(1024 * 1024):
                digest.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        mime = media_type(staged, image_only=reply_to is not None)
        item = {
            "id": str(uuid4()),
            "source": "agent",
            "batch": batch,
            "captured_at": timestamp(datetime.now(UTC)),
            "mime_type": mime,
            "kind": mime.split("/")[0],
            "bytes": staged.stat().st_size,
            "sha256": digest.hexdigest(),
        }
        media = staged.rename(folder / filename(mime))
        if reply_to is None:
            return inbox.publish(folder, item, retention_days)["id"]

        # Header verification alone can miss truncated files. Require the same
        # decoding and conversion the phone will use before publishing a reply.
        preview(item, media, 1280)
        with locked(inbox.root / reply_to, wait=True):
            # A long copy may outlast deletion and a new upload under the same ID.
            if _recipient(inbox, reply_to)["received_at"] != parent["received_at"]:
                raise ValueError("The original phone item has changed.")
            item["reply_to"] = reply_to
            item["reply_to_received_at"] = parent["received_at"]
            return inbox.publish(folder, item, retention_days)["id"]
