import asyncio
import logging
import os
import time
from collections import deque
from lru import LRU

from pyrogram import Client, utils, raw
import pyrogram.errors as _herr
from pyrogram.errors import FloodWait
from pyrogram.file_id import FileId, FileType, ThumbnailSource
from temr.common import temp

logger = logging.getLogger(__name__)

PREFETCH = max(1, int(os.environ.get("STREAM_PREFETCH", "2")))
FETCH_CONCURRENCY = max(1, int(os.environ.get("STREAM_FETCH_CONCURRENCY", "2")))

_fetch_sem = None
_fetch_cooldown_until = 0.0


def _sem() -> asyncio.Semaphore:
    global _fetch_sem
    if _fetch_sem is None:
        _fetch_sem = asyncio.Semaphore(FETCH_CONCURRENCY)
    return _fetch_sem


async def _wait_for_fetch_cooldown():
    # Another in-flight request can extend the shared deadline while we sleep.
    while True:
        remaining = _fetch_cooldown_until - time.monotonic()
        if remaining <= 0:
            return
        await asyncio.sleep(remaining)


_RETRY_ERRORS = tuple(
    err
    for err in (
        asyncio.TimeoutError,
        OSError,
        getattr(_herr, "InternalServerError", None),
        getattr(_herr, "ServiceUnavailable", None),
        getattr(_herr, "BadMsgNotification", None),
    )
    if err is not None
)


_MIN_BLOCK = 4096
_MAX_BLOCK = 1024 * 1024


def range_blocks(first, length):
    """Yield aligned Telegram reads and the exact slice needed for each one."""
    end = first + length
    pos = first
    while pos < end:
        remaining = end - pos
        if pos == first:
            # Deliver half a block sooner on long plays. On a seek, avoid
            # downloading the unused prefix of the preceding MiB.
            cap = _MAX_BLOCK // 2 if remaining > _MAX_BLOCK else _MAX_BLOCK
            remaining = min(remaining, cap - pos % cap)
        else:
            # The next aligned boundary allows us to resume full-size reads.
            remaining = min(remaining, pos & -pos, _MAX_BLOCK)
        limit = max(_MIN_BLOCK, 1 << (remaining - 1).bit_length())
        offset = pos - pos % limit
        stop = min(end, offset + limit)
        yield offset, limit, pos - offset, stop - offset
        pos = stop


class TGCustomYield:
    _session_locks = {}
    # At most eight 1 MiB blocks. FileId identity scopes reuse to the exact
    # metadata object returned by the authenticated media lookup.
    _recent_chunks = LRU(8)
    _chunk_reads = {}

    def __init__(self):
        self.main_bot = temp.BOT

    async def generate_media_session(self, c: Client, d: FileId):
        # Kurigram publishes the session before startup and authorization
        # finish. Even cache hits must wait for an in-progress warmup.
        lock = TGCustomYield._session_locks.setdefault(d.dc_id, asyncio.Lock())
        async with lock:
            ms = c.media_sessions.get(d.dc_id)
            if ms:
                return ms
            try:
                return await c.get_session(d.dc_id, is_media=True)
            except (Exception, asyncio.CancelledError):
                failed = c.media_sessions.pop(d.dc_id, None)
                if failed is not None:
                    try:
                        await failed.stop()
                    except Exception:
                        logger.debug("Media session cleanup failed", exc_info=True)
                raise

    @classmethod
    def warm_media_session(cls, file_id_obj: FileId):
        bot = getattr(temp, "BOT", None)
        if not bot or not isinstance(file_id_obj, FileId):
            return None
        media_sessions = getattr(bot, "media_sessions", None)
        if isinstance(media_sessions, dict) and media_sessions.get(file_id_obj.dc_id):
            return None
        if not hasattr(bot, "get_session"):
            return None

        async def _warm():
            try:
                await cls().generate_media_session(bot, file_id_obj)
            except Exception:
                pass

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        return loop.create_task(_warm())

    @staticmethod
    async def get_location(f: FileId):
        if f.file_type == FileType.CHAT_PHOTO:
            if f.chat_id > 0:
                peer = raw.types.InputPeerUser(
                    user_id=f.chat_id, access_hash=f.chat_access_hash
                )
            elif f.chat_access_hash == 0:
                peer = raw.types.InputPeerChat(chat_id=-f.chat_id)
            else:
                peer = raw.types.InputPeerChannel(
                    channel_id=utils.get_channel_id(f.chat_id),
                    access_hash=f.chat_access_hash,
                )
            return raw.types.InputPeerPhotoFileLocation(
                peer=peer,
                photo_id=f.media_id,
                big=f.thumbnail_source
                in (
                    ThumbnailSource.CHAT_PHOTO_BIG,
                    getattr(
                        ThumbnailSource,
                        "CHAT_PHOTO_BIG_LEGACY",
                        ThumbnailSource.CHAT_PHOTO_BIG,
                    ),
                ),
            )
        if f.file_type == FileType.PHOTO:
            return raw.types.InputPhotoFileLocation(
                id=f.media_id,
                access_hash=f.access_hash,
                file_reference=f.file_reference,
                thumb_size=f.thumbnail_size,
            )
        return raw.types.InputDocumentFileLocation(
            id=f.media_id,
            access_hash=f.access_hash,
            file_reference=f.file_reference,
            thumb_size=f.thumbnail_size,
        )

    async def _get_chunk(self, ms, loc, offset, limit) -> bytes:
        global _fetch_cooldown_until
        query = raw.functions.upload.GetFile(location=loc, offset=offset, limit=limit)
        use_invoke = hasattr(ms, "invoke")
        attempts = 2 if use_invoke else 4
        for attempt in range(attempts):
            try:
                async with _sem():
                    await _wait_for_fetch_cooldown()
                    try:
                        if use_invoke:
                            r = await ms.invoke(query, retries=2, sleep_threshold=0)
                        else:
                            r = await ms.send(query)
                    except FloodWait as e:
                        wait = int(
                            getattr(e, "value", None) or getattr(e, "seconds", 0) or 0
                        )
                        _fetch_cooldown_until = max(
                            _fetch_cooldown_until, time.monotonic() + wait + 0.5
                        )
                        raise
                if isinstance(r, raw.types.upload.File):
                    return r.bytes
                logger.warning(
                    f"GetFile unexpected response {type(r).__name__} @ {offset}"
                )
                return b""
            except FloodWait as e:
                wait = int(getattr(e, "value", None) or getattr(e, "seconds", 0) or 0)
                if attempt == attempts - 1 or wait > 20:
                    raise
                logger.warning(
                    f"GetFile FloodWait {wait}s @ {offset}; cooling down concurrent requests"
                )
            except _RETRY_ERRORS as e:
                if attempt == attempts - 1:
                    raise
                logger.warning(f"GetFile retry {attempt + 1} @ {offset}: {e!r}")
                await asyncio.sleep(0.4 * (attempt + 1))
        return b""

    async def _read_chunk(self, props, ms, loc, offset, limit, file_size=None):
        # A seek or codec probe may ask for just a few bytes of a larger
        # already fetched block. Reuse only the same authenticated FileId.
        now = time.monotonic()
        size = limit
        task = None
        while size <= _MAX_BLOCK:
            start = offset - offset % size
            key = (props, start, size)
            cached = self._recent_chunks.get(key)
            if cached:
                if cached[0] > now:
                    cut = offset - start
                    return memoryview(cached[1])[cut : cut + limit]
                del self._recent_chunks[key]
            # Power-of-two alignment guarantees the larger block covers this read.
            task = self._chunk_reads.get(key)
            if task is not None:
                break
            size *= 2

        if task is None:
            start, size = offset, limit
            key = (props, start, size)
            task = asyncio.create_task(self._get_chunk(ms, loc, offset, limit))
            task.readers = 0
            self._chunk_reads[key] = task
        task.readers += 1
        try:
            data = await asyncio.shield(task)
            # A short block is reusable only if it reaches the known EOF.
            if data and (len(data) == size or start + len(data) == file_size):
                self._recent_chunks[key] = (time.monotonic() + 15, data)
            cut = offset - start
            return memoryview(data)[cut : cut + limit]
        finally:
            task.readers -= 1
            if not task.readers:
                self._chunk_reads.pop(key, None)
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                elif not task.cancelled():
                    task.exception()

    async def yield_file(self, props: FileId, first: int, length: int, file_size: int):
        ms = await self.generate_media_session(self.main_bot, props)
        loc = await self.get_location(props)
        blocks = range_blocks(first, length)
        pending = deque()

        def schedule():
            while len(pending) < min(PREFETCH, FETCH_CONCURRENCY):
                block = next(blocks, None)
                if block is None:
                    break
                offset, limit, begin, end = block
                task = asyncio.create_task(
                    self._read_chunk(props, ms, loc, offset, limit, file_size)
                )
                pending.append((task, begin, end))

        try:
            schedule()
            while pending:
                task, begin, end = pending.popleft()
                chunk = await task
                if len(chunk) < end:
                    raise RuntimeError("Telegram returned an incomplete media block")
                # Include the block being written in the configured window.
                yield chunk[begin:end]
                del chunk, task
                schedule()
        finally:
            for task, _, _ in pending:
                task.cancel()
            if pending:
                await asyncio.gather(
                    *(task for task, _, _ in pending), return_exceptions=True
                )
