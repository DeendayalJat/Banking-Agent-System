"""Webhook authentication: HMAC-SHA256 over "<timestamp>.<raw body>" plus a freshness window.
Senders send:  X-Timestamp: <unix seconds>   X-Signature: sha256=<hex>"""
import hashlib
import hmac
import time

from app.config.settings import get_settings
from app.utils.exceptions import AuthenticationFailed


def sign_headers(raw: bytes, secret: str, ts: int | None = None) -> dict:
    ts = int(time.time()) if ts is None else ts
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
    return {"X-Timestamp": str(ts), "X-Signature": f"sha256={mac}"}


def verify(raw: bytes, headers) -> None:
    s = get_settings()
    try:
        ts = int(headers.get("x-timestamp", ""))
    except ValueError:
        raise AuthenticationFailed("Missing or invalid X-Timestamp")
    if abs(time.time() - ts) > s.webhook_tolerance_seconds:
        raise AuthenticationFailed("Timestamp outside the allowed window")
    expected = sign_headers(raw, s.webhook_secret, ts)["X-Signature"]
    if not hmac.compare_digest(expected, headers.get("x-signature", "")):
        raise AuthenticationFailed("Invalid webhook signature")
