"""Owner-only browser routes, separate from upload and MCP access."""

from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from starlette.datastructures import MutableHeaders

from .previews import preview
from .store import Inbox, timestamp

WEB = Path(__file__).parent / "web"
INLINE = {
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/avif",
    "image/bmp",
    "video/mp4",
    "video/webm",
    "video/quicktime",
    "video/3gpp",
}


class SecurityHeaders:
    """Apply to streamed responses, byte ranges, static files and errors too."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def secure(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Cross-Origin-Resource-Policy"] = "same-origin"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Content-Security-Policy"] = (
                    "default-src 'self'; script-src 'self'; style-src 'self'; "
                    "img-src 'self' data: blob:; media-src 'self' blob:; "
                    "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
                    "form-action 'self'"
                )
            await send(message)

        await self.app(scope, receive, secure)


def gallery_router(inbox: Inbox, origin: str) -> APIRouter:
    router = APIRouter()

    @router.get("/")
    def home():
        return FileResponse(WEB / "index.html", media_type="text/html")

    @router.get("/app.css")
    def css():
        return FileResponse(WEB / "app.css", media_type="text/css")

    @router.get("/app.js")
    def script():
        return FileResponse(WEB / "app.js", media_type="text/javascript")

    @router.get("/gallery")
    def gallery():
        checked_at = timestamp(datetime.now(UTC))
        items = [item for item, _ in inbox.active(None)]
        items.sort(key=lambda item: (item["received_at"], item["id"]), reverse=True)
        return {"items": items, "count": len(items), "checked_at": checked_at}

    def lookup(item_id: str):
        try:
            return inbox.get(item_id)
        except ValueError:
            raise HTTPException(404, "Item not found or expired.") from None

    @router.get("/gallery/{item_id}/preview")
    def thumbnail(item_id: str, max_edge: int = Query(640, ge=1, le=4096)):
        item, path = lookup(item_id)
        try:
            data = preview(item, path, max_edge)
        except ValueError:
            raise HTTPException(415, "Preview unavailable.") from None
        return Response(content=data, media_type="image/jpeg")

    @router.get("/gallery/{item_id}/file")
    def original(item_id: str):
        item, path = lookup(item_id)
        mime = item["mime_type"]
        inline = mime in INLINE
        return FileResponse(
            path,
            media_type=mime if inline else "application/octet-stream",
            filename=f"starlens-{item_id}{path.suffix}",
            content_disposition_type="inline" if inline else "attachment",
        )

    @router.delete("/gallery/{item_id}", status_code=204)
    def delete(item_id: str, request: Request):
        if request.headers.getlist("origin") != [origin] or request.headers.getlist(
            "x-starlens-action"
        ) != ["delete"]:
            raise HTTPException(403, "Use the gallery to delete this item.")
        try:
            inbox.delete(item_id)
        except (FileNotFoundError, ValueError):
            raise HTTPException(404, "Item not found or expired.") from None
        return Response(status_code=204)

    return router
