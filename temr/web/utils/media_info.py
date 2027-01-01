import mimetypes
import time
from collections import OrderedDict

from pyrogram.file_id import FileId

from temr.config import BIN_CHANNEL
from temr.common import temp
from temr.web.utils.custom_dl import TGCustomYield
from temr.shared_work import shared_read

_TTL = 300
_MAX = 256
_CACHE = OrderedDict()
_INFLIGHT = {}


class MediaInfo:
    __slots__ = (
        "file_id",
        "file_id_obj",
        "file_size",
        "file_name",
        "mime_type",
        "is_video",
    )

    def __init__(self, file_id, file_id_obj, file_size, file_name, mime_type, is_video):
        self.file_id = file_id
        self.file_id_obj = file_id_obj
        self.file_size = file_size
        self.file_name = file_name
        self.mime_type = mime_type
        self.is_video = is_video


def media_mime(info):
    """Use the same type for the player, GET and HEAD, including video documents."""
    declared = (info.mime_type or "").partition(";")[0].strip().lower()
    if declared not in ("", "application/octet-stream", "binary/octet-stream"):
        return declared
    guessed = mimetypes.guess_type(info.file_name or "")[0]
    return guessed or (
        "video/mp4" if getattr(info, "is_video", False) else "application/octet-stream"
    )


def prime_media_info(msg, *, warm=False):
    msg_id = getattr(msg, "id", None)
    media = (
        getattr(msg, msg.media.value, None)
        if msg and getattr(msg, "media", None)
        else None
    )
    if not msg_id or not media or not getattr(media, "file_id", None):
        return None
    try:
        file_id_obj = FileId.decode(media.file_id)
    except Exception:
        return None
    info = MediaInfo(
        file_id=media.file_id,
        file_id_obj=file_id_obj,
        file_size=getattr(media, "file_size", None) or 0,
        file_name=getattr(media, "file_name", None),
        mime_type=getattr(media, "mime_type", None),
        is_video=bool(getattr(msg, "video", None)),
    )
    _CACHE[msg_id] = (time.monotonic(), info)
    _CACHE.move_to_end(msg_id)
    while len(_CACHE) > _MAX:
        _CACHE.popitem(last=False)
    if warm:
        TGCustomYield.warm_media_session(file_id_obj)
    return info


async def _fetch(message_id):
    msg = await temp.BOT.get_messages(BIN_CHANNEL, message_id)
    return prime_media_info(msg)


async def get_media_info(message_id, *, stale=None):
    hit = _CACHE.get(message_id)
    if hit and hit[1] is not stale and time.monotonic() - hit[0] < _TTL:
        _CACHE.move_to_end(message_id)
        return hit[1]

    _CACHE.pop(message_id, None)
    return await shared_read(_INFLIGHT, message_id, _fetch, message_id)
