"""Loopback intake and optional owner gallery behind a TLS proxy."""

import argparse
import asyncio
import errno
import hashlib
import logging
import os
import re
from contextlib import asynccontextmanager, contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path

import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from starlette.requests import ClientDisconnect

from .auth import access_settings, authorization, web_authorization
from .gallery import SecurityHeaders, gallery_router
from .phone import phone_router, upload_binding
from .store import (
    PART_SIZE,
    Conflict,
    Inbox,
    bind_return,
    checked_id,
    filename,
    timestamp,
)


async def cleanup(inbox: Inbox):
    while True:
        try:
            await asyncio.to_thread(inbox.prune)
        except OSError:
            logging.exception("Could not open inbox for expiry cleanup")
        await asyncio.sleep(60)


def parse_upload(request: Request, item_id: str, multipart=False):
    headers = request.headers
    if "content-length" not in headers:
        raise HTTPException(411, "Content-Length required.")
    mime = headers.get("content-type", "").split(";")[0].strip().lower()
    if not re.fullmatch(r"(?:image|video)/[a-z0-9][a-z0-9.+_-]*", mime):
        raise HTTPException(415, "Expected image or video.")
    try:
        size = total = int(headers["content-length"])
        start = 0
        if multipart:
            match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", headers["content-range"])
            if not match:
                raise ValueError
            start, end, total = map(int, match.groups())
            if (
                start % PART_SIZE != 0
                or end != start + size - 1
                or size != min(PART_SIZE, total - start)
            ):
                raise ValueError
        elif "content-range" in headers:
            raise ValueError
        days = int(headers.get("x-retention-days", "3"))
        if size < 1 or not 1 <= days <= 30:
            raise ValueError
        captured = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(
            milliseconds=int(headers["x-captured-at"])
        )
        item = {
            "id": checked_id(item_id),
            "source": "phone",
            "batch": checked_id(headers["x-batch"]),
            "captured_at": timestamp(captured),
            "mime_type": mime,
            "kind": mime.split("/")[0],
            "bytes": total,
        }
    except (KeyError, ValueError, OverflowError):
        raise HTTPException(400, "Invalid media ID or upload headers.") from None
    return item, days, start, size


@contextmanager
def upload_errors():
    try:
        yield
    except Conflict:
        raise HTTPException(409, "Upload conflict.") from None
    except ClientDisconnect:
        raise HTTPException(400, "Interrupted upload.") from None
    except BlockingIOError:
        raise HTTPException(503, "Part is being processed.") from None
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            raise HTTPException(507, "Inbox storage full.") from None
        raise


def create_app(data: Path, config: Path) -> FastAPI:
    inbox = Inbox(data)
    inbox.prepare()

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(cleanup(inbox))
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(
        lifespan=lifespan,
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        redirect_slashes=False,
    )

    app.add_middleware(SecurityHeaders)
    upload_api = APIRouter(prefix="/v1", dependencies=[Depends(authorization(config))])

    @upload_api.get("/check")
    async def check():
        return {"ok": True}

    @upload_api.put("/parts/{item_id}")
    async def append(item_id: str, request: Request):
        item, days, start, size = parse_upload(request, item_id, multipart=True)
        binding = upload_binding(request)
        with upload_errors():
            chunk = await request.body()
            if len(chunk) != size:
                raise HTTPException(400, "Incorrect Content-Length.")
            receipt = await asyncio.to_thread(
                inbox.append_part, chunk, start, item, days, binding
            )
        if receipt is None:
            return {"id": item_id, "received": start + size}
        return {key: receipt[key] for key in ("id", "bytes", "sha256", "expires_at")}

    @upload_api.put("/media/{item_id}")
    async def upload(item_id: str, request: Request):
        item, days, _, _ = parse_upload(request, item_id)
        binding = upload_binding(request)
        with upload_errors():
            with inbox.staging() as folder:
                await asyncio.to_thread(bind_return, folder, binding)
                digest = hashlib.sha256()
                count = 0
                with (folder / filename(item["mime_type"])).open("xb") as f:
                    async for chunk in request.stream():
                        count += len(chunk)
                        if count > item["bytes"]:
                            raise HTTPException(400, "Incorrect Content-Length.")
                        digest.update(chunk)
                        await asyncio.to_thread(f.write, chunk)
                    if count != item["bytes"]:
                        raise HTTPException(400, "Incomplete upload.")
                    f.flush()
                    await asyncio.to_thread(os.fsync, f.fileno())
                item["sha256"] = digest.hexdigest()
                receipt = await asyncio.to_thread(inbox.publish, folder, item, days)
        return {key: receipt[key] for key in ("id", "bytes", "sha256", "expires_at")}

    upload_api.include_router(phone_router(inbox))
    app.include_router(upload_api)
    settings = access_settings(config)
    if settings and all(settings.get(k) for k in ("web_aud", "email", "host")):
        app.include_router(
            gallery_router(inbox, "https://" + settings["host"]),
            dependencies=[Depends(web_authorization(config))],
        )
    if (config / "setup.json").exists():
        from .setup_site import mount_setup

        mount_setup(app, config)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1", choices=("127.0.0.1", "::1"))
    parser.add_argument("--port", type=int, default=18746)
    args = parser.parse_args()
    os.umask(0o077)
    uvicorn.run(
        create_app(args.data, args.config),
        host=args.host,
        port=args.port,
        access_log=False,
        proxy_headers=False,
        ws="none",
    )


if __name__ == "__main__":
    main()
