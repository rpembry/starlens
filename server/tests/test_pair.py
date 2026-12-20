"""Exercise setup using temporary credentials and no web browser."""

import json
import stat
from concurrent.futures import ThreadPoolExecutor

import pytest

from starlens import pair


@pytest.fixture
def qr_data(monkeypatch):
    codes = []
    encode = pair.svg

    def record(payload):
        codes.append(payload)
        return encode(payload)

    monkeypatch.setattr(pair, "svg", record)
    return codes


def test_offline_page_and_token(tmp_path, qr_data, capsys, monkeypatch):
    config = tmp_path / "config"
    origin = "https://example.com:8443"
    args = ["--config", str(config), "--url", origin + "/"]
    calls = []
    monkeypatch.setattr(pair.subprocess, "run", lambda cmd, check: calls.append(cmd))
    pair.main(args)
    assert not calls
    token = (config / "token").read_text().strip()
    assert len(token) == 43
    assert stat.S_IMODE(config.stat().st_mode) == 0o700
    assert stat.S_IMODE((config / "token").stat().st_mode) == 0o600
    page = config / "pair.html"
    assert stat.S_IMODE(page.stat().st_mode) == 0o600
    assert pair.APK in qr_data
    assert json.loads(next(code for code in qr_data if code != pair.APK)) == {
        "starlens": 1,
        "url": origin,
        "token": token,
    }
    text = page.read_text()
    assert text.count('class="qr"') == 2
    assert text.count('xmlns="http://www.w3.org/2000/svg"') == 2
    assert "default-src 'none'" in text and "<script" not in text
    assert origin in text and token not in text
    first_inode = page.stat().st_ino
    pair.main(args + ["--open"])
    assert calls == [["xdg-open", str(page)]]
    assert token not in "".join(capsys.readouterr())
    assert (config / "token").read_text().strip() == token
    assert page.stat().st_ino != first_inode
    assert page.read_text() == text
    assert sorted(config.iterdir()) == [page, config / "token"]


def test_service_auth_only(tmp_path, qr_data, capsys):
    auth = {"client_id": "sample-client", "client_secret": "synthetic-credential"}
    (tmp_path / "access.json").write_text(json.dumps({**auth, "other": "unused"}))
    pair.main(["--config", str(tmp_path), "--url", "https://EXAMPLE.COM/"])
    assert not (tmp_path / "token").exists()
    data = next(code for code in qr_data if code != pair.APK)
    assert " " not in data
    assert json.loads(data) == {"starlens": 1, "url": "https://example.com", **auth}
    visible = (tmp_path / "pair.html").read_text() + "".join(capsys.readouterr())
    assert all(value not in visible for value in auth.values())
    (tmp_path / "token").write_text("unused-token")
    qr_data.clear()
    pair.pairing_svg(tmp_path, "https://example.com")
    assert qr_data == [data]


def test_concurrent_pairing_keeps_one_token(tmp_path):
    with ThreadPoolExecutor(max_workers=4) as pool:
        credentials = list(pool.map(pair.credentials, [tmp_path] * 8))
    assert all(c == credentials[0] for c in credentials)
    assert list(tmp_path.iterdir()) == [tmp_path / "token"]


@pytest.mark.parametrize("bad", ['{"client_id":"sample-secret"}', "bad", "[]"])
def test_invalid_service_auth_never_falls_back(tmp_path, bad, capsys):
    (tmp_path / "access.json").write_text(bad)
    with pytest.raises(SystemExit):
        pair.main(["--config", str(tmp_path), "--url", "https://example.com"])
    assert "sample-secret" not in "".join(capsys.readouterr())
    assert not (tmp_path / "token").exists()
    assert not (tmp_path / "pair.html").exists()


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://user@example.com",
        "https://example.com/api",
        "https://example.com?query",
        "https://example.com#abc",
        "https://example.com:65536",
        "https://example.com:bad",
        "https://example.com\\@other.test",
    ],
)
def test_invalid_origin_makes_no_files(tmp_path, url):
    with pytest.raises(ValueError):
        pair.generate(tmp_path, url)
    assert not list(tmp_path.iterdir())
