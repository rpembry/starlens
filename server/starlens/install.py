#!/usr/bin/env python3
"""Register a local Starlens inbox or its authenticated remote endpoint in Codex.

The remote adapter translates stdio to Starlens' stateless JSON HTTP transport.
Cloudflare secrets stay in a private file. They never go in arguments or TOML.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, build_opener, HTTPRedirectHandler

ROOT = Path.home() / ".config" / "starlens-client"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def rpc(credential, message, timeout=90):
    parsed = urlparse(credential["url"])
    if parsed.scheme != "https" or not parsed.hostname or parsed.path != "/mcp" or parsed.username:
        raise ValueError("Expected an HTTPS MCP endpoint.")
    request = Request(credential["url"], data=json.dumps(message).encode(), headers={
        "User-Agent": "Starlens-MCP/1.0",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "CF-Access-Client-Id": credential["client_id"],
        "CF-Access-Client-Secret": credential["client_secret"],
    })
    with build_opener(NoRedirect).open(request, timeout=timeout) as reply:
        if reply.status == 202:
            return None
        return json.load(reply)


def check(credential, timeout=15):
    reply = rpc(credential, {"jsonrpc": "2.0", "method": "tools/list", "id": 1}, timeout)
    return "starlens_list" in {t["name"] for t in reply["result"]["tools"]}


def bridge():
    cfg = json.loads((ROOT / "remote.json").read_text())
    for line in sys.stdin:
        message = json.loads(line)
        try:
            reply = rpc(cfg, message)
        except Exception:
            reply = {"jsonrpc": "2.0", "id": message.get("id"), "error": {
                "code": -32000, "message": "Starlens unavailable. Run the site connection check."}}
        if reply and "id" in message:
            print(json.dumps(reply, separators=(",", ":")), flush=True)


def private_copy(source, dest):
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        f.write(source.read_bytes())
    os.replace(f.name, dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remote", type=Path, help="Use the credentials downloaded from Set up.")
    parser.add_argument("--bridge", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.bridge:
        return bridge()
    if not shutil.which("codex"):
        sys.exit("Install the Codex CLI first, or use the site's manual configuration.")
    if args.remote:
        try:
            if not check(json.loads(args.remote.read_text())):
                sys.exit("Missing Starlens tools. Check the remote credentials.")
        except Exception:
            sys.exit("Cannot verify Starlens. Check the connection and credential file.")
        ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
        ROOT.chmod(0o700)
        private_copy(args.remote, ROOT / "remote.json")
        private_copy(Path(__file__), ROOT / "adapter.py")
        command = [sys.executable, str(ROOT / "adapter.py"), "--bridge"]
    else:
        local = Path.home() / ".local" / "bin" / "starlens-mcp"
        if not local.is_file() or not os.access(local, os.X_OK):
            sys.exit("No local receiver found. Install the server or choose Remote agent on the site.")
        command = [str(local)]
    current = subprocess.run(["codex", "mcp", "get", "starlens", "--json"], capture_output=True)
    if current.returncode == 0:
        transport = json.loads(current.stdout)["transport"]
        if [transport.get("command"), *transport.get("args", [])] != command:
            sys.exit("Starlens already uses a different connection. Review it before switching.")
        print("Starlens is already registered.")
    else:
        subprocess.run(["codex", "mcp", "add", "starlens", "--", *command], check=True)
    if args.remote:
        print("Credentials saved privately. Remove your downloaded JSON copy.")
    print("Open a new Codex thread and ask it to list Starlens tools.")


if __name__ == "__main__":
    main()
