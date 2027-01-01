import base64
import hashlib
import json
import logging
import re
import uuid
import zlib
from datetime import datetime, timedelta

from database.store import group_search_cursors

logger = logging.getLogger(__name__)


_GROUP_CURSOR_PREFIX = "g1_"
_GROUP_CURSOR_STORED_PREFIX = "g2_"
_GROUP_CURSOR_INLINE_LIMIT = 3200
_GROUP_CURSOR_INLINE_RAW_LIMIT = 131072
_GROUP_CURSOR_RAW_LIMIT = 4_000_000
_GROUP_CURSOR_SEEN_LIMIT = 100_000
_GROUP_CURSOR_TTL = 2 * 60 * 60


class _GroupCursorStorageError(RuntimeError):
    pass


class _GroupCursorLimitError(RuntimeError):
    pass


def _cursor_context(q, col, gf):
    return hashlib.sha256(json.dumps([q.lower(), col, gf], ensure_ascii=False).encode()).hexdigest()[:20]


def _validate_group_cursor(state, context):
    if (not isinstance(state, dict) or state.get("v") != 1 or state.get("ctx") != context
            or not isinstance(state.get("groups"), list) or len(state["groups"]) > _GROUP_CURSOR_SEEN_LIMIT
            or not isinstance(state.get("seen"), list) or len(state["seen"]) > _GROUP_CURSOR_SEEN_LIMIT
            or any(not isinstance(item, str) or len(item) > 256 for item in state["groups"] + state["seen"])
            or not isinstance(state.get("gp"), int) or not 0 <= state["gp"] <= len(state["groups"])
            or not isinstance(state.get("fp"), int) or not 0 <= state["fp"] <= 100000000
            or not isinstance(state.get("mp", 0), int) or not 0 <= state.get("mp", 0) <= 100000000):
        raise ValueError("Invalid cursor data")


async def _encode_group_cursor(state):
    try:
        _validate_group_cursor(state, state.get("ctx"))
    except ValueError as exc:
        raise _GroupCursorLimitError from exc
    payload = json.dumps(state, separators=(",", ":"), ensure_ascii=False).encode()
    if len(payload) > _GROUP_CURSOR_RAW_LIMIT:
        raise _GroupCursorLimitError
    compressed = zlib.compress(payload, 6)
    inline = _GROUP_CURSOR_PREFIX + base64.urlsafe_b64encode(compressed).decode().rstrip("=")
    if len(inline) <= _GROUP_CURSOR_INLINE_LIMIT and len(payload) <= _GROUP_CURSOR_INLINE_RAW_LIMIT:
        return inline
    token = uuid.uuid4().hex
    try:
        await group_search_cursors.insert_one({
            "_id": token, "payload": compressed,
            "expires_at": datetime.utcnow() + timedelta(seconds=_GROUP_CURSOR_TTL),
        })
    except Exception as exc:
        logger.warning(f"group pagination snapshot write failed: {exc}")
        raise _GroupCursorStorageError from exc
    return _GROUP_CURSOR_STORED_PREFIX + token


async def _decode_group_cursor(value, context):
    try:
        if value.startswith(_GROUP_CURSOR_PREFIX) and len(value) <= 48000:
            encoded = value[len(_GROUP_CURSOR_PREFIX):]
            compressed = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
            limit = _GROUP_CURSOR_INLINE_RAW_LIMIT
        elif re.fullmatch(r"g2_[0-9a-f]{32}", value):
            try:
                stored = await group_search_cursors.find_one({
                    "_id": value[len(_GROUP_CURSOR_STORED_PREFIX):],
                    "expires_at": {"$gt": datetime.utcnow()},
                })
            except Exception as exc:
                logger.warning(f"group pagination snapshot read failed: {exc}")
                raise _GroupCursorStorageError from exc
            if not stored:
                raise ValueError("Expired group pagination cursor")
            compressed = bytes(stored["payload"])
            limit = _GROUP_CURSOR_RAW_LIMIT
        else:
            raise ValueError("Invalid group pagination cursor")
        decoder = zlib.decompressobj()
        payload = decoder.decompress(compressed, limit + 1)
        if len(payload) > limit or decoder.unconsumed_tail or decoder.unused_data or not decoder.eof:
            raise ValueError("Cursor too large or incomplete")
        state = json.loads(payload)
        _validate_group_cursor(state, context)
        return state
    except (ValueError, TypeError, KeyError, zlib.error) as exc:
        raise ValueError("Invalid or expired group pagination cursor.") from exc


def _card_cursor_token(card):
    if card.get("group"):
        return "g:" + str(card.get("gid") or card.get("key") or "")
    fid = str(card.get("file_id") or "")
    return "f:" + hashlib.blake2s(fid.encode(), digest_size=16).hexdigest()
