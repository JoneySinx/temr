import base64
import hashlib
import hmac
import logging
import os
import time

_logger = logging.getLogger(__name__)

PUBLIC_LINK_TTL = 24 * 3600
STREAM_TTL = 6 * 3600
MAX_ADMIN_TTL = 365 * 24 * 3600

_FALLBACK_KEY = hashlib.sha256(b"stream-link:ephemeral:" + os.urandom(32)).digest()
_KEY = _FALLBACK_KEY
_fallback_warned = False


async def init_secret(database=None):
    global _KEY
    if _KEY is not _FALLBACK_KEY:
        return
    if database is None:
        from temr.database.users_chats_db import db as database
    raw = await database.get_stream_secret()
    _KEY = hashlib.sha256(b"stream-link:" + raw.encode()).digest()
    _logger.info("✅ Stream signing secret loaded from DB")


def _key():
    global _fallback_warned
    if _KEY is _FALLBACK_KEY and not _fallback_warned:
        _fallback_warned = True
        _logger.warning(
            "⚠️ Using a temporary stream signing key because init_secret was not called. "
            "Links will expire on restart."
        )
    return _KEY


def _sig(mid: int, exp: int, *, public=False) -> str:
    # Preserve the original private payload for previously issued admin links.
    prefix = "public-file-v1:" if public else ""
    mac = hmac.new(
        _key(), f"{prefix}{int(mid)}:{int(exp)}".encode(), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(mac[:16]).decode().rstrip("=")


def sign_params(mid: int, ttl=STREAM_TTL, *, public=False) -> str:
    exp = 0 if ttl is None else int(time.time()) + int(ttl)
    return f"e={exp}&s={_sig(mid, exp, public=public)}"


def verify(mid: int, exp, sig, *, public=False) -> bool:
    try:
        exp = int(exp)
        sig_str = str(sig or "")
        if not sig_str.isascii():
            return False
    except (TypeError, ValueError):
        return False
    if exp < 0 or (exp and exp < time.time()):
        return False
    return hmac.compare_digest(_sig(mid, exp, public=public), sig_str)
