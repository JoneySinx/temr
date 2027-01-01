import hashlib
import hmac
import json
import os
import time
import urllib.parse

from aiohttp import web

from database.users_chats_db import web_db
from info import ADMINS, BOT_TOKEN, is_bot_admin
from utils import temp

VERIFIED_SESSION_ADMIN = web.RequestKey("verified_session_admin", int)
VERIFIED_TELEGRAM_ADMIN = web.RequestKey("verified_telegram_admin", int)
INIT_DATA_MAX_AGE = max(60, int(os.environ.get("INIT_DATA_TTL", "86400")))


def verify_telegram_init_data(init_data: str) -> dict | None:
    try:
        parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", None)
        if not received_hash:
            return None
        try:
            auth_date = int(parsed.get("auth_date", 0))
        except (TypeError, ValueError):
            return None
        now = time.time()
        if auth_date <= 0 or (now - auth_date) > INIT_DATA_MAX_AGE or (auth_date - now) > 300:
            return None
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
        secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        expected_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected_hash, received_hash):
            return None
        user_str = parsed.get("user", "{}")
        return json.loads(user_str)
    except Exception:
        return None


async def _resolve_role_for_tg(tg_id):
    return "admin" if is_bot_admin(tg_id, ADMINS) and tg_id not in temp.BANNED_USERS else None


async def get_user_role(req):
    if isinstance(req, web.Request) and VERIFIED_TELEGRAM_ADMIN in req:
        return 'admin', req[VERIFIED_TELEGRAM_ADMIN]
    init_data = req.headers.get("X-Telegram-Init-Data", "").strip()
    if init_data:
        user = verify_telegram_init_data(init_data)
        if isinstance(user, dict):
            tg_id = user.get("id")
            if tg_id:
                role = await _resolve_role_for_tg(tg_id)
                if role: return role, tg_id
        return None, None

    role, tg_id = await get_auth(req)
    return (role, tg_id) if role else (None, None)


async def get_auth(req):
    if isinstance(req, web.Request) and VERIFIED_SESSION_ADMIN in req:
        return 'admin', req[VERIFIED_SESSION_ADMIN]
    return await _session_auth(req.cookies.get('user_session'))


async def get_media_auth(req):
    return await _session_auth(req.cookies.get('admin_media'), 'media:')


async def _session_auth(token, prefix=''):
    if not token or ':' in token:
        return None, None
    s_user = prefix + token
    session = temp.USER_SESSIONS.get(s_user)
    if not session:
        try:
            session = await web_db.get_session(s_user)
            if session:
                temp.USER_SESSIONS[s_user] = session
        except Exception:
            session = None
    if not session or session['expiry'] <= time.time():
        temp.USER_SESSIONS.pop(s_user, None)
        return None, None
    tg_id = int(session['tg_id'])
    if is_bot_admin(tg_id, ADMINS) and tg_id not in temp.BANNED_USERS:
        return 'admin', tg_id
    return None, None


async def require_admin(req):
    role, uid = await get_user_role(req)
    if role != "admin":
        raise web.HTTPForbidden(headers={"Cache-Control": "no-store"})
    return role, uid


async def require_session(req):
    """Browser-only actions must never accept a media cookie or Telegram header alone."""
    role, uid = await get_auth(req)
    if role != "admin":
        if req.method == "GET" and not req.path.startswith("/api/"):
            raise web.HTTPFound("/login")
        raise web.HTTPForbidden(headers={"Cache-Control": "no-store"})
    return role, uid
