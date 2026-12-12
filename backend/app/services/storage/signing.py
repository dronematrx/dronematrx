"""Backend-signed download links.

    token = base64url(json payload) "." base64url(HMAC-SHA256(secret, payload))

The payload names the resource (report artifact or media export), the
organization that owns it, the user who issued the link and the expiry.
Links are bearer links (they can be shared within their validity, like a
presigned URL) but they never expose the storage endpoint or credentials,
every use is verified and audited by the backend, and expiry is enforced
server-side (HTTP 403).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass

from app.core.config import get_settings


class LinkError(Exception):
    def __init__(self, reason: str, claims: "LinkClaims | None" = None):
        super().__init__(reason)
        self.reason = reason  # malformed | bad_signature | expired
        self.claims = claims  # only for "expired": the signature checked out, so these are authentic (used for audit)


@dataclass
class LinkClaims:
    kind: str  # report | export
    resource_id: str
    artifact: str
    organization_id: str
    issued_by: str
    issued_at: int
    expires_at: int


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _sig(body: bytes) -> bytes:
    return hmac.new(get_settings().SIGNED_URL_SECRET.encode(), body, hashlib.sha256).digest()


def sign(kind: str, resource_id: str, artifact: str, organization_id: str, issued_by: str, ttl_s: int | None = None,
         now: float | None = None) -> tuple[str, int]:
    now_i = int(now if now is not None else time.time())
    exp = now_i + int(ttl_s if ttl_s is not None else get_settings().SIGNED_URL_TTL_S)
    body = json.dumps({"k": kind, "r": resource_id, "a": artifact, "o": organization_id, "u": issued_by, "iat": now_i, "exp": exp},
                      separators=(",", ":"), sort_keys=True).encode()
    return f"{_b64(body)}.{_b64(_sig(body))}", exp


def verify(token: str, now: float | None = None) -> LinkClaims:
    try:
        body_b64, sig_b64 = token.split(".", 1)
        body, sig = _unb64(body_b64), _unb64(sig_b64)
    except (ValueError, base64.binascii.Error) as exc:
        raise LinkError("malformed") from exc
    if not hmac.compare_digest(sig, _sig(body)):
        raise LinkError("bad_signature")
    try:
        p = json.loads(body)
        claims = LinkClaims(p["k"], p["r"], p["a"], p["o"], p["u"], int(p["iat"]), int(p["exp"]))
    except (ValueError, KeyError, TypeError) as exc:
        raise LinkError("malformed") from exc
    if (now if now is not None else time.time()) >= claims.expires_at:
        raise LinkError("expired", claims)
    return claims


def link_url(token: str) -> str:
    return f"{get_settings().PUBLIC_API_BASE.rstrip('/')}/files/{token}"
