import asyncio
from collections import OrderedDict
import logging
import weakref
from lru import LRU
import re
import time
from zoneinfo import ZoneInfo
from datetime import datetime
from pyrogram import enums

from temr.config import TIME_ZONE
from temr.database.users_chats_db import db

logger = logging.getLogger(__name__)


class temp(object):
    START_TIME = 0
    BANNED_USERS, BANNED_CHATS = set(), set()
    BOT, U_NAME = None, None
    BOT_READY = False
    CANCEL = False
    SEND_ALL_ENABLED = True
    SEARCH_MODE = "master"
    PM_FILES = {}
    USER_SESSIONS = OrderedDict()

    @classmethod
    def cache_session(cls, sid, session):
        cls.USER_SESSIONS[sid] = session
        cls.USER_SESSIONS.move_to_end(sid)
        if len(cls.USER_SESSIONS) > 5000:
            cls.USER_SESSIONS.popitem(last=False)

    REG_PENDING = {}


_rate_limits = {}


def is_rate_limited(user_id, action, seconds):
    key = f"{user_id}:{action}"
    now = time.time()

    if len(_rate_limits) > 300:
        cutoff = now - 60
        expired_keys = [k for k, v in _rate_limits.items() if v < cutoff]
        for k in expired_keys:
            _rate_limits.pop(k, None)

    if key in _rate_limits and now - _rate_limits[key] < seconds:
        return True

    _rate_limits[key] = now
    return False


async def is_check_admin(bot, chat_id, user_id):
    try:
        return (await bot.get_chat_member(chat_id, user_id)).status in (
            enums.ChatMemberStatus.ADMINISTRATOR,
            enums.ChatMemberStatus.OWNER,
        )
    except:
        return False


_settings_cache = LRU(200)
_settings_locks = weakref.WeakValueDictionary()
_CACHE_TTL = 300


def _settings_lock(group_id):
    # Never let an older cache miss overwrite a completed update.
    return _settings_locks.setdefault(group_id, asyncio.Lock())


async def get_settings(group_id):
    gid = int(group_id)
    async with _settings_lock(gid):
        cached = _settings_cache.get(gid)
        if cached and cached[1] > time.monotonic():
            return cached[0]
        data = await db.get_settings(gid)
        _settings_cache[gid] = data, time.monotonic() + _CACHE_TTL
        return data


async def save_group_settings(group_id, key, value=None):
    gid = int(group_id)
    async with _settings_lock(gid):
        data = await db.update_group_setting(gid, key, value)
        _settings_cache[gid] = data, time.monotonic() + _CACHE_TTL
        return data


def get_size(size):
    units = ["Bytes", "KB", "MB", "GB", "TB"]
    size, i = float(size), 0
    while size >= 1024 and i < 4:
        size, i = size / 1024, i + 1
    return f"{size:.2f} {units[i]}"


def get_readable_time(seconds):
    res, periods = "", [("d", 86400), ("h", 3600), ("m", 60), ("s", 1)]
    for name, sec in periods:
        if seconds >= sec:
            val, seconds = divmod(seconds, sec)
            res += f"{int(val)}{name} "
    return res.strip() or "0s"


def get_duration_str(seconds):
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return ""
    if total <= 0:
        return ""
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def get_wish():
    tz = ZoneInfo(TIME_ZONE)
    h = datetime.now(tz).hour
    return (
        "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 🌞"
        if h < 12
        else "ɢᴏᴏᴅ ᴀꜰᴛᴇʀɴᴏᴏɴ 🌗"
        if h < 18
        else "ɢᴏᴏᴅ ᴇᴠᴇɴɪɴɢ 🌘"
    )


async def get_seconds(time_string):
    match = re.fullmatch(
        r"(\d{1,10})\s*(month|min|mo|m|hour|hr|h|day|d|year|y|sec|s)s?",
        time_string.strip(),
        re.IGNORECASE,
    )
    if not match:
        return 0
    unit = match.group(2).lower()
    return int(match.group(1)) * {
        "s": 1,
        "sec": 1,
        "m": 60,
        "min": 60,
        "h": 3600,
        "hr": 3600,
        "hour": 3600,
        "d": 86400,
        "day": 86400,
        "mo": 2592000,
        "month": 2592000,
        "y": 31536000,
        "year": 31536000,
    }.get(unit, 0)
