"""Choose one authentication method at startup. Never fall back per request."""

import json
import re
import secrets
from pathlib import Path

import jwt
from fastapi import HTTPException, Request, Response


def cloudflare(settings: dict):
    team = settings["team"]
    audience = settings["aud"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", team):
        raise ValueError("Provide the Cloudflare Access team name without a domain.")
    if not isinstance(audience, str) or not audience.strip():
        raise ValueError("Missing Cloudflare Access application audience.")
    issuer = f"https://{team}.cloudflareaccess.com"
    keys = jwt.PyJWKClient(
        f"{issuer}/cdn-cgi/access/certs", cache_jwk_set=True, timeout=10
    )

    def check(request: Request):
        assertions = request.headers.getlist("cf-access-jwt-assertion")
        if len(assertions) != 1:
            raise HTTPException(401, "Access assertion required.")
        assertion = assertions[0]
        try:
            key = keys.get_signing_key_from_jwt(assertion)
            return jwt.decode(
                assertion,
                key=key.key,
                algorithms=["RS256"],
                audience=audience,
                issuer=issuer,
                options={"require": ["exp", "iss", "aud"]},
            )
        except jwt.exceptions.PyJWKClientConnectionError:
            raise HTTPException(503, "Access keys unavailable.") from None
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
            raise HTTPException(401, "Invalid Access assertion.") from None

    return check


def bearer(token: bytes):
    if not token:
        raise ValueError("Missing upload token.")

    def check(request: Request):
        supplied = request.headers.get("authorization", "").encode("latin-1")
        if not secrets.compare_digest(supplied, b"Bearer " + token):
            raise HTTPException(401, "Unauthorized.", {"WWW-Authenticate": "Bearer"})

    return check


def access_settings(config: Path):
    access = config / "cloudflare.json"
    if access.exists() or access.is_symlink():
        settings = json.loads(access.read_text(encoding="utf-8"))
        if not isinstance(settings, dict):
            raise ValueError("Cloudflare Access configuration must be a JSON object.")
        return settings
    return None


def web_authorization(config: Path):
    """Only the signed owner identity in the separate browser application."""
    settings = access_settings(config)
    if not settings or not all(settings.get(k) for k in ("web_aud", "email", "host")):
        raise ValueError("Web Access configuration is incomplete.")
    if settings["aud"] == settings["web_aud"]:
        raise ValueError("Upload and browser Access applications must be distinct.")
    verify = cloudflare({"team": settings["team"], "aud": settings["web_aud"]})

    def owner(request: Request):
        claims = verify(request)
        if claims.get("email") != settings["email"]:
            raise HTTPException(403, "Owner access required.")
        return claims

    return owner


def authorization(config: Path):
    settings = access_settings(config)
    if settings is not None:
        check = cloudflare(settings)
    else:
        check = bearer((config / "token").read_bytes().strip())

    # FastAPI runs sync dependencies off the event loop during a JWKS refresh.
    def authorize(request: Request, response: Response):
        check(request)
        response.headers["X-Starlens"] = "1"

    return authorize
