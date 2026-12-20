"""Make a private, offline Android setup page for this Starlens inbox."""

import argparse
import html
import json
import os
import re
import secrets
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import qrcode
from qrcode.exceptions import DataOverflowError
from qrcode.image.svg import SvgPathFillImage

APK = "https://github.com/rpembry/starlens/releases/latest/download/Starlens.apk"


def origin(url: str) -> str:
    """Accept an HTTPS origin, allowing a single trailing slash."""
    if any(c.isspace() or c in "?#\\" for c in url):
        raise ValueError
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.path not in ("", "/")
        or parsed.netloc.endswith(":")
        or parsed.port == 0
    ):
        raise ValueError
    host = parsed.hostname.encode("idna").decode("ascii")
    if ":" in host:
        host = f"[{host}]"
    elif not re.fullmatch(r"[a-zA-Z0-9.-]+", host):
        raise ValueError
    return "https://" + host + (f":{parsed.port}" if parsed.port else "")


def publish(path: Path, content: str, *, replace: bool) -> None:
    """Publish a complete, owner-only file. A concurrent setup keeps the first token."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(content.encode("utf-8"))
            tmp.flush()
            os.fsync(tmp.fileno())
            if replace:
                os.replace(tmp.name, path)
            else:
                try:
                    os.link(tmp.name, path)
                except FileExistsError:
                    pass
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def credentials(config: Path) -> dict[str, str]:
    access = config / "access.json"
    if access.exists() or access.is_symlink():
        values = json.loads(access.read_text(encoding="utf-8"))
        keys = ("client_id", "client_secret")
        if not isinstance(values, dict) or not all(
            isinstance(values.get(k), str) and values[k].strip() for k in keys
        ):
            raise ValueError
        return {k: values[k] for k in keys}

    token = config / "token"
    if not token.exists():
        publish(token, secrets.token_urlsafe(32) + "\n", replace=False)
    value = token.read_text(encoding="utf-8").strip()
    if not value:
        raise ValueError
    return {"token": value}


def svg(payload: str) -> str:
    qr = qrcode.QRCode(image_factory=SvgPathFillImage)
    qr.add_data(payload)
    return qr.make_image().to_string(encoding="unicode")


def pairing_svg(config: Path, url: str) -> str:
    payload = {"starlens": 1, "url": origin(url), **credentials(config)}
    return svg(json.dumps(payload, separators=(",", ":")))


PAGE = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Starlens · Pair your phone</title>
<style>
* {box-sizing:border-box}
body {margin:0; color:#f6faff; background:#080f18; font:16px/1.45 system-ui,sans-serif}
main {width:min(92%,880px); margin:clamp(22px,5vh,60px) auto}
header,footer,h2 {display:flex; align-items:center; gap:12px}
header {color:#a7dcff; font-size:20px; font-weight:650; letter-spacing:-.04em}
h1 {font-size:clamp(30px,4vw,44px); margin:14px 0 24px; line-height:1.12; letter-spacing:-.045em}
.steps {display:grid; grid-template-columns:1fr 1fr; gap:20px}
article {background:#101c2a; border:1px solid #293a4d; border-radius:22px;
         padding:clamp(18px,3vw,30px); min-width:0}
h2 {font-size:21px; margin:0; letter-spacing:-.025em}
h2 span {display:grid; place-items:center; border-radius:50%; width:32px; height:32px;
         color:#0a1824; background:#a7dcff; font-size:17px}
.qr {margin:24px auto; background:white; width:min(100%,284px); padding:8px; border-radius:14px}
.qr svg {display:block; width:100%; height:auto; shape-rendering:crispEdges}
p {margin:0; color:#bed0df; overflow-wrap:anywhere}
strong {color:#f4f8fb; font-weight:600}
.server {display:block; color:#a7dcff; margin:6px 0}
footer {margin:20px 2px; font-size:14px}
footer svg {flex:none; color:#a7dcff}
@media (max-width:680px) {.steps {grid-template-columns:1fr}}
</style>
<main>
  <header>
    <svg width="36" height="36" viewBox="0 0 32 32" aria-hidden="true">
      <path fill="currentColor" d="M15 6Q16.5 14.5 25 16Q16.5 17.5 15 26Q13.5 17.5 5 16Q13.5 14.5 15 6"/>
      <path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"
            d="M18 3.4A13 13 0 1 0 27.7 13M25 3V9M22 6H28"/>
    </svg>Starlens
  </header>
  <h1>Pair your Android phone</h1>
  <div class="steps">
    <article>
      <h2><span>1</span>Install Starlens</h2>
      <div class="qr" role="img" aria-label="Download Starlens for Android">{install}</div>
      <p>Scan with your phone’s <strong>Camera</strong>. Download <strong>Starlens.apk</strong>
      from GitHub and open the file to install it. Already installed? Skip to step 2.</p>
    </article>
    <article>
      <h2><span>2</span>Connect your inbox</h2>
      <div class="qr" role="img" aria-label="Private pairing code">{pair}</div>
      <p>In <strong>Starlens</strong>, tap <strong>Pair device</strong> → <strong>Scan code</strong>.
      Scan above and check the server name <strong class="server">{server}</strong>
      before confirming automatic uploads.</p>
    </article>
  </div>
  <footer>
    <svg width="20" height="22" viewBox="0 0 20 22" fill="none" stroke="currentColor" stroke-width="1.8"
         aria-hidden="true"><rect x="2" y="9" width="16" height="11" rx="3"/><path d="M5 9V6a5 5 0 0 1 10 0v3M10 13v3"/></svg>
    <p><strong>Keep this page private.</strong> Anyone with the second code can upload to your inbox.
    Close the page after pairing.</p>
  </footer>
</main>
</html>
"""


def generate(config: Path, url: str) -> Path:
    url = origin(url)
    config.mkdir(mode=0o700, parents=True, exist_ok=True)
    if config.stat().st_mode & 0o077:
        raise PermissionError("The configuration directory must be private.")
    code = pairing_svg(config, url)
    page = PAGE.replace("{install}", svg(APK)).replace("{pair}", code)
    path = config / "pair.html"
    publish(path, page.replace("{server}", html.escape(url)), replace=True)
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="Private directory (0700)")
    parser.add_argument("--url", required=True, help="Inbox HTTPS origin, e.g. https://example.com")
    parser.add_argument("--open", action="store_true", help="Open the local page with xdg-open")
    args = parser.parse_args(argv)
    try:
        page = generate(args.config.expanduser().absolute(), args.url)
    except PermissionError:
        parser.error("Use a private, writable configuration directory (mode 0700).")
    except (OSError, ValueError, DataOverflowError):
        parser.error("Check the HTTPS origin and the pairing credentials in access.json or token.")
    print(f"Private setup page saved to {page}")
    if args.open:
        try:
            subprocess.run(["xdg-open", str(page)], check=True)
        except (OSError, subprocess.CalledProcessError):
            parser.error("Open the saved setup page in a desktop browser.")


if __name__ == "__main__":
    main()
