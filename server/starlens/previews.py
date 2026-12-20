"""Generate metadata-free JPEG previews without modifying or copying originals."""

import io
import subprocess
from pathlib import Path

from PIL import Image as Pillow
from PIL import ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()
PHOTO_FORMATS = ["JPEG", "PNG", "WEBP", "HEIF", "AVIF", "GIF", "BMP", "TIFF"]


def photo(path: Path, edge: int) -> bytes:
    with Pillow.open(path, formats=PHOTO_FORMATS) as image:
        image.thumbnail((edge, edge), Pillow.Resampling.LANCZOS)
        normalized = ImageOps.exif_transpose(image).convert("RGB")
        normalized.info.clear()
        output = io.BytesIO()
        normalized.save(output, format="JPEG", quality=88)
        return output.getvalue()


def frame(path: Path, edge: int, seconds: float) -> bytes:
    # A seekable descriptor lets FFmpeg read MP4 indexes without allowing
    # playlists or external references to open arbitrary files or URLs.
    scale = (
        f"scale='min(iw,{edge})':'min(ih,{edge})':force_original_aspect_ratio=decrease"
    )
    with path.open("rb") as video:
        result = subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-nostdin",
                "-ss",
                str(seconds),
                "-protocol_whitelist",
                "fd",
                "-i",
                "fd:",
                "-an",
                "-frames:v",
                "1",
                "-vf",
                scale,
                "-q:v",
                "3",
                "-f",
                "mjpeg",
                "pipe:1",
            ],
            stdin=video,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=True,
        )
    if not result.stdout:
        raise ValueError("No frame at that time. Try an earlier offset.")
    return result.stdout


def preview(item: dict, path: Path, edge: int, seconds: float = 0) -> bytes:
    try:
        if item["kind"] == "video":
            return frame(path, edge, seconds)
        return photo(path, edge)
    except (OSError, subprocess.SubprocessError, Pillow.DecompressionBombError):
        raise ValueError(
            "Preview unavailable. Check codec support or read the original."
        ) from None
