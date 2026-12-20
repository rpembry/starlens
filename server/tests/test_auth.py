import io
import json
import time
import urllib.request
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from starlens.receive import create_app
from starlens.store import Inbox


@pytest.fixture
def access(tmp_path, monkeypatch):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    issuer = "https://example-team.cloudflareaccess.com"
    audience = str(uuid4())
    key_id = str(uuid4())
    keys = {"keys": [public | {"alg": "RS256", "kid": key_id, "use": "sig"}]}
    requests = []

    def fetch(self, request, **kwargs):
        requests.append(request.full_url)
        return io.BytesIO(json.dumps(keys).encode())

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", fetch)
    (tmp_path / "cloudflare.json").write_text(
        json.dumps({"team": "example-team", "aud": audience})
    )
    claims = {"iss": issuer, "aud": [audience], "exp": int(time.time()) + 60}

    def assertion(payload, signing_key=private, algorithm="RS256"):
        return {
            "Cf-Access-Jwt-Assertion": jwt.encode(
                payload, signing_key, algorithm=algorithm, headers={"kid": key_id}
            )
        }

    return private, claims, assertion, requests


def test_cloudflare_access(tmp_path, access):
    private, claims, assertion, requests = access
    with TestClient(create_app(tmp_path, tmp_path)) as http:
        assert http.get("/v1/check").status_code == 401
        assert (
            http.get(
                "/v1/check", headers={"Cf-Access-Jwt-Assertion": "invalid"}
            ).status_code
            == 401
        )
        valid = assertion(claims)
        assert http.get("/gallery", headers=valid).status_code == 404
        assert http.get("/v1/check", headers=valid).headers["X-Starlens"] == "1"
        upload = http.put(
            f"/v1/media/{uuid4()}",
            content=b"synthetic",
            headers=valid
            | {
                "X-Captured-At": "1700000000000",
                "X-Batch": str(uuid4()),
                "Content-Type": "image/jpeg",
            },
        )
        assert upload.status_code == 200
        different = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        for invalid in (
            assertion(claims | {"iss": "https://other.cloudflareaccess.com"}),
            assertion(claims | {"aud": [str(uuid4())]}),
            assertion(claims | {"exp": 1}),
            assertion({"iss": claims["iss"], "aud": claims["aud"]}),
            assertion(claims, signing_key=different),
            assertion(claims, algorithm="RS512"),
        ):
            rejected = http.get("/v1/check", headers=invalid)
            assert rejected.status_code == 401
            assert "X-Starlens" not in rejected.headers
    assert requests == [f"{claims['iss']}/cdn-cgi/access/certs"]

    token = str(uuid4())
    (tmp_path / "token").write_text(token)
    with TestClient(create_app(tmp_path, tmp_path)) as http:
        headers = {
            "Authorization": "Bearer " + token,
            "Cf-Access-Authenticated-User-Email": "test@example.org",
        }
        assert http.get("/v1/check", headers=headers).status_code == 401
        assert http.put(f"/v1/media/{uuid4()}", headers=headers).status_code == 401


@pytest.mark.parametrize("invalid", ['{"team":"example.org","aud":"app"}', "null"])
def test_invalid_access_config_does_not_enable_bearer(tmp_path, invalid):
    (tmp_path / "token").write_text(str(uuid4()))
    (tmp_path / "cloudflare.json").write_text(invalid)
    with pytest.raises(ValueError):
        create_app(tmp_path, tmp_path)


def test_owner_gallery_isolation_and_delete(tmp_path, access, monkeypatch):
    from PIL import Image
    from starlens import gallery

    _, claims, assertion, _ = access
    host = "pictures.example.org"
    email = "owner@example.org"
    web = str(uuid4())
    config = tmp_path / "cloudflare.json"
    upload_settings = json.loads(config.read_text())
    config.write_text(
        json.dumps(upload_settings | {"host": host, "web_aud": web, "email": email})
    )
    monkeypatch.setattr(gallery, "WEB", tmp_path)
    for name in ["index.html", "app.js", "app.css"]:
        (tmp_path / name).write_text(name)
    service = assertion(claims)
    user_claims = claims | {"aud": [web], "email": email}
    owner = assertion(user_claims)
    with TestClient(create_app(tmp_path, tmp_path)) as http:
        for url in ["/", "/app.js", "/app.css", "/gallery"]:
            assert http.get(url).status_code == 401
            assert http.get(url, headers=service).status_code == 401
            response = http.get(url, headers=owner)
            assert response.status_code == 200
            assert response.headers["Cache-Control"] == "no-store"
            assert "unsafe-inline" not in response.headers["Content-Security-Policy"]
            assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert http.get("/v1/check", headers=owner).status_code == 401
        for wrong_user in [
            assertion(claims | {"aud": [web]}),
            assertion(user_claims | {"email": "someone@example.org"}),
        ]:
            wrong_user["Cf-Access-Authenticated-User-Email"] = email
            assert http.get("/gallery", headers=wrong_user).status_code == 403

        def put(mime, body):
            key = str(uuid4())
            headers = service | {
                "X-Batch": str(uuid4()),
                "X-Captured-At": "1700000000000",
                "Content-Type": mime,
            }
            assert (
                http.put(f"/v1/media/{key}", content=body, headers=headers).status_code
                == 200
            )
            return key

        jpeg = io.BytesIO()
        Image.new("RGB", (90, 45), "red").save(jpeg, "JPEG")
        key = put("image/jpeg", jpeg.getvalue())
        other = put("video/mp4", b"synthetic video bytes")
        risky = put("image/svg+xml", b"<svg/>")
        items = http.get("/gallery", headers=owner).json()["items"]
        assert [item["id"] for item in items] == [risky, other, key]
        assert all("path" not in item and item["source"] == "phone" for item in items)
        url = f"/gallery/{key}"
        for suffix in ("/preview", "/file"):
            assert http.get(url + suffix, headers=service).status_code == 401
        thumb = http.get(url + "/preview?max_edge=20", headers=owner)
        assert Image.open(io.BytesIO(thumb.content)).size == (20, 10)
        assert http.get(url + "/file", headers=owner).content == jpeg.getvalue()
        video = http.get(
            f"/gallery/{other}/file", headers=owner | {"Range": "bytes=2-4"}
        )
        assert video.status_code == 206 and video.content == b"nth"
        assert video.headers["content-disposition"].startswith("inline")
        assert video.headers["cache-control"] == "no-store"
        original = http.get(f"/gallery/{risky}/file", headers=owner)
        assert original.headers["content-type"] == "application/octet-stream"
        assert original.headers["content-disposition"].startswith("attachment")
        assert http.get(f"/gallery/{risky}/preview", headers=owner).status_code == 415

        action = {"Origin": f"https://{host}", "X-Starlens-Action": "delete"}
        assert http.delete(url, headers=service | action).status_code == 401
        for bad in [
            owner,
            owner | {"Origin": action["Origin"]},
            owner | action | {"Origin": "https://unrelated.example.org"},
        ]:
            assert http.delete(url, headers=bad).status_code == 403
        assert http.delete(url, headers=owner | action).status_code == 204
        assert http.delete(url, headers=owner | action).status_code == 404
        assert http.get(url + "/file", headers=owner).status_code == 404
        inbox = Inbox(tmp_path)
        assert not (inbox.root / key).exists()
        assert {x["id"] for x, _ in inbox.active(None)} == {other, risky}
        item, path = inbox.get(other)
        (path.parent / "item.json").write_text(
            json.dumps(item | {"expires_at": item["captured_at"]})
        )
        assert (
            http.delete(f"/gallery/{other}", headers=owner | action).status_code == 404
        )
        assert http.get(f"/gallery/{other}/file", headers=owner).status_code == 404
        assert http.get("/gallery", headers=owner).json()["count"] == 1


def test_setup_and_remote_boundaries(tmp_path, access, monkeypatch):
    import starlens.setup_site as setup
    from starlens.remote import remote_app

    _, claims, signed, _ = access
    phone = signed(claims)
    host = "starlens.example.com"
    email = "test@example.com"
    owner = signed(claims | {"aud": ["web"], "email": email})
    remote = signed(claims | {"aud": ["agent"]})
    config = tmp_path / "cloudflare.json"
    config.write_text(json.dumps(json.loads(config.read_text()) |
                                 dict(host=host, email=email, web_aud="web")))
    (tmp_path / "setup.json").write_text(json.dumps(dict(mcp_aud="agent")))
    for name in ("mcp", "access"):
        (tmp_path / (name + ".json")).write_text(json.dumps({
            "client_id": name, "client_secret": "synthetic-placeholder",
            "expires_at": "2030-12-20T00:00:00Z"}))
    headers = {"Origin": "https://" + host, "X-Starlens-Action": "setup"}
    with TestClient(create_app(tmp_path, tmp_path)) as c:
        for role in (phone, remote):
            assert c.get("/setup", headers=role).status_code == 401
            assert c.post("/setup/remote", headers=headers | role).status_code == 401
            assert c.post("/setup/phone", headers=headers | role).status_code == 401
        for path in ("/setup", "/setup/install.py", "/setup.css", "/setup.js"):
            r = c.get(path, headers=owner)
            assert r.status_code == 200
            assert "synthetic-placeholder" not in r.text
            assert r.headers["cache-control"] == "no-store"
        for route in ("remote", "credentials", "qr", "check", "phone"):
            assert c.post("/setup/" + route, headers=owner).status_code == 403
        assert c.post("/setup/qr", headers=headers | owner).content.startswith(b"<svg")
        phone_file = c.post("/setup/phone", headers=owner | headers)
        assert phone_file.headers["cache-control"] == "no-store"
        assert "starlens-phone.json" in phone_file.headers["content-disposition"]
        assert phone_file.json() == {
            "starlens": 1, "url": "https://" + host, "client_id": "access",
            "client_secret": "synthetic-placeholder",
        }
        assert c.post("/setup/phone", headers=owner | headers | {"Origin": "https://other.example"}).status_code == 403
        for route in ("remote", "credentials"):
            r = c.post("/setup/" + route, headers=owner | headers)
            assert r.json()["client_id"] == "mcp"
            assert r.json()["url"] == "https://" + host + "/mcp"
            assert r.headers["cache-control"] == "no-store"
        monkeypatch.setattr(setup, "check", lambda *a, **kw: True)
        class Reply:
            status = 200
            headers = {"X-Starlens": "1"}
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def open(self, *args, **kwargs): return self
        monkeypatch.setattr(setup, "build_opener", lambda *_: Reply())
        result = c.post("/setup/check", headers=owner | headers)
        assert result.json()["phone"] and result.json()["remote"]
        assert "synthetic-placeholder" not in result.text

    with TestClient(remote_app(tmp_path, tmp_path), base_url="https://" + host) as c:
        for role in (owner, phone, {}):
            assert c.post("/mcp", headers=role).status_code == 401
        r = c.post("/mcp", headers=remote | {"Accept": "application/json, text/event-stream"},
                   json={"jsonrpc": "2.0", "method": "tools/list", "id": 1})
        assert r.status_code == 200
        assert "starlens_share" in {t["name"] for t in r.json()["result"]["tools"]}
        assert r.headers["cache-control"] == "no-store"
