"""Owner-only installation and credential handoff. Never embed credentials in HTML."""

import json
import os
from pathlib import Path
from urllib.request import Request as URLRequest, build_opener

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from .auth import access_settings, web_authorization
from .gallery import WEB
from .install import NoRedirect, check
from .pair import pairing_svg


def mount_setup(app, config: Path):
    origin = "https://" + access_settings(config)["host"]
    api = APIRouter(dependencies=[Depends(web_authorization(config))])

    def post(request: Request):
        if request.headers.get("origin") != origin or request.headers.get("x-starlens-action") != "setup":
            raise HTTPException(403, "Use the owner setup page.")

    def credential(name):
        try:
            values = json.loads((config / name).read_text())
            return {key: values[key] for key in ("client_id", "client_secret", "expires_at")}
        except (OSError, ValueError, KeyError):
            raise HTTPException(503, "Credential unavailable.") from None

    def remote():
        return dict(credential("mcp.json"), url=origin + "/mcp")

    @api.get("/setup")
    def index():
        return FileResponse(WEB / "setup.html", media_type="text/html")

    @api.get("/setup.js")
    def js():
        return FileResponse(WEB / "setup.js", media_type="text/javascript")

    @api.get("/setup.css")
    def css():
        return FileResponse(WEB / "setup.css", media_type="text/css")

    @api.get("/setup/install.py")
    def installer():
        return FileResponse(Path(__file__).with_name("install.py"), media_type="application/octet-stream",
                            filename="starlens-install.py")

    @api.post("/setup/qr", dependencies=[Depends(post)])
    def qr():
        credential("access.json")
        return Response(pairing_svg(config, origin), media_type="image/svg+xml")

    @api.post("/setup/phone", dependencies=[Depends(post)])
    def phone_file():
        phone = credential("access.json")
        return JSONResponse(
            {"starlens": 1, "url": origin, "client_id": phone["client_id"],
             "client_secret": phone["client_secret"]},
            headers={"Content-Disposition": 'attachment; filename="starlens-phone.json"'},
        )

    @api.post("/setup/credentials", dependencies=[Depends(post)])
    def credentials():
        return remote()

    @api.post("/setup/remote", dependencies=[Depends(post)])
    def download():
        return JSONResponse(remote(), headers={
            "Content-Disposition": 'attachment; filename="starlens-remote.json"'})

    @api.post("/setup/check", dependencies=[Depends(post)])
    def status():
        local = Path.home() / ".local" / "bin" / "starlens-mcp"
        answer = dict(phone=False, remote=False, local=os.access(local, os.X_OK),
                      phone_expires=None, remote_expires=None)
        try:
            phone = credential("access.json")
            answer["phone_expires"] = phone["expires_at"]
            req = URLRequest(origin + "/v1/check", headers={
                "User-Agent": "Starlens-Android/1.0",
                "CF-Access-Client-Id": phone["client_id"],
                "CF-Access-Client-Secret": phone["client_secret"]})
            with build_opener(NoRedirect).open(req, timeout=10) as resp:
                answer["phone"] = resp.status == 200 and resp.headers.get("X-Starlens") == "1"
        except (OSError, ValueError, HTTPException):
            pass
        try:
            cfg = remote()
            answer["remote_expires"] = cfg["expires_at"]
            answer["remote"] = check(cfg, timeout=10)
        except (OSError, ValueError, KeyError, TypeError, HTTPException):
            pass
        return answer

    app.include_router(api)
