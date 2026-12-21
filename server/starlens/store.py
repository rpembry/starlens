"""A private inbox shared by the receiving process and read-only MCP workers."""

import errno
import fcntl
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import stat
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
PART_SIZE = 8 * 1024 * 1024
EXTENSION = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/avif": "avif",
    "image/heic": "heic",
    "image/heif": "heif",
    "image/gif": "gif",
    "image/bmp": "bmp",
    "image/x-adobe-dng": "dng",
    "image/tiff": "tif",
    "video/mp4": "mp4",
    "video/webm": "webm",
    "video/3gpp": "3gp",
    "video/quicktime": "mov",
    "video/x-matroska": "mkv",
    "video/x-msvideo": "avi",
    "video/mpeg": "mpeg",
    "video/x-m4v": "m4v",
}


class Conflict(Exception):
    """A different upload already owns this ID."""


def return_digest(folder: Path) -> bytes | None:
    """Read a private return binding, never part of item or multipart metadata."""
    try:
        fd = os.open(
            folder / ".return-sha256", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        )
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Conflict
        digest = stream.read(33)
        if len(digest) != 32:
            raise Conflict
        return digest


def check_return(folder: Path, digest: bytes | None):
    existing = return_digest(folder)
    if not secrets.compare_digest(existing or b"", digest or b""):
        raise Conflict


def bind_return(folder: Path, digest: bytes | None):
    """Called only inside a locked, unpublished staging directory."""
    if digest is None:
        check_return(folder, None)
        return
    path = folder / ".return-sha256"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        check_return(folder, digest)
        return
    with os.fdopen(fd, "wb") as stream:
        stream.write(digest)
        stream.flush()
        os.fsync(fd)


def checked_id(value: str) -> str:
    if not ID.fullmatch(value):
        raise ValueError("Expected a lowercase, hyphenated UUIDv4.")
    return value


def timestamp(value: datetime) -> str:
    return (
        value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
    )


def filename(mime: str) -> str:
    # Neither Android's filename nor a user-provided extension becomes a path.
    return "media." + EXTENSION.get(mime, "bin")


@contextmanager
def locked(folder: Path, *, wait=False):
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


class Inbox:
    def __init__(self, data: Path):
        self.root = data.resolve() / "items"

    def prepare(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    @contextmanager
    def staging(self):
        # The directory lock lets concurrent receiver instances distinguish a
        # large transfer in progress from an abandoned upload after a restart.
        folder = self.root / f".upload-{uuid4()}"
        folder.mkdir(mode=0o700)
        with locked(folder):
            try:
                yield folder
            finally:
                if folder.exists():
                    shutil.rmtree(folder)

    def publish(self, folder: Path, item: dict, days: int) -> dict:
        now = datetime.now(UTC)
        item = {
            **item,
            "received_at": timestamp(now),
            "expires_at": timestamp(now + timedelta(days=days)),
        }
        target = self.root / checked_id(item["id"])
        with (folder / "item.json").open("w", encoding="utf-8") as f:
            json.dump(item, f)
            f.flush()
            os.fsync(f.fileno())
        try:
            # Serialize publication with the first chunk reserving its ID.
            # No network transfer or media I/O runs under this root lock.
            pending = self.root / f".parts-{item['id']}"
            with locked(self.root, wait=True):
                if folder != pending and pending.exists() and not target.exists():
                    raise Conflict
                folder.rename(target)
        except OSError as exc:
            if exc.errno not in {errno.ENOTEMPTY, errno.EEXIST}:
                raise
            previous = self._metadata(target)
            check_return(target, return_digest(folder))
            if previous["sha256"] != item["sha256"]:
                raise Conflict
            return previous  # A retry never extends the original expiration.
        return item

    def append_part(
        self,
        chunk: bytes,
        start: int,
        item: dict,
        days: int,
        binding: bytes | None = None,
    ) -> dict | None:
        """Accept only contiguous, aligned parts. A retry can repeat a prior part."""
        item_id = checked_id(item["id"])
        target = self.root / item_id
        folder = self.root / f".parts-{item_id}"
        name = filename(item["mime_type"])

        def verify_completed():
            existing = self._metadata(target)
            check_return(target, binding)
            if any(existing[key] != value for key, value in item.items()):
                raise Conflict
            with (target / name).open("rb") as f:
                f.seek(start)
                if f.read(len(chunk)) != chunk:
                    raise Conflict
            return existing

        with locked(self.root, wait=True):
            completed = target.exists()
            if not completed:
                if start and not folder.exists():
                    raise Conflict
                folder.mkdir(mode=0o700, exist_ok=True)
        if completed:
            return verify_completed()
        try:
            with locked(folder):
                if target.exists():
                    return verify_completed()
                header = folder / "part.json"
                if header.exists():
                    check_return(folder, binding)
                    if json.loads(header.read_text(encoding="utf-8")) != item:
                        raise Conflict
                elif start:
                    raise Conflict
                else:
                    bind_return(folder, binding)
                    temp = folder / "new.json"
                    temp.write_text(json.dumps(item), encoding="utf-8")
                    temp.replace(header)
                media = folder / name
                with media.open("r+b" if media.exists() else "w+b") as f:
                    size = f.seek(0, os.SEEK_END)
                    if start > size:
                        raise Conflict
                    f.seek(start)
                    if size >= start + len(chunk):
                        if f.read(len(chunk)) != chunk:
                            raise Conflict
                    else:
                        # Overwrite any incomplete write left by a process crash.
                        f.write(chunk)
                        f.flush()
                        os.fsync(f.fileno())
                    os.utime(folder)
                    if f.seek(0, os.SEEK_END) < item["bytes"]:
                        return None
                    f.seek(0)
                    item["sha256"] = hashlib.file_digest(f, "sha256").hexdigest()
                return self.publish(folder, item, days)
        except FileNotFoundError:
            if target.exists():
                return verify_completed()
            raise Conflict from None

    @staticmethod
    def _metadata(folder: Path) -> dict:
        meta = folder / "item.json"
        if folder.is_symlink() or meta.is_symlink():
            raise ValueError("Invalid inbox entry.")
        data = json.loads(meta.read_text(encoding="utf-8"))
        if data["id"] != folder.name:
            raise ValueError("Invalid inbox entry.")
        return data

    def get(self, item_id: str) -> tuple[dict, Path]:
        folder = self.root / checked_id(item_id)
        try:
            item = self._metadata(folder)
            media = folder / filename(item["mime_type"])
            if (
                item["expires_at"] > timestamp(datetime.now(UTC))
                and not media.is_symlink()
                and media.is_file()
                and media.stat().st_size == item["bytes"]
            ):
                return item, media
        except (OSError, ValueError, KeyError, TypeError):
            pass
        raise ValueError("Item not found or expired.")

    def active(self, ids: list[str] | None):
        if ids is None:
            if not self.root.exists():
                return
            ids = [p.name for p in self.root.iterdir() if ID.fullmatch(p.name)]
        for item_id in dict.fromkeys(ids):
            checked_id(item_id)
            try:
                yield self.get(item_id)
            except ValueError:
                continue

    def _remove_locked(self, folder: Path):
        trash = self.root / f".expired-{uuid4()}"
        folder.rename(trash)
        shutil.rmtree(trash)

    def delete(self, item_id: str):
        _, path = self.get(item_id)
        with locked(path.parent, wait=True):
            self.get(item_id)  # The item may have expired while waiting.
            self._remove_locked(path.parent)

    def prune(self):
        now = datetime.now(UTC)
        for folder in self.root.iterdir():
            if folder.is_symlink() or not folder.is_dir():
                continue
            try:
                if ID.fullmatch(folder.name):
                    with locked(folder):
                        if self._metadata(folder)["expires_at"] <= timestamp(now):
                            self._remove_locked(folder)
                elif re.fullmatch(
                    rf"\.(upload|expired|parts)-{ID.pattern}", folder.name
                ):
                    # Leave time for another worker to acquire its initial lock.
                    ttl = 86400 if folder.name.startswith(".parts-") else 60
                    with locked(folder):
                        if folder.stat().st_mtime < now.timestamp() - ttl:
                            shutil.rmtree(folder)
            except (FileNotFoundError, BlockingIOError):
                continue
            except (OSError, ValueError, KeyError, TypeError):
                logging.exception("Could not prune an inbox entry")
