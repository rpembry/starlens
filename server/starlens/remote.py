"""Streamable HTTP MCP behind an independent Cloudflare Access application."""

import argparse
import json
import os
from pathlib import Path

import uvicorn
from fastapi import HTTPException
from mcp.server.transport_security import TransportSecuritySettings
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.datastructures import MutableHeaders
from starlette.responses import PlainTextResponse

from .auth import access_settings, cloudflare
from .mcp_server import create_server


def remote_app(data: Path, config: Path):
    auth = access_settings(config)
    aud = json.loads((config / "setup.json").read_text())["mcp_aud"]
    if aud in {auth["aud"], auth["web_aud"]}:
        raise ValueError("Use separate Access applications for phone, MCP and gallery.")
    verify = cloudflare({"team": auth["team"], "aud": aud})
    server = create_server(data, remote=True)
    server.settings.stateless_http = True
    server.settings.json_response = True
    server.settings.max_request_body_size = 32 * 1024 * 1024
    server.settings.transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[auth["host"]],
        allowed_origins=["https://" + auth["host"]],
    )
    app = server.streamable_http_app()

    async def gate(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        try:
            await run_in_threadpool(verify, Request(scope))
        except HTTPException as exc:
            denied = PlainTextResponse("Access denied", status_code=exc.status_code)
            return await denied(scope, receive, send)

        async def private(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        await app(scope, receive, private)
    return gate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18747)
    args = parser.parse_args()
    os.umask(0o077)
    uvicorn.run(remote_app(args.data, args.config), host="127.0.0.1", port=args.port,
                proxy_headers=False, access_log=False, ws="none")


if __name__ == "__main__":
    main()
