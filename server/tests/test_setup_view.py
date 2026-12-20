"""Optional offline setup regression using Chromium and synthetic pairing data."""

import io
import json
import os
from pathlib import Path

import pytest
from PIL import Image

from starlens.pair import svg

playwright = pytest.importorskip("playwright.sync_api")
WEB = Path(__file__).resolve().parents[1] / "starlens" / "web"
ORIGIN = "https://gallery.example.invalid"
PHONE = {
    "starlens": 1,
    "url": ORIGIN,
    "client_id": "synthetic-test-client-" + "x" * 12 + ".access",
    "client_secret": "synthetic-camera" * 4,
}


def test_setup_dialog_and_phone_download():
    code = svg(json.dumps(PHONE, separators=(",", ":")))

    def respond(route):
        path = route.request.url.removeprefix(ORIGIN)
        if path in ("/setup/qr", "/setup/phone"):
            assert route.request.method == "POST"
            assert route.request.headers.get("x-starlens-action") == "setup"
            if path == "/setup/qr":
                return route.fulfill(content_type="image/svg+xml", body=code)
            return route.fulfill(json=PHONE)
        if path in ("/setup", "/setup.js", "/setup.css"):
            name = "setup.html" if path == "/setup" else path[1:]
            return route.fulfill(path=WEB / name)
        return route.abort()

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, executable_path=os.getenv("STARLENS_CHROMIUM")
        )
        for width, height in [
            (1920, 1080),
            (1366, 768),
            (1024, 600),
            (375, 667),
            (800, 360),
        ]:
            page = browser.new_page(viewport={"width": width, "height": height})
            page.set_default_timeout(5000)
            page.route("**/*", respond)
            page.goto(ORIGIN + "/setup")
            button = page.locator("#qrButton")
            image = page.locator("#qr")
            button.click()
            image.wait_for(state="visible")
            image.evaluate("img => img.decode()")
            box = image.bounding_box()
            assert box and box["x"] >= 0 and box["y"] >= 0
            assert box["x"] + box["width"] <= width
            assert box["y"] + box["height"] <= height
            assert abs(box["width"] - box["height"]) <= 1
            assert box["width"] >= min(width * 0.75, height * 0.63)
            with Image.open(io.BytesIO(image.screenshot())) as rendered:
                assert rendered.convert("L").getextrema() == (0, 255)

            blob = image.get_attribute("src")
            assert blob.startswith("blob:")
            if width < 1000:
                page.locator("#hideQr").click()
            else:
                page.keyboard.press("Escape")
            image.wait_for(state="hidden")
            assert not image.get_attribute("src")
            assert button.get_attribute("aria-expanded") == "false"
            assert page.evaluate(
                "url => fetch(url).then(() => false, () => true)", blob
            )

            page.locator("#noCamera summary").click()
            with page.expect_download() as event:
                page.locator("#phoneFile").click()
            download = event.value
            assert download.suggested_filename == "starlens-phone.json"
            assert json.loads(download.path().read_text(encoding="utf-8")) == PHONE
            page.close()
        browser.close()
