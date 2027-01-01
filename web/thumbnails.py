import asyncio
import io
import logging
import time
import uuid
from collections import OrderedDict, deque
from contextlib import asynccontextmanager

from aiohttp import web
from pyrogram.errors import FloodWait

from database import metadata
from database.files import propagate_file_fields
from database.metadata import build_media_meta, msg_media
from database.store import COLLECTIONS, FILE_COLLECTIONS, groups
from database.users_chats_db import db
from info import BIN_CHANNEL, MEDIA_STORAGE_CHANNEL
from media_probe import probe_telegram_file, should_probe_media
from media_queue import background_send
from utils import temp
from web import search_cache
from web.file_routes import _group_cleanup, _invalidate_file_caches
from web.group_routes import (
    _episode_rows,
    _preview_write_filter,
    _target_changed_response,
)
from web.grouping import group_type, label_episode_key
from web.http import api_error, fast_json_response, get_client_ip
from web.identity import require_admin
from web.media_urls import thumbnail_version
from web.membership import _serialize_group_writes
from web.playback import _wait_for_telegram
from web.results import _episode_meta, _with_episode_meta
from web.search_cache import thumb_cache, thumb_semaphore

logger = logging.getLogger(__name__)
routes = web.RouteTableDef()


thumb_locks = {}

@asynccontextmanager
async def _thumbnail_lock(key):
    entry = thumb_locks.get(key)
    if entry is None:
        entry = [asyncio.Lock(), 0]
        thumb_locks[key] = entry
    entry[1] += 1
    try:
        async with entry[0]:
            yield
    finally:
        entry[1] -= 1
        if not entry[1] and thumb_locks.get(key) is entry:
            del thumb_locks[key]


_catalog_cache = OrderedDict()


async def catalog_image(key, *, cache=True):
    """Share downloads across authenticated catalogue views, capped at 12 MiB."""
    async with _thumbnail_lock(("catalog", key)):
        if cache and key in _catalog_cache:
            _catalog_cache.move_to_end(key)
            return _catalog_cache[key]
        async with thumb_semaphore:
            file_data = await temp.BOT.download_media(key, in_memory=True)
            if not file_data:
                return None
            try:
                body = file_data.getvalue()
            finally:
                file_data.close()
        if cache and body and len(body) <= 512 * 1024:
            _catalog_cache[key] = body
            while len(_catalog_cache) > 24:
                _catalog_cache.popitem(last=False)
        return body


# A slow Telegram extraction must not occupy all saved-thumbnail download slots.
_extraction_slots = asyncio.Semaphore(4)


_poster_jobs = set()
_poster_slots = asyncio.Semaphore(8)


async def _queue_backup(*args):
    # Apply backpressure before creating tasks, not after filling RAM with images.
    await _poster_slots.acquire()
    job = asyncio.create_task(_store_poster(*args))
    _poster_jobs.add(job)
    def finished(task):
        _poster_slots.release()
        _poster_jobs.discard(task)
        if not task.cancelled() and task.exception():
            logger.warning("Poster backup failed", exc_info=task.exception())
    job.add_done_callback(finished)


async def _store_poster(target_collection, col_name, fid, existing, thumb_id, img_bytes):
    fields = {"thumb_url": f"TG_ID:{thumb_id}"}
    try:
        with io.BytesIO(img_bytes) as photo_buf:
            photo_buf.name = f"thumb_{fid}.jpg"
            uploaded = await background_send(
                temp.BOT.send_photo,
                chat_id=MEDIA_STORAGE_CHANNEL, photo=photo_buf
            )
        fields = metadata.stored_thumbnail_fields(uploaded) or fields
    except Exception:
        logger.warning("Thumbnail re-upload to MEDIA_STORAGE_CHANNEL failed; using extracted thumb_id", exc_info=True)
    observed_thumb = (existing or {}).get("thumb_url", {"$exists": False})
    result = await target_collection.update_one(
        {"_id": fid, "thumb_url": observed_thumb, "is_thumb_permanent": {"$ne": True},
         "thumb_source": {"$ne": "web"}, "thumb_admin_set": {"$ne": True}},
        {"$set": fields}
    )
    if not result.matched_count:
        return
    await propagate_file_fields(
        fid,
        set_fields=fields,
        guard={"is_thumb_permanent": {"$ne": True}, "thumb_source": {"$ne": "web"},
               "thumb_admin_set": {"$ne": True}},
        skip_collections=[col_name],
    )


def _remember_upload(key, revision, image):
    # Bound memory and only serve JPEG data from the existing JPEG endpoint.
    if len(image) <= 512 * 1024 and image.startswith(b"\xff\xd8\xff") and image.endswith(b"\xff\xd9"):
        thumb_cache[f"{key}:{revision}"] = bytes(image)


_preview_repairs = {}
_preview_worker = asyncio.Semaphore(1)


def _schedule_preview_repair(col, fid, existing, msg, image, cache_key):
    if not existing.get(metadata.RESOLUTION_POLICY_FIELD):
        return False
    if fid in _preview_repairs:
        return True
    if len(_preview_repairs) >= 24:
        return False
    try:
        from plugins.repair_library import repair_web_preview
    except ImportError:
        return False

    async def work():
        try:
            async with _preview_worker:
                changed = await repair_web_preview(temp.BOT, col, fid, existing, msg, image)
                if changed and not image:
                    thumb_cache.pop(cache_key, None)
        except Exception:
            logger.warning("Background preview repair interrupted", exc_info=True)
        finally:
            _preview_repairs.pop(fid, None)

    _preview_repairs[fid] = asyncio.create_task(work())
    return True


async def _get_or_fetch_thumb(fid, col_name="primary", is_retry=False, version="", *, saved_only=False):
    cache_key = f"{col_name}:{fid}" + (f":{version[:100]}" if version else "")

    if is_retry:
        if cache_key in thumb_cache and thumb_cache[cache_key] == "NO_THUMB":
            del thumb_cache[cache_key]

    if cache_key in thumb_cache:
        cached_val = thumb_cache[cache_key]
        return None if cached_val == "NO_THUMB" else cached_val

    async with _thumbnail_lock(cache_key):
        if cache_key in thumb_cache:
            cached_val = thumb_cache[cache_key]
            return None if cached_val == "NO_THUMB" else cached_val

        async def _fetch():
            if col_name not in FILE_COLLECTIONS:
                thumb_cache[cache_key] = "NO_THUMB"
                return None
            target_collection = FILE_COLLECTIONS[col_name]
            existing = await target_collection.find_one(
                {"_id": fid},
                {metadata.RESOLUTION_POLICY_FIELD: 1, "thumb_url": 1, "thumb_revision": 1, "is_thumb_permanent": 1,
                 "thumb_source": 1, "thumb_admin_set": 1,
                 "duration": 1, "meta": 1, "file_ref": 1, "file_size": 1, "file_name": 1}
            )
            if not existing:
                thumb_cache[cache_key] = "NO_THUMB"
                return None

            indexed_preview = (existing.get(metadata.RESOLUTION_POLICY_FIELD)
                               and not existing.get("is_thumb_permanent")
                               and not existing.get("thumb_admin_set") and existing.get("thumb_source") != "web")
            if saved_only and indexed_preview:
                return None  # Only an actual view should start repair.
            if existing and (existing.get("thumb_url") or "").startswith("TG_ID:"):
                saved_thumb_id = existing["thumb_url"].replace("TG_ID:", "")
                try:
                    async with thumb_semaphore:
                        file_data = await temp.BOT.download_media(saved_thumb_id, in_memory=True)
                    if file_data:
                        img_bytes = file_data.getvalue()
                        thumb_cache[cache_key] = img_bytes
                        if indexed_preview:
                            _schedule_preview_repair(target_collection, fid, existing, None, img_bytes, cache_key)
                        return img_bytes
                except FloodWait:
                    return None
                except Exception:
                    pass
                if (existing.get("is_thumb_permanent") or existing.get("thumb_source") == "web"
                        or existing.get("thumb_admin_set") is True):
                    return None

            if saved_only:
                return None
            async with _extraction_slots:
                return await _extract(target_collection, existing)

        async def _extract(target_collection, existing):
            for attempt in range(2):
                msg = None
                try:
                    msg = await background_send(
                        temp.BOT.send_cached_media, chat_id=BIN_CHANNEL, file_id=existing.get("file_ref") or fid
                    )
                    await db.add_to_delete_queue(BIN_CHANNEL, msg.id, 5)
                    media = msg_media(msg) or getattr(msg, "video", None) or getattr(msg, "document", None)
                    thumbs = getattr(media, "thumbs", None) or []
                    thumb_id = metadata.best_thumbnail_id(media) or (thumbs[0].file_id if thumbs else None)
                    img_bytes = None
                    if thumb_id:
                        try:
                            file_data = await temp.BOT.download_media(thumb_id, in_memory=True)
                            if file_data:
                                with file_data:
                                    img_bytes = file_data.getvalue()
                        except FloodWait:
                            raise
                        except Exception:
                            logger.debug("Preview download failed, trying video fallback", exc_info=True)
                    if not _schedule_preview_repair(target_collection, fid, existing, msg, img_bytes, cache_key):
                        await _schedule_thumb_backfill(target_collection, fid, existing, msg)
                        if img_bytes:
                            await _queue_backup(target_collection, col_name, fid, existing, thumb_id, img_bytes)
                    thumb_cache[cache_key] = img_bytes or "NO_THUMB"
                    return img_bytes or None

                except FloodWait as exc:
                    logger.info("Thumbnail deferred for Telegram cooldown (%ss)", exc.value)
                    return None
                except Exception:
                    # Never send the same media again for a failed DB update.
                    if msg is not None or attempt:
                        logger.warning("Thumbnail extraction failed", exc_info=True)
                        return thumb_cache.get(cache_key)
                    await asyncio.sleep(1)

            return None

        return await _fetch()


async def _backfill_media_meta(col, fid, existing, msg):
    try:
        if existing and (existing.get("meta") or {}).get("w"):
            return
        media = msg_media(msg)
        if not media:
            return
        existing = existing or {}
        probed = {}
        needs_probe = should_probe_media(media, existing.get("file_name", ""))
        if needs_probe:
            try:
                fresh_ref = getattr(media, "file_id", None) or existing.get("file_ref")
                if fresh_ref:
                    probed = await probe_telegram_file(
                        temp.BOT, fresh_ref,
                        file_size=existing.get("file_size", 0) or 0,
                        file_name=str(existing.get("file_name", "")),
                    )
            except Exception:
                probed = {}
        meta = build_media_meta(media, probed or None)
        if not (meta["w"] or meta["h"] or meta["mime"]):
            return
        set_payload = {f"meta.{k}": v for k, v in meta.items()}
        pdur = 0
        if needs_probe and not (probed.get("w") and probed.get("h")):
            set_payload.pop("meta.v", None)
        else:
            try:
                pdur = int((probed or {}).get("duration") or 0)
            except (TypeError, ValueError):
                pass
        observed_meta = existing.get("meta", {"$exists": False})
        # Automatic backfills are hints. Never replace a checked resolution
        # on another copy or a concurrent admin edit.
        guard = metadata.UNVERIFIED_RESOLUTION
        saved = await col.update_one({"_id": fid, "meta": observed_meta, **guard}, {"$set": set_payload})
        if saved.matched_count:
            if "meta.v" in set_payload:
                await propagate_file_fields(fid, set_fields=set_payload, guard=guard, skip_collections=[col])
            else:
                await propagate_file_fields(
                    fid, set_fields=set_payload,
                    guard={**guard, "$or": [{"meta.w": {"$exists": False}}, {"meta.w": 0}]},
                    skip_collections=[col],
                )
        if saved.matched_count and pdur > 0:
            try:
                media_duration = int(getattr(media, "duration", 0) or 0)
            except (TypeError, ValueError):
                media_duration = 0
            observed = existing.get("duration")
            allowed = [observed]
            if not observed and media_duration > 0:
                allowed.append(media_duration)
            dur_saved = await col.update_one({"_id": fid, "duration": {"$in": allowed}}, {"$set": {"duration": pdur}})
            if dur_saved.matched_count:
                await propagate_file_fields(fid, set_fields={"duration": pdur}, skip_collections=[col])
    except Exception as e:
        logger.debug(f"Media meta backfill skipped for {fid}: {e}")


async def _backfill_duration(col, fid, existing, msg):
    try:
        if existing and existing.get("duration"):
            return
        media = msg_media(msg)
        duration = int(getattr(media, "duration", 0) or 0)
        if duration > 0:
            observed = (existing or {}).get("duration", {"$exists": False})
            saved = await col.update_one({"_id": fid, "duration": observed}, {"$set": {"duration": duration}})
            if saved.matched_count:
                await propagate_file_fields(
                    fid, set_fields={"duration": duration},
                    guard={"$or": [{"duration": {"$exists": False}}, {"duration": 0}, {"duration": None}]},
                    skip_collections=[col],
                )
    except Exception as e:
        logger.debug(f"Duration backfill skipped for {fid}: {e}")


_THUMB_BACKFILL_TASKS = set()
_THUMB_BACKFILL_SEMAPHORE = asyncio.Semaphore(2)
_THUMB_BACKFILL_LIMIT = 32


async def _run_thumb_backfill(col, fid, existing, msg):
    try:
        async with _THUMB_BACKFILL_SEMAPHORE:
            await _backfill_duration(col, fid, existing, msg)
            await _backfill_media_meta(col, fid, existing, msg)
    except Exception as exc:
        logger.warning("Thumbnail metadata backfill failed for %s: %s", fid, exc)


async def _schedule_thumb_backfill(col, fid, existing, msg):
    if existing and existing.get('duration') and (existing.get('meta') or {}).get('w'):
        return
    if len(_THUMB_BACKFILL_TASKS) >= _THUMB_BACKFILL_LIMIT:
        await _run_thumb_backfill(col, fid, existing, msg)
        return
    task = asyncio.create_task(_run_thumb_backfill(col, fid, existing, msg))
    _THUMB_BACKFILL_TASKS.add(task)
    task.add_done_callback(_THUMB_BACKFILL_TASKS.discard)


_warming = set()
_warm_slots = asyncio.Semaphore(3)


def _warm_thumbnail(doc, epoch):
    key = (doc["_id"], doc.get("source_col", "primary"), thumbnail_version(doc))
    if key in _warming or len(_warming) >= 24:
        return
    _warming.add(key)

    async def run():
        try:
            async with _warm_slots:
                if epoch == search_cache.epoch:
                    await _get_or_fetch_thumb(key[0], col_name=key[1], version=key[2], saved_only=True)
        except Exception:
            logger.debug("Thumbnail prefetch failed", exc_info=True)
        finally:
            _warming.discard(key)

    asyncio.create_task(run())


_THUMB_RATE_WINDOW = 10.0
_THUMB_RATE_LIMIT = 150
_THUMB_RATE_HITS = {}


def _thumb_rate_limited(req) -> bool:
    ip = get_client_ip(req)
    now = time.time()
    if len(_THUMB_RATE_HITS) > 4000 and ip not in _THUMB_RATE_HITS:
        for k in list(_THUMB_RATE_HITS):
            dq = _THUMB_RATE_HITS[k]
            while dq and now - dq[0] >= _THUMB_RATE_WINDOW:
                dq.popleft()
            if not dq:
                _THUMB_RATE_HITS.pop(k, None)
    dq = _THUMB_RATE_HITS.get(ip)
    if dq is None:
        dq = _THUMB_RATE_HITS[ip] = deque()
    while dq and now - dq[0] >= _THUMB_RATE_WINDOW:
        dq.popleft()
    if len(dq) >= _THUMB_RATE_LIMIT:
        return True
    dq.append(now)
    return False


@routes.get("/api/thumb")
async def get_telegram_thumb(req):
    await require_admin(req)
    fid = req.query.get("file_id")
    col_name = req.query.get("col", "primary").lower()
    is_retry = req.query.get("retry", "false").lower() == "true"
    if not fid:
        return web.Response(status=400)
    if _thumb_rate_limited(req):
        return web.Response(status=429, headers={"Retry-After": "5", "Cache-Control": "no-store"})
    version = req.query.get("v", "")[:100]
    if not (version and f"{col_name}:{fid}:{version}" in thumb_cache):
        if await _wait_for_telegram(2.0) is None:
            return web.Response(status=503, headers={"Retry-After": "5", "Cache-Control": "no-store"})

    headers = {
        "Content-Disposition": 'inline; filename="poster.jpg"',
        "Cache-Control": "private, no-store"
    }

    res = await _get_or_fetch_thumb(fid, col_name=col_name, is_retry=is_retry, version=req.query.get("v", ""))
    if res is None:
        return web.Response(status=404)

    return web.Response(body=res, content_type="image/jpeg", headers=headers)


@routes.post("/api/group/upload_thumb")
@_serialize_group_writes
async def api_group_upload_thumb(req):
    await require_admin(req)
    try:
        reader = await req.multipart()
        gid, image_bytes, episode = "", None, None
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "group_id":
                gid = (await part.read()).decode().strip()
            elif part.name == "episode":
                episode = (await part.read()).decode().strip()
            elif part.name == "image":
                image_bytes = await part.read()
        if not gid or not image_bytes:
            return api_error("Missing required assets!")
        group = await groups.find_one({"_id": gid})
        if not group:
            return api_error("Group not found.", 404)
        if episode is not None and (not episode or group_type(group) != "series" or not any(
                row["episode_detected_label"] == episode for row in await _episode_rows(group))):
            return _target_changed_response()

        with io.BytesIO(image_bytes) as buf:
            buf.name = "group_poster.jpg"
            msg = await temp.BOT.send_photo(chat_id=MEDIA_STORAGE_CHANNEL, photo=buf)
        if not msg or not msg.photo:
            return api_error("Telegram Node failed!", 500)
        try:
            new_id = msg.photo.sizes[-1].file_id if getattr(msg.photo, "sizes", None) else msg.photo.file_id
        except Exception:
            new_id = msg.photo.file_id

        revision = uuid.uuid4().hex
        fields = {"thumb_url": f"TG_ID:{new_id}", "thumb_revision": revision}
        cache_key = f"g:{gid}"
        if episode:
            meta = _episode_meta(group, episode)
            meta.update(fields, thumb_fid="")
            fields = {"episode_meta": _with_episode_meta(group, meta)}
            cache_key += f":ep:{episode}"
        fields["updated_at"] = int(time.time())
        result = await groups.update_one(_preview_write_filter(group, True), {"$set": fields})
        if not result.matched_count:
            return _target_changed_response()
        thumb_cache.pop(cache_key, None)
        _remember_upload(cache_key, revision, image_bytes)
        await _group_cleanup()
        return fast_json_response({"success": True})
    except Exception as e:
        logger.error(f"❌ Group thumb upload crash: {e}")
        return api_error(str(e), 500)


@routes.get("/api/group/thumb")
async def api_group_thumb(req):
    await require_admin(req)
    gid = req.query.get("gid", "").strip()
    if not gid:
        return web.Response(status=400)
    revision = req.query.get("v", "")[:100]
    episode = req.query.get("episode", "")
    if episode and label_episode_key(episode) != episode:
        return web.Response(status=400)
    ck = f"g:{gid}" + (f":ep:{episode}" if episode else "") + (f":{revision}" if revision else "")
    img = await _get_or_fetch_group_thumb(gid, ck, episode)
    if not img:
        return web.Response(status=404)
    return web.Response(body=img, content_type="image/jpeg",
                        headers={"Content-Disposition": 'inline; filename="poster.jpg"', "Cache-Control": "private, no-store"})


async def _get_or_fetch_group_thumb(gid, cache_key, episode=""):
    img = thumb_cache.get(cache_key)
    if img is not None:
        return img
    async with _thumbnail_lock(cache_key):
        img = thumb_cache.get(cache_key)
        if img is not None:
            return img
        async with thumb_semaphore:
            g = await groups.find_one({"_id": gid}, {"episode_meta" if episode else "thumb_url": 1})
            if episode:
                g = _episode_meta(g or {}, episode)
            tu = (g or {}).get("thumb_url", "")
            if not tu.startswith("TG_ID:"):
                return None
            try:
                fd = await temp.BOT.download_media(tu.removeprefix("TG_ID:"), in_memory=True)
                img = fd.getvalue() if fd else None
            except Exception as e:
                logger.warning(f"group thumb fetch failed: {e}")
                return None
            if img:
                thumb_cache[cache_key] = img
            return img


@routes.post("/api/upload_thumb")
async def api_upload_thumb(req):
    await require_admin(req)
    try:
        reader = await req.multipart()
        file_id_field, collection_field, image_bytes = None, None, None
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == 'file_id':
                file_id_field = (await part.read()).decode().strip()
            elif part.name == 'collection':
                collection_field = (await part.read()).decode().strip().lower()
            elif part.name == 'image':
                image_bytes = await part.read()

        if not file_id_field or not collection_field or not image_bytes:
            return api_error("Missing required assets!")
        if collection_field not in COLLECTIONS:
            return api_error("Target collection missing!")

        cache_k = f"{collection_field}:{file_id_field}"

        with io.BytesIO(image_bytes) as img_buffer:
            img_buffer.name = "poster.jpg"
            msg = await temp.BOT.send_photo(chat_id=MEDIA_STORAGE_CHANNEL, photo=img_buffer)

        if not msg or not msg.photo:
            return api_error("Telegram Node failed!", 500)

        try:
            new_thumb_id = (
                msg.photo.sizes[-1].file_id
                if hasattr(msg.photo, "sizes") and msg.photo.sizes
                else msg.photo.file_id
            )
        except Exception:
            new_thumb_id = msg.photo.file_id

        db_save_value = f"TG_ID:{new_thumb_id}"
        revision = uuid.uuid4().hex
        result = await COLLECTIONS[collection_field].update_one(
            {"_id": file_id_field},
            {"$set": {"thumb_url": db_save_value, "thumb_revision": revision,
                      "thumb_source": "web", "is_thumb_permanent": True, "thumb_admin_set": True}}
        )
        if not result.matched_count:
            return api_error("File not found in database.", 404)

        try:
            try:
                await propagate_file_fields(
                    file_id_field,
                    set_fields={"thumb_url": db_save_value, "thumb_revision": revision,
                                "thumb_source": "web", "is_thumb_permanent": True, "thumb_admin_set": True},
                    skip_collections=[collection_field], strict=True,
                )
            except Exception:
                logger.exception("Thumbnail saved, but synchronization to another collection failed")
                return fast_json_response({'partial': True, 'error': 'Thumbnail saved in the selected collection, but other copies may not be updated. Check them and upload again to retry.'}, status=500)
            try:
                await groups.update_many({"thumb_fid": file_id_field},
                                         {"$set": {"thumb_revision": revision}})
            except Exception as exc:
                logger.error(f"Thumbnail saved, but group cover revision failed: {exc}")
                return fast_json_response({"partial": True, "error": "Could not refresh the selected group cover. Edit the group to retry."}, status=500)
        finally:
            thumb_cache.pop(cache_k, None)
            _invalidate_file_caches(file_id_field)

        _remember_upload(cache_k, revision, image_bytes)
        if collection_field != "master":
            _remember_upload(f"master:{file_id_field}", revision, image_bytes)
        return fast_json_response({"success": True, "thumb_revision": revision})

    except Exception as e:
        logger.error(f"❌ Upload thumb endpoint crash: {e}")
        return api_error(str(e), 500)
