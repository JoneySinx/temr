import io
import os
import gc
import re
import json
import time
import hmac
import hashlib
import zlib
import uuid
import html as _html
import asyncio
import base64
import logging
from .telegram_auth import verify_telegram_init_data
from collections import OrderedDict, Counter, defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from functools import cache, wraps
from pathlib import Path
from lru import LRU
from aiohttp import web
from temr.media.queue import background_send
from pyrogram.errors import FloodWait
from pymongo import ReturnDocument, UpdateMany
from pymongo.errors import DuplicateKeyError, OperationFailure

from temr.common import temp, get_size, get_duration_str
from temr.media.security import sign_params, STREAM_TTL, verify
from temr.config import (
    BIN_CHANNEL,
    ADMINS,
    is_bot_admin,
    MAX_WEB_RESULTS,
    MAX_THUMB_CACHE,
    MEDIA_STORAGE_CHANNEL,
)
from temr.database.ia_filterdb import (
    COLLECTIONS,
    FILE_COLLECTIONS,
    FILE_PROJECTION,
    GROUP_PROJECTION,
    GROUP_LIBRARY_ORDER,
    actors,
    db as filter_db,
    groups,
    group_seq,
    group_search_cursors,
    _build_regex,
    _strict_text_query,
    build_actor_search_filter,
    build_query_filter,
    build_media_meta,
    delete_single_file,
    doc_resolution_text,
    find_phrase_files,
    get_files_by_ids,
    get_groups_by_ids,
    get_recent_files,
    get_search_results,
    group_tag_gids,
    hide_from_master,
    invalidate_group_tag_cache,
    invalidate_recent,
    is_group_id_query,
    msg_media,
    ordered_search_page,
    permanently_delete_source_file,
    propagate_file_edit,
    propagate_file_fields,
    reconcile_manual_resolution,
    search_groups,
    unpack_new_file_id,
)
from temr.web.utils.media_info import get_media_info, prime_media_info
from temr.shared_work import shared_read, shared_task
from temr.media.probe import probe_telegram_file, should_probe_media
from temr.database.users_chats_db import db
from temr.database import ia_filterdb as library_db
from temr.web.web_assets import (
    get_auth as web_get_auth,
    get_client_ip,
    fast_json,
    fast_json_response,
    DEFAULT_MEDIA_MODE,
)
from temr.web.media_cards import MEDIA_CARD_JS
from temr.web.media_urls import file_thumbnail, group_cover, thumbnail_version
from temr.web.playlist_picker import PLAYLIST_PICKER
from temr.web.brand import BRAND_MARKUP, BRAND_CSS, FAVICON_LINKS
from temr.web.theme import THEME_TOKENS, MINI_SKIN
from temr.web.player_assets import PLAYER_UI
from temr.web.grouping import (
    AUTO_QUALITY_MAX,
    AUTO_SERIES_MAX,
    GROUP_TYPES,
    ambiguous_episode,
    ambiguous_release,
    auto_group_plan,
    duration_seconds,
    assign_episode_labels,
    episode_assignments,
    episode_identity,
    episode_sort_key,
    filename_release_label,
    group_type,
    label_episode_key,
    order_series,
    quality_title_key,
    series_key,
    series_title,
    strip_release_segments,
)

logger = logging.getLogger(__name__)

search_routes = web.RouteTableDef()


MAX_CACHE = MAX_THUMB_CACHE
thumb_semaphore = asyncio.Semaphore(15)
thumb_cache = LRU(MAX_CACHE)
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


# Opt in on larger deployments. A speculative page can trigger many Telegram reads.
_PREFETCH_NEXT_PAGE = os.getenv("PREFETCH_NEXT_PAGE", "false").lower() in (
    "1",
    "true",
    "yes",
)
_prefetch_pending = set()
PREFETCH_CACHE = LRU(40)
TRENDING_CACHE = LRU(40)
TRENDING_CACHE_TTL = 300
_SEARCH_CACHE_EPOCH = 0


def _invalidate_search_caches():
    global _SEARCH_CACHE_EPOCH
    _SEARCH_CACHE_EPOCH += 1
    invalidate_recent()
    PREFETCH_CACHE.clear()
    TRENDING_CACHE.clear()
    _master_pages.clear()
    _GH_CACHE.clear()
    _SIB_CACHE.clear()
    invalidate_group_tag_cache()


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


async def _store_poster(
    target_collection, col_name, fid, existing, thumb_id, img_bytes
):
    fields = {"thumb_url": f"TG_ID:{thumb_id}"}
    try:
        with io.BytesIO(img_bytes) as photo_buf:
            photo_buf.name = f"thumb_{fid}.jpg"
            uploaded = await background_send(
                temp.BOT.send_photo, chat_id=MEDIA_STORAGE_CHANNEL, photo=photo_buf
            )
        fields = library_db.stored_thumbnail_fields(uploaded) or fields
    except Exception:
        logger.warning(
            "Thumbnail re-upload to MEDIA_STORAGE_CHANNEL failed; using extracted thumb_id",
            exc_info=True,
        )
    observed_thumb = (existing or {}).get("thumb_url", {"$exists": False})
    result = await target_collection.update_one(
        {
            "_id": fid,
            "thumb_url": observed_thumb,
            "is_thumb_permanent": {"$ne": True},
            "thumb_source": {"$ne": "web"},
            "thumb_admin_set": {"$ne": True},
        },
        {"$set": fields},
    )
    if not result.matched_count:
        return
    await propagate_file_fields(
        fid,
        set_fields=fields,
        guard={
            "is_thumb_permanent": {"$ne": True},
            "thumb_source": {"$ne": "web"},
            "thumb_admin_set": {"$ne": True},
        },
        skip_collections=[col_name],
    )


def _remember_upload(key, revision, image):
    # Bound memory and only serve JPEG data from the existing JPEG endpoint.
    if (
        len(image) <= 512 * 1024
        and image.startswith(b"\xff\xd8\xff")
        and image.endswith(b"\xff\xd9")
    ):
        thumb_cache[f"{key}:{revision}"] = bytes(image)


_preview_repairs = {}
_preview_worker = asyncio.Semaphore(1)


def _schedule_preview_repair(col, fid, existing, msg, image, cache_key):
    if not existing.get(library_db.RESOLUTION_POLICY_FIELD):
        return False
    if fid in _preview_repairs:
        return True
    if len(_preview_repairs) >= 24:
        return False
    try:
        from temr.telegram.plugins.temp.repair_library_TEMP import repair_web_preview
    except ImportError:
        return False

    async def work():
        try:
            async with _preview_worker:
                changed = await repair_web_preview(
                    temp.BOT, col, fid, existing, msg, image
                )
                if changed and not image:
                    thumb_cache.pop(cache_key, None)
        except Exception:
            logger.warning("Background preview repair interrupted", exc_info=True)
        finally:
            _preview_repairs.pop(fid, None)

    _preview_repairs[fid] = asyncio.create_task(work())
    return True


async def _get_or_fetch_thumb(
    fid, col_name="primary", is_retry=False, version="", *, saved_only=False
):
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
                {
                    library_db.RESOLUTION_POLICY_FIELD: 1,
                    "thumb_url": 1,
                    "thumb_revision": 1,
                    "is_thumb_permanent": 1,
                    "thumb_source": 1,
                    "thumb_admin_set": 1,
                    "duration": 1,
                    "meta": 1,
                    "file_ref": 1,
                    "file_size": 1,
                    "file_name": 1,
                },
            )
            if not existing:
                thumb_cache[cache_key] = "NO_THUMB"
                return None

            indexed_preview = (
                existing.get(library_db.RESOLUTION_POLICY_FIELD)
                and not existing.get("is_thumb_permanent")
                and not existing.get("thumb_admin_set")
                and existing.get("thumb_source") != "web"
            )
            if saved_only and indexed_preview:
                return None  # Only an actual view should start repair.
            if existing and (existing.get("thumb_url") or "").startswith("TG_ID:"):
                saved_thumb_id = existing["thumb_url"].replace("TG_ID:", "")
                try:
                    async with thumb_semaphore:
                        file_data = await temp.BOT.download_media(
                            saved_thumb_id, in_memory=True
                        )
                    if file_data:
                        img_bytes = file_data.getvalue()
                        thumb_cache[cache_key] = img_bytes
                        if indexed_preview:
                            _schedule_preview_repair(
                                target_collection,
                                fid,
                                existing,
                                None,
                                img_bytes,
                                cache_key,
                            )
                        return img_bytes
                except FloodWait:
                    return None
                except Exception:
                    pass
                if (
                    existing.get("is_thumb_permanent")
                    or existing.get("thumb_source") == "web"
                    or existing.get("thumb_admin_set") is True
                ):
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
                        temp.BOT.send_cached_media,
                        chat_id=BIN_CHANNEL,
                        file_id=existing.get("file_ref") or fid,
                    )
                    await db.add_to_delete_queue(BIN_CHANNEL, msg.id, 5)
                    media = (
                        msg_media(msg)
                        or getattr(msg, "video", None)
                        or getattr(msg, "document", None)
                    )
                    thumbs = getattr(media, "thumbs", None) or []
                    thumb_id = library_db.best_thumbnail_id(media) or (
                        thumbs[0].file_id if thumbs else None
                    )
                    img_bytes = None
                    if thumb_id:
                        try:
                            file_data = await temp.BOT.download_media(
                                thumb_id, in_memory=True
                            )
                            if file_data:
                                with file_data:
                                    img_bytes = file_data.getvalue()
                        except FloodWait:
                            raise
                        except Exception:
                            logger.debug(
                                "Preview download failed, trying video fallback",
                                exc_info=True,
                            )
                    if not _schedule_preview_repair(
                        target_collection, fid, existing, msg, img_bytes, cache_key
                    ):
                        await _schedule_thumb_backfill(
                            target_collection, fid, existing, msg
                        )
                        if img_bytes:
                            await _queue_backup(
                                target_collection,
                                col_name,
                                fid,
                                existing,
                                thumb_id,
                                img_bytes,
                            )
                    thumb_cache[cache_key] = img_bytes or "NO_THUMB"
                    return img_bytes or None

                except FloodWait as exc:
                    logger.info(
                        "Thumbnail deferred for Telegram cooldown (%ss)", exc.value
                    )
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
                        temp.BOT,
                        fresh_ref,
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
        guard = library_db.UNVERIFIED_RESOLUTION
        saved = await col.update_one(
            {"_id": fid, "meta": observed_meta, **guard}, {"$set": set_payload}
        )
        if saved.matched_count:
            if "meta.v" in set_payload:
                await propagate_file_fields(
                    fid, set_fields=set_payload, guard=guard, skip_collections=[col]
                )
            else:
                await propagate_file_fields(
                    fid,
                    set_fields=set_payload,
                    guard={
                        **guard,
                        "$or": [{"meta.w": {"$exists": False}}, {"meta.w": 0}],
                    },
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
            dur_saved = await col.update_one(
                {"_id": fid, "duration": {"$in": allowed}}, {"$set": {"duration": pdur}}
            )
            if dur_saved.matched_count:
                await propagate_file_fields(
                    fid, set_fields={"duration": pdur}, skip_collections=[col]
                )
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
            saved = await col.update_one(
                {"_id": fid, "duration": observed}, {"$set": {"duration": duration}}
            )
            if saved.matched_count:
                await propagate_file_fields(
                    fid,
                    set_fields={"duration": duration},
                    guard={
                        "$or": [
                            {"duration": {"$exists": False}},
                            {"duration": 0},
                            {"duration": None},
                        ]
                    },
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
    if existing and existing.get("duration") and (existing.get("meta") or {}).get("w"):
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
                if epoch == _SEARCH_CACHE_EPOCH:
                    await _get_or_fetch_thumb(
                        key[0], col_name=key[1], version=key[2], saved_only=True
                    )
        except Exception:
            logger.debug("Thumbnail prefetch failed", exc_info=True)
        finally:
            _warming.discard(key)

    asyncio.create_task(run())


async def bg_prefetch_worker(tg_id, q, col, mode, prefetch_offset, lim):
    cache_key = (
        library_db._recent_generation,
        tg_id,
        q,
        col,
        mode,
        prefetch_offset,
        lim,
    )
    epoch = _SEARCH_CACHE_EPOCH
    pending = (epoch, cache_key)
    if (
        cache_key in PREFETCH_CACHE
        or pending in _prefetch_pending
        or len(_prefetch_pending) >= 40
    ):
        return
    _prefetch_pending.add(pending)
    try:
        docs, next_off = await _shared_file_page(q, col, prefetch_offset, lim)

        if (
            docs
            and epoch == _SEARCH_CACHE_EPOCH
            and cache_key[0] == library_db._recent_generation
        ):
            PREFETCH_CACHE[cache_key] = (docs, next_off)

            if mode != "none":
                for doc in docs:
                    if (doc.get("thumb_url") or "").startswith("TG_ID:"):
                        _warm_thumbnail(doc, epoch)

    except Exception as e:
        logger.error(f"❌ Prefetch worker execution failed: {e}")
    finally:
        _prefetch_pending.discard(pending)


async def _resolve_role_for_tg(tg_id):
    return (
        "admin"
        if is_bot_admin(tg_id, ADMINS) and tg_id not in temp.BANNED_USERS
        else None
    )


async def get_user_role(req):
    if isinstance(req, web.Request) and "verified_telegram_admin" in req:
        return "admin", req["verified_telegram_admin"]
    init_data = req.headers.get("X-Telegram-Init-Data", "").strip()
    if init_data:
        user = verify_telegram_init_data(init_data)
        if isinstance(user, dict):
            tg_id = user.get("id")
            if tg_id:
                role = await _resolve_role_for_tg(tg_id)
                if role:
                    return role, tg_id
        return None, None

    role, tg_id = await web_get_auth(req)
    return (role, tg_id) if role else (None, None)


def _row_in_collection(row, col):
    copies = row.get("copies")
    if col in ("all", "master"):
        return True
    if copies:
        return col in copies
    return row.get("raw_collection") == col


def _build_results_list(all_m, mode):
    results_list = []
    for d in all_m:
        fid = d.get("file_ref") or d.get("_id")
        db_id = d.get("_id")
        source_collection_name = d.get("source_col", "primary")
        seconds = duration_seconds(d)
        detected_res = doc_resolution_text(d)
        display_res, _ = _quality_description(
            d.get("quality_override"), detected_res, d.get("file_name")
        )

        tg_thumb = "" if mode == "none" else file_thumbnail(d)

        results_list.append(
            {
                "file_id": db_id,
                "name": d.get("file_name", "Unknown File"),
                "episode_hint": episode_identity(d.get("file_name")),
                "size": get_size(d.get("file_size", 0)),
                "duration": get_duration_str(seconds),
                "duration_seconds": seconds,
                "res": display_res,
                "detected_res": detected_res,
                "quality_override": str(d.get("quality_override") or ""),
                "type": (d.get("file_type") or "document").upper(),
                "source": source_collection_name.capitalize(),
                "raw_collection": source_collection_name,
                "copies": list(d.get("copies") or ()) or [source_collection_name],
                "poster": tg_thumb,
                "tg_thumb": tg_thumb,
                "stream_id": fid,
                "watch": f"/setup_stream?file_id={fid}&mode=watch",
                "download": f"/setup_stream?file_id={fid}&mode=download",
                "caption": d.get("caption", ""),
                "gid": str(d.get("group_id") or ""),
                "group_num": str(d.get("group_id") or ""),
                "group_auto_excluded": bool(d.get("group_auto_excluded")),
            }
        )
    return results_list


_RES_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:(?:240|360|480|540|576|720|1080|1440|2160|4320)\s*[pP]|4[kK]|8[kK]|(?i:fhd|qhd|uhd))(?![A-Za-z0-9])"
)
_EXT_TAIL_RE = re.compile(
    r"[\s._\-]*(?<![A-Za-z0-9])(?:mp4|mkv|avi|mov|webm|m4v|ts|wmv|flv|mpg|mpeg)\s*$",
    re.I,
)
_SEP_RE = re.compile(r"[\s|_\-–.,:;()\[\]{}+~!@#$%^&*=/\\'\"`<>?·•]+")
_DIM_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d{3,4})[x×](\d{3,4})(?![A-Za-z0-9])", re.I
)


def _strip_dimensions(name):
    def replace(match):
        w, h = int(match.group(1)), int(match.group(2))
        return " " if 320 <= w <= 7680 and 200 <= h <= 4320 else match.group(0)

    return _DIM_TOKEN_RE.sub(replace, name)


def _group_key(name):
    s = _EXT_TAIL_RE.sub("", str(name or ""))
    s = _strip_dimensions(_RES_TOKEN_RE.sub(" ", s)).lower()
    return _SEP_RE.sub(" ", s).strip()


def _group_title(name):
    s = _EXT_TAIL_RE.sub("", strip_release_segments(name)[0])
    s = _strip_dimensions(_RES_TOKEN_RE.sub(" ", s))
    s = re.sub(r"([|\-–_.])(\s*\1)+", r"\1", s)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"^[\s|\-–_.]+|[\s|\-–_.]+$", "", s)
    return s


def _quality_label(res_text, name=""):
    # Prefer supplied metadata (or an explicit override) to a filename hint.
    value = str(res_text or "")
    m = re.search(r"(?<!\d)(\d{3,5})\s*[x×]\s*(\d{3,5})(?!\d)", value, re.I)
    eh = 0
    if m:
        w, h = int(m.group(1)), int(m.group(2))
        # Use the shorter display axis, allowing for cropped widescreen frames.
        long_edge, short_edge = max(w, h), min(w, h)
        eh = max(short_edge, int(long_edge * 9 / 16))
    else:
        t = _RES_TOKEN_RE.search(value) or _RES_TOKEN_RE.search(str(name or ""))
        if t:
            tok = t.group(0).lower().replace(" ", "")
            eh = {"4k": 2160, "8k": 4320, "uhd": 2160, "fhd": 1080, "qhd": 1440}.get(
                tok
            ) or int(re.sub(r"\D", "", tok) or 0)
    if not eh:
        return "", 0
    for lim, lab in (
        (4000, "8K"),
        (2000, "2160p"),
        (1300, "1440p"),
        (1000, "1080p"),
        (650, "720p"),
        (450, "480p"),
        (330, "360p"),
        (220, "240p"),
    ):
        if eh >= lim:
            return lab, eh
    return f"{eh}p", eh


def _quality_description(override, detected, name):
    override = str(override or "").strip()
    if override:
        _, height = _quality_label(override)
        if not height:
            _, height = _quality_label(detected, name)
        return override, height
    return _quality_label(detected, name)


def _shared_release_label(names):
    labels = [filename_release_label(name) for name in names]
    if len(labels) < 2 or not all(labels):
        return ""
    first = " ".join(labels[0].split())
    if all(
        " ".join(label.split()).casefold() == first.casefold() for label in labels[1:]
    ):
        return first
    return ""


def _automatic_group_name(base, names):
    source = _shared_release_label(names)
    return f"{base} l {source}" if base and source else base


def _display_group_name(group, rows=()):
    base = str((group or {}).get("name") or "")
    if not group or not group.get("auto_created") or group_type(group) != "quality":
        return base
    ids = list(dict.fromkeys(group.get("file_ids") or []))
    snapshots = {
        item.get("id"): str(item.get("name") or "")
        for item in (group.get("files") or [])
        if isinstance(item, dict) and item.get("id")
    }
    for row in rows:
        fid = _row_id(row)
        if fid in ids:
            snapshots[fid] = _row_name(row)
    if len(ids) < 2 or any(not snapshots.get(fid) for fid in ids):
        return base
    names = [snapshots[fid] for fid in ids]
    # Preserve administrator-edited names; only decorate the original auto name.
    if (
        " ".join(base.split()).casefold()
        != " ".join(_group_title(names[0]).split()).casefold()
    ):
        return base
    return _automatic_group_name(base, names)


def _row_id(row):
    return row.get("file_id") or row.get("_id")


def _row_name(row):
    return str(row.get("name") or row.get("file_name") or "")


def _file_auto_keys(name):
    keys = {_group_key(name), quality_title_key(name)}
    if episode_identity(name):
        keys.add(series_key(name))
    return {key for key in keys if key}


def _stored_auto_keys(group):
    keys = set()
    for value in group.get("auto_keys") or []:
        value = str(value or "")
        if value:
            keys.update((value, quality_title_key(value)))
            if episode_identity(value):
                keys.add(series_key(value))
    if keys:
        for item in group.get("files") or []:
            if isinstance(item, dict):
                keys.update(_file_auto_keys(item.get("name") or ""))
    return {key for key in keys if key}


def _next_episode(group, incoming, members):
    # An unedited auto group of E01 encodes can become the series when E02 arrives.
    if (
        group_type(group) != "quality"
        or not group.get("auto_created")
        or group.get("manual_edit")
        or group.get("excluded")
        or group.get("episode_labels")
        or group.get("episode_order")
        or group.get("updated_at") != group.get("created_at")
    ):
        return False
    name = _row_name(incoming)
    key, episode = series_key(name), episode_identity(name)
    ids = group.get("file_ids") or []
    if len(key) < 2 or not episode or len(ids) < 2:
        return False
    names = [_row_name(members.get(fid, {})) for fid in ids]
    previous = episode_identity(names[0])
    return bool(
        previous
        and previous != episode
        and all(episode_identity(n) == previous and series_key(n) == key for n in names)
    )


def _join_compatible(group, incoming, members):
    ids = list(dict.fromkeys(group.get("file_ids") or []))
    if not ids or any(fid not in members for fid in ids):
        return False
    name = _row_name(incoming)
    if (
        ambiguous_episode(name)
        or ambiguous_release(name)
        or any(
            ambiguous_episode(_row_name(members[fid]))
            or ambiguous_release(_row_name(members[fid]))
            for fid in ids
        )
    ):
        return False
    episode = episode_identity(name)
    if group_type(group) == "series":
        key = series_key(name) if episode else ""
        return bool(key) and all(
            episode_identity(_row_name(members[fid]))
            and series_key(_row_name(members[fid])) == key
            for fid in ids
        )
    if episode and _next_episode(group, incoming, members):
        return True
    key, seconds = quality_title_key(name), duration_seconds(incoming)
    return bool(key and seconds) and all(
        quality_title_key(_row_name(members[fid])) == key
        and duration_seconds(members[fid]) == seconds
        and episode_identity(_row_name(members[fid])) == episode
        for fid in ids
    )


async def _manual_map(items, joins=None, blocked=None, strict=False):
    rows = []
    for item in items:
        if isinstance(item, dict):
            row = item
        else:
            row = {"file_id": item[0], "name": item[1]}
        if _row_id(row):
            rows.append(row)
    out = {}
    if not rows:
        return out
    ids = {_row_id(row) for row in rows}
    keys = set().union(*(_file_auto_keys(_row_name(row)) for row in rows))

    def legacy_prefix(key):
        words = key.split()[:12]
        if not words or len(words[0]) < 2:
            return None
        return re.compile(
            "^"
            + re.escape(words[0])
            + r"(?=\s|$)"
            + "".join(r"(?=.*\s" + re.escape(word) + r"(?=\s|$))" for word in words[1:])
        )

    prefixes = {pattern for key in keys if (pattern := legacy_prefix(key))}
    try:
        cond = [{"file_ids": {"$in": list(ids)}}]
        if keys:
            cond.append({"auto_keys": {"$in": list(keys | prefixes)}})
        found = [g async for g in groups.find({"$or": cond})]
        by_key = defaultdict(list)
        for group in found:
            for key in _stored_auto_keys(group):
                by_key[key].append(group)
            for fid in group.get("file_ids") or []:
                if fid in ids:
                    out[fid] = group
        candidates = [row for row in rows if _row_id(row) not in out]
        if not candidates or not by_key:
            return out
        candidate_keys = set().union(
            *(_file_auto_keys(_row_name(row)) for row in candidates)
        )
        relevant = {
            str(group["_id"]): group
            for key in candidate_keys
            for group in by_key.get(key, [])
        }
        if not relevant:
            return out
        member_ids = {
            fid for group in relevant.values() for fid in (group.get("file_ids") or [])
        }
        live, exclusions = await _live_group_files(
            member_ids | {_row_id(row) for row in candidates}
        )
        if blocked is not None:
            blocked.update(exclusions)
        for row in candidates:
            fid = _row_id(row)
            if (
                fid not in live
                or fid in exclusions
                or (blocked is not None and fid in blocked)
            ):
                continue
            matches, seen = [], set()
            for key in _file_auto_keys(_row_name(live[fid])):
                for group in by_key.get(key, []):
                    gid = str(group["_id"])
                    if gid not in seen:
                        seen.add(gid)
                        matches.append(group)
            if any(fid in (group.get("excluded") or []) for group in matches):
                if blocked is not None:
                    blocked.add(fid)
                continue
            matches.sort(
                key=lambda group: (group_type(group) != "series", str(group["_id"]))
            )
            for group in matches:
                if _join_compatible(group, live[fid], live):
                    out[fid] = group
                    if joins is not None:
                        joins.append((str(group["_id"]), fid, _row_name(live[fid])))
                    break
    except Exception as e:
        logger.warning(f"manual group lookup failed: {e}")
        if strict:
            raise
    return out


def _episode_meta(group, key):
    return next(
        (dict(m) for m in group.get("episode_meta") or [] if m.get("key") == key),
        {"key": key},
    )


def _with_episode_meta(group, meta):
    return [m for m in group.get("episode_meta") or [] if m["key"] != meta["key"]] + [
        meta
    ]


def _episode_cards(group):
    # Telegram photo IDs stay server-side.
    return {
        m["key"]: {
            "actors": m.get("actors", []),
            "caption": m.get("caption", ""),
            "thumb_fid": m.get("thumb_fid", ""),
            "custom_thumb": bool(m.get("thumb_url")),
            "revision": m.get("thumb_revision", ""),
        }
        for m in group.get("episode_meta") or []
    }


def group_results(results, manual=None, blocked=None):
    manual = manual or {}
    blocked = set(blocked or ())
    rows, seen = [], set()
    for row in results:
        fid = _row_id(row)
        if row.get("group_auto_excluded") and fid:
            blocked.add(fid)
        if fid and fid in seen:
            continue
        if fid:
            seen.add(fid)
        rows.append(row)

    plans = auto_group_plan(
        [row for row in rows if _row_id(row) not in manual], blocked
    )
    automatic = {}
    for index, plan in enumerate(plans):
        for fid, _ in plan["items"]:
            automatic[fid] = index
    order, buckets = [], {}
    for row in rows:
        fid = _row_id(row)
        if fid in manual:
            key = ("saved", str(manual[fid]["_id"]))
        elif fid in automatic:
            key = ("auto", automatic[fid])
        else:
            order.append(("single", row))
            continue
        if key not in buckets:
            buckets[key] = []
            order.append(("group", key))
        buckets[key].append(row)

    out = []
    for kind, bucket in order:
        if kind == "single":
            out.append(bucket)
            continue
        items = buckets[bucket]
        if len(items) < 2:
            out.extend(
                dict(item, gid="", group_num="", group_type="") for item in items
            )
            continue
        mg = manual.get(_row_id(items[0])) if bucket[0] == "saved" else None
        plan = plans[bucket[1]] if not mg else None
        gid = str(mg["_id"]) if mg else ""
        num = (mg.get("num") or gid) if mg else ""
        gtype = group_type(mg) if mg else plan["kind"]
        quality_labels = _quality_labels(mg)
        variants = []
        for it in items:
            override = str(it.get("quality_override") or "")
            detected = it.get("detected_res") or (it.get("res") if not override else "")
            lab, height = _quality_description(override, detected, it.get("name"))
            custom = quality_labels.get(it["file_id"])
            if custom:
                it = dict(
                    it, quality_custom_label=custom, quality_default=lab, res=custom
                )
                lab = custom
            variants.append(
                (
                    height,
                    dict(
                        it,
                        ql=lab,
                        quality_height=height,
                        gid=gid,
                        group_num=num,
                        group_type=gtype,
                    ),
                )
            )
        if gtype == "series":
            vlist = order_series([d for _, d in variants], mg)
        else:
            variants.sort(key=lambda x: x[0])
            vlist = [d for _, d in variants]
            if mg:
                series_info = {d["file_id"]: d for d in order_series(vlist, mg)}
                for item in vlist:
                    info = series_info[item["file_id"]]
                    for field in (
                        "episode_label",
                        "episode_custom_label",
                        "episode_detected_label",
                        "episode_position",
                    ):
                        item[field] = info.get(field)

        chips, seen = [], {}
        if gtype == "quality":
            for d in vlist:
                lab = d["ql"] or "Unknown"
                if lab in seen:
                    seen[lab]["count"] += 1
                else:
                    seen[lab] = {"label": lab, "count": 1}
                    chips.append(seen[lab])

        choices = vlist if gtype == "series" else list(reversed(vlist))
        rep = choices[0]
        thumb = next((d.get("tg_thumb") for d in choices if d.get("tg_thumb")), "")
        if mg and thumb:
            if mg.get("thumb_url"):
                thumb = group_cover(mg, custom=True)
            elif mg.get("thumb_fid") and mg.get("thumb_col"):
                thumb = group_cover(mg, custom=False)
        if mg:
            title = _html.escape(_display_group_name(mg, vlist))
            key = "m" + gid
        else:
            name = _row_name(items[0])
            raw_title = (
                series_title(name) if gtype == "series" else _group_title(name)
            ) or name
            if gtype == "quality":
                raw_title = _automatic_group_name(
                    raw_title, [_row_name(item) for item in vlist]
                )
            title = _html.escape(raw_title)
            identity = (
                gtype,
                plan["key"],
                plan.get("seconds", 0),
                plan.get("episode", ""),
            )
            key = f"{zlib.crc32(repr(identity).encode('utf-8')):08x}"
        runtimes = [duration_seconds(item) for item in vlist if duration_seconds(item)]
        common_duration = Counter(runtimes).most_common(1)[0][0] if runtimes else 0
        out.append(
            {
                "group": True,
                "group_type": gtype,
                "manual": bool(mg),
                "gid": gid,
                "nkey": "" if mg else plan["key"],
                "num": num,
                "custom_thumb": bool(mg and mg.get("thumb_url")),
                "episode_meta": _episode_cards(mg) if mg and gtype == "series" else {},
                "key": key,
                "title": title,
                "count": len(vlist),
                "episode_count": len(
                    {
                        item.get("episode_detected_label") or ("file", item["file_id"])
                        for item in vlist
                    }
                )
                if gtype == "series"
                else None,
                "type": rep.get("type", "VIDEO"),
                "tg_thumb": thumb,
                "thumb_fid": (mg.get("thumb_fid") or "") if mg else "",
                "actors": list((mg or {}).get("actors") or []),
                "caption": str((mg or {}).get("caption") or ""),
                "duration": get_duration_str(common_duration)
                if gtype == "quality"
                else "",
                "size": rep.get("size", ""),
                "source": rep.get("raw_collection", "primary"),
                "sources": [
                    c
                    for c in ("primary", "cloud", "archive")
                    if any(
                        c in (d.get("copies") or [d.get("raw_collection")])
                        for d in vlist
                    )
                ],
                "chips": chips,
                "variants": vlist,
            }
        )
    return out


async def _fetch_page(q, col, off, lim):
    if not q:
        return await get_recent_files(
            lim, offset=off, collection_type=col, cache_first=True
        )
    docs, nxt, _, _ = await get_search_results(
        q, lim, offset=off, collection_type=col, bypass_count=True
    )
    return docs, nxt


_file_reads = {}


async def _shared_file_page(q, col, off, lim):
    # Auth, presentation and user-specific prefetch state stay with the caller.
    key = (_SEARCH_CACHE_EPOCH, library_db._recent_generation, q.lower(), col, off, lim)
    return await shared_read(_file_reads, key, _fetch_page, q, col, off, lim)


GROUP_RESCAN_SECS = 6 * 3600


async def _mark_files(
    ids,
    gid,
    expected_gid=None,
    suppress_auto=False,
    strict=False,
    only_unassigned=False,
):
    ids = [i for i in ids if i]
    if not ids:
        return
    if gid:
        upd = {"$set": {"group_id": str(gid)}, "$unset": {"group_auto_excluded": ""}}
    else:
        upd = {"$unset": {"group_id": ""}}
        if suppress_auto:
            upd["$set"] = {"group_auto_excluded": True}
    flt = {"_id": {"$in": ids}}
    if expected_gid is not None:
        if suppress_auto:
            flt["$or"] = [
                {"group_id": str(expected_gid)},
                {"group_id": {"$exists": False}},
            ]
        else:
            flt["group_id"] = str(expected_gid)
    elif only_unassigned and gid:
        flt["$or"] = [{"group_id": str(gid)}, {"group_id": {"$exists": False}}]
        flt["group_auto_excluded"] = {"$ne": True}

    async def mark(col):
        try:
            await col.update_many(flt, upd)
        except Exception as e:
            logger.warning(f"mark group_id failed ({col.name}): {e}")
            return col.name

    results = await asyncio.gather(*(mark(col) for col in FILE_COLLECTIONS.values()))
    failures = [name for name in results if name]
    if strict and failures:
        _invalidate_search_caches()
        raise RuntimeError("Could not update group marks in: " + ", ".join(failures))


async def _live_group_files(ids):
    ids = list(dict.fromkeys(i for i in ids if i))
    rows, runtimes, blocked = {}, defaultdict(set), set()

    async def read_collection(col, batch):
        projection = {
            "file_name": 1,
            "duration": 1,
            "duration_seconds": 1,
            "group_auto_excluded": 1,
        }
        return [doc async for doc in col.find({"_id": {"$in": batch}}, projection)]

    for start in range(0, len(ids), 1000):
        batch = ids[start : start + 1000]
        # Read the independent collections concurrently, but merge in their
        # original order so filename precedence and conflict handling stay intact.
        pages = await asyncio.gather(
            *(read_collection(col, batch) for col in FILE_COLLECTIONS.values())
        )
        for docs in pages:
            for doc in docs:
                fid = doc["_id"]
                rows.setdefault(
                    fid, {"_id": fid, "file_name": str(doc.get("file_name") or "")}
                )
                seconds = duration_seconds(doc)
                if seconds:
                    runtimes[fid].add(seconds)
                if doc.get("group_auto_excluded"):
                    blocked.add(fid)
    for fid, row in rows.items():
        values = runtimes[fid]
        row["duration_seconds"] = next(iter(values)) if len(values) == 1 else 0
        row["duration"] = row["duration_seconds"]
    return rows, blocked


async def _persist_joins(joins, strict=False):
    async with _AUTO_GROUP_LOCK:
        return await _persist_joins_locked(joins, strict=strict)


async def _persist_joins_locked(joins, strict=False):
    accepted, blocked = set(), set()
    try:
        by = {}
        for gid, fid, name in joins:
            by.setdefault(str(gid), {})[fid] = name
        fresh, blocked = await _live_group_files(
            {fid for candidates in by.values() for fid in candidates}
        )
        targets = {g["_id"]: g async for g in groups.find({"_id": {"$in": list(by)}})}
        member_meta, _ = await _live_group_files(
            fid for group in targets.values() for fid in group.get("file_ids") or []
        )
        for gid, candidates in by.items():
            group = targets.get(gid)
            if not group:
                continue
            claimed = set()
            async for other in groups.find(
                {"_id": {"$ne": gid}, "file_ids": {"$in": list(candidates)}},
                {"file_ids": 1},
            ):
                claimed.update(other.get("file_ids") or [])
            excluded = set(group.get("excluded") or [])
            blocked.update(fid for fid in candidates if fid in excluded)
            keys = _stored_auto_keys(group)
            items = {
                fid: row
                for fid, row in fresh.items()
                if fid in candidates
                and fid not in blocked
                and fid not in excluded
                and fid not in claimed
                and keys.intersection(_file_auto_keys(_row_name(row)))
                and _join_compatible(group, row, member_meta)
            }
            if not items:
                continue
            ids = list(items)
            flt = {
                "_id": gid,
                "file_ids": group.get("file_ids", []),
                "excluded": {"$nin": ids},
            }
            for field in ("group_type", "auto_keys"):
                flt[field] = group[field] if field in group else {"$exists": False}
            added_keys = set().union(
                *(_file_auto_keys(_row_name(row)) for row in items.values())
            )
            update = {
                "$addToSet": {
                    "file_ids": {"$each": ids},
                    "files": {
                        "$each": [
                            {"id": fid, "name": _row_name(row)}
                            for fid, row in items.items()
                        ]
                    },
                    "auto_keys": {"$each": sorted(added_keys)},
                }
            }
            if any(_next_episode(group, row, member_meta) for row in items.values()):
                flt.update(
                    auto_created=True,
                    manual_edit={"$ne": True},
                    updated_at=group.get("updated_at"),
                )
                first = _row_name(member_meta[group["file_ids"][0]])
                update["$set"] = {
                    "group_type": "series",
                    "name": (series_title(first) or group["name"])[:200],
                    "updated_at": int(time.time()),
                }
            result = await groups.update_one(flt, update)
            if result.matched_count:
                accepted.update((gid, fid) for fid in ids)
                await _mark_files(ids, gid, only_unassigned=True, strict=strict)
                logger.info(f"🗂️ Group #{gid}: {len(ids)} new file(s) added")
        if accepted:
            _invalidate_search_caches()
    except Exception as e:
        logger.warning(f"persist group joins failed: {e}")
        if strict:
            raise
    return accepted, blocked


async def _confirm_joined_members(manual, joins, accepted):
    rejected = {i for gid, i, _ in joins if (gid, i) not in accepted}
    for i in rejected:
        manual.pop(i, None)
    if not rejected:
        return
    try:
        async for g in groups.find({"file_ids": {"$in": list(rejected)}}):
            for i in g.get("file_ids") or []:
                if i in rejected:
                    manual[i] = g
    except Exception as e:
        logger.warning(f"group membership recheck failed: {e}")


async def _mark_scanned(gids):
    try:
        await groups.update_many(
            {"_id": {"$in": list(gids)}}, {"$set": {"scanned_at": int(time.time())}}
        )
    except Exception as e:
        logger.warning(f"mark scanned failed: {e}")


_AUTO_GROUP_LOCK = asyncio.Lock()


def _serialize_group_writes(handler):
    @wraps(handler)
    async def wrapped(req):
        async with _AUTO_GROUP_LOCK:
            resp = await handler(req)
        invalidate_group_tag_cache()
        return resp

    return wrapped


async def _auto_persist(cards, scan=False):
    resolved, blocked, fresh = {}, set(), {}
    stats = {"created": 0, "added": 0}
    async with _AUTO_GROUP_LOCK:
        ids = list(
            dict.fromkeys(
                v["file_id"]
                for card in cards
                for v in card.get("variants", [])
                if v.get("file_id")
            )
        )
        try:
            fresh, blocked = await _live_group_files(ids)
            blocked.update(fid for fid in ids if fid not in fresh)
            joins = []
            resolved = await _manual_map(
                [fresh[fid] for fid in ids if fid in fresh], joins, blocked, strict=True
            )
            if joins:
                accepted, excluded = await _persist_joins_locked(joins, strict=scan)
                blocked.update(excluded)
                stats["added"] = len(accepted)
                await _confirm_joined_members(resolved, joins, accepted)

            for start in range(0, len(ids), 1000):
                async for group in groups.find(
                    {"file_ids": {"$in": ids[start : start + 1000]}}
                ):
                    for fid in group.get("file_ids") or []:
                        if fid in fresh:
                            resolved[fid] = group

            remaining = [
                fresh[fid]
                for fid in ids
                if fid in fresh and fid not in resolved and fid not in blocked
            ]
            for plan in auto_group_plan(remaining, blocked):
                entries = plan["items"]
                member_ids = [fid for fid, _ in entries]
                name = _row_name(entries[0][1])
                title = (
                    series_title(name)
                    if plan["kind"] == "series"
                    else _group_title(name)
                )
                num = await _next_group_num()
                gid, now = str(num), int(time.time())
                keys = set().union(
                    *(_file_auto_keys(_row_name(row)) for _, row in entries)
                )
                group = {
                    "_id": gid,
                    "num": num,
                    "name": (title or name)[:200],
                    "instance_id": uuid.uuid4().hex,
                    "file_ids": member_ids,
                    "files": [
                        {"id": fid, "name": _row_name(row)} for fid, row in entries
                    ],
                    "auto_keys": sorted(keys),
                    "excluded": [],
                    "auto_created": True,
                    "group_type": plan["kind"],
                    "thumb_fid": "",
                    "thumb_col": "",
                    "thumb_url": "",
                    "scanned_at": now,
                    "created_at": now,
                    "updated_at": now,
                }
                if scan:
                    group["scan_created"] = True
                await groups.insert_one(group)
                await _mark_files(member_ids, gid, only_unassigned=True, strict=scan)
                resolved.update({fid: group for fid in member_ids})
                stats["created"] += 1
                logger.info(
                    f"🗂️ Auto {plan['kind']} group #{gid} saved ({len(member_ids)} files)"
                )
            if stats["created"] or stats["added"]:
                _invalidate_search_caches()
        except Exception as e:
            logger.warning(f"auto group persist failed: {e}")
            if scan:
                raise
    return resolved, blocked, fresh, stats


_SIB_CACHE = LRU(256)
_SIB_TTL = 300


async def _siblings(key):
    now = time.time()
    cache_key = (library_db._recent_generation, key)
    cached = _SIB_CACHE.get(cache_key)
    if cached and cached[0] > now:
        return cached[1]
    epoch = _SEARCH_CACHE_EPOCH
    try:
        docs = await asyncio.wait_for(
            find_phrase_files(key, AUTO_SERIES_MAX + 1), timeout=4
        )
    except Exception as e:
        logger.warning(f"siblings lookup failed for '{key}': {e}")
        return None
    docs = [
        doc
        for doc in docs
        if quality_title_key(doc.get("file_name")) == key
        or (
            episode_identity(doc.get("file_name"))
            and series_key(doc.get("file_name")) == key
        )
    ]
    if epoch == _SEARCH_CACHE_EPOCH:
        _SIB_CACHE[cache_key] = (now + _SIB_TTL, docs)
    return docs


async def _expand_groups(
    results_list, manual, mode, joins=None, siblings=True, blocked=None
):
    have = {row.get("file_id") for row in results_list}
    results_list = list(results_list)
    need, seen_groups = [], set()
    for group in list(manual.values()):
        if group["_id"] in seen_groups:
            continue
        seen_groups.add(group["_id"])
        for fid in group.get("file_ids") or []:
            if fid not in have:
                need.append((fid, group))
    if need:
        try:
            docs = await get_files_by_ids([fid for fid, _ in need])
            owner = {fid: group for fid, group in need}
            extra = _build_results_list(docs, mode)
            for row in extra:
                manual[row["file_id"]] = owner[row["file_id"]]
                have.add(row["file_id"])
            results_list += extra
        except Exception as e:
            logger.warning(f"group expand failed: {e}")

    if not siblings:
        return results_list
    try:
        joins = joins if joins is not None else []
        now = time.time()
        targets, key_groups = set(), defaultdict(set)
        for row in results_list:
            fid, name = row.get("file_id"), _row_name(row)
            group = manual.get(fid)
            if group and (
                (group.get("scanned_at") or 0) + GROUP_RESCAN_SECS > now
                or not group.get("auto_keys")
            ):
                continue
            if not group and blocked and fid in blocked:
                continue
            if not episode_identity(name) and not duration_seconds(row):
                continue
            keys = {quality_title_key(name)}
            if episode_identity(name):
                keys.add(series_key(name))
            keys.discard("")
            targets.update(keys)
            if group:
                key_groups[group["_id"]].update(keys)
        keys = sorted(targets)[:40]
        if keys:
            sibling_rows = await asyncio.gather(*[_siblings(key) for key in keys])
            sib_of = dict(zip(keys, sibling_rows))
            candidates = {}
            for docs in sibling_rows:
                for doc in docs or []:
                    fid = doc["_id"]
                    if blocked is not None and doc.get("group_auto_excluded"):
                        blocked.add(fid)
                    if fid not in have:
                        candidates.setdefault(fid, doc)
            if candidates:
                possible_joins = []
                owners = await _manual_map(
                    list(candidates.values()), possible_joins, blocked
                )
                use = []
                for fid, doc in candidates.items():
                    if blocked and fid in blocked:
                        continue
                    owner = owners.get(fid)
                    if owner and owner["_id"] not in seen_groups:
                        continue
                    if owner:
                        manual[fid] = owner
                    use.append(doc)
                used = {doc["_id"] for doc in use}
                joins.extend(join for join in possible_joins if join[1] in used)
                results_list += _build_results_list(use, mode)
            done = [
                gid
                for gid, wanted in key_groups.items()
                if wanted
                and all(key in sib_of and sib_of[key] is not None for key in wanted)
            ]
            if done:
                asyncio.create_task(_mark_scanned(done))
                for group in manual.values():
                    if group["_id"] in done:
                        group["scanned_at"] = int(now)
    except Exception as e:
        logger.warning(f"sibling expand failed: {e}")
    return results_list


async def _annotate_raw_groups(results_list):
    ids = [r.get("file_id") for r in results_list if r.get("file_id")]
    if not ids:
        return results_list
    try:
        owners, wanted = {}, set(ids)
        async for g in groups.find(
            {"file_ids": {"$in": ids}}, {"file_ids": 1, "num": 1, "group_type": 1}
        ):
            if len(set(g.get("file_ids") or [])) < 2:
                continue
            for fid in g.get("file_ids") or []:
                if fid in wanted:
                    owners[fid] = g
        out = []
        for r in results_list:
            g = owners.get(r.get("file_id"))
            gid = str(g["_id"]) if g else ""
            out.append(
                dict(
                    r,
                    gid=gid,
                    group_num=(g.get("num") or gid) if g else "",
                    group_type=group_type(g) if g else "",
                )
            )
        return out
    except Exception as e:
        logger.warning(f"raw group lookup failed: {e}")
        return results_list


async def _refresh_group_rows(rows, blocked, ids):
    ids = {fid for fid in ids if fid}
    if not ids:
        return rows, set()
    try:
        fresh, exclusions = await _live_group_files(ids)
        blocked.update(exclusions)
        updated = [
            dict(
                row,
                name=_row_name(fresh[row["file_id"]]),
                duration_seconds=duration_seconds(fresh[row["file_id"]]),
                duration=get_duration_str(duration_seconds(fresh[row["file_id"]])),
            )
            if row.get("file_id") in fresh
            else row
            for row in rows
        ]
        return updated, set(fresh)
    except Exception as exc:
        logger.warning(f"group metadata lookup failed: {exc}")
        return rows, set()


async def _finalize(results_list, want_group, mode=DEFAULT_MEDIA_MODE, siblings=True):
    if not want_group:
        return await _annotate_raw_groups(results_list)
    anchors = {row.get("file_id") for row in results_list if row.get("file_id")}
    joins = []
    blocked = {
        row.get("file_id") for row in results_list if row.get("group_auto_excluded")
    }
    results_list, checked = await _refresh_group_rows(results_list, blocked, anchors)
    manual = await _manual_map(results_list, joins, blocked)
    results_list = await _expand_groups(
        results_list, manual, mode, joins, siblings, blocked
    )
    added_ids = {row.get("file_id") for row in results_list} - checked
    results_list, _ = await _refresh_group_rows(results_list, blocked, added_ids)
    if joins:
        accepted, excluded = await _persist_joins(joins)
        blocked.update(excluded)
        await _confirm_joined_members(manual, joins, accepted)
    out = group_results(results_list, manual, blocked)
    autos = [row for row in out if row.get("group") and not row.get("manual")]
    if autos:
        saved, newly_blocked, fresh, _ = await _auto_persist(autos)
        manual.update(saved)
        blocked.update(newly_blocked)
        if fresh:
            results_list = [
                dict(
                    row,
                    name=_row_name(fresh[row["file_id"]]),
                    duration_seconds=duration_seconds(fresh[row["file_id"]]),
                    duration=get_duration_str(duration_seconds(fresh[row["file_id"]])),
                )
                if row.get("file_id") in fresh
                else row
                for row in results_list
            ]
        results_list = await _expand_groups(
            results_list, manual, mode, siblings=False, blocked=blocked
        )
        out = group_results(results_list, manual, blocked)
    return [
        row
        for row in out
        if (
            any(v.get("file_id") in anchors for v in row.get("variants", []))
            if row.get("group")
            else row.get("file_id") in anchors
        )
    ]


_GH_CACHE = LRU(64)
_GH_TTL = 60


async def _group_hits(q):
    key = (library_db._recent_generation, q.lower())
    c = _GH_CACHE.get(key)
    now = time.time()
    if c and c[0] > now:
        return c[1]
    epoch = _SEARCH_CACHE_EPOCH
    gs = await search_groups(q)
    if gs is None:
        return None
    gs = list(gs)
    try:
        have = {g["_id"] for g in gs}
        docs, _, _, _ = await get_search_results(
            q,
            600,
            offset=0,
            collection_type="all",
            bypass_count=True,
            grouped_only=True,
        )
        gids = []
        for d in docs:
            gid = d.get("group_id")
            if gid and gid not in have:
                have.add(gid)
                gids.append(gid)
        if gids:
            gs += await get_groups_by_ids(gids)
    except Exception as e:
        logger.warning(f"group hits via member files failed: {e}")
    if epoch == _SEARCH_CACHE_EPOCH:
        _GH_CACHE[key] = (now + _GH_TTL, gs)
    return gs


async def _group_cards(page_groups, mode, *, master_only=False):
    ids = list(
        dict.fromkeys(m for g in page_groups for m in g.get("file_ids", []) if m)
    )
    master = FILE_COLLECTIONS.get("master")
    if master_only and master is not None:
        docs = []
        for start in range(0, len(ids), 1000):
            batch = ids[start : start + 1000]
            docs.extend(
                await master.find(
                    {"_id": {"$in": batch}}, {**FILE_PROJECTION, "sources": 1}
                ).to_list(length=len(batch))
            )
        # Legacy rows may lack source labels. Fetch IDs only, never file metadata.
        legacy = [d["_id"] for d in docs if not d.get("sources")]
        labels = defaultdict(list)
        if legacy:

            async def find_labels(name, col):
                async for hit in col.find({"_id": {"$in": legacy}}, {"_id": 1}):
                    labels[hit["_id"]].append(name)

            await asyncio.gather(
                *(
                    find_labels(n, c)
                    for n, c in FILE_COLLECTIONS.items()
                    if n != "master"
                ),
                return_exceptions=True,
            )
        for d in docs:
            d.update(
                source_col="master", copies=sorted(d.get("sources") or labels[d["_id"]])
            )
        rows = _build_results_list(docs, mode)
    else:
        docs = await get_files_by_ids(ids) if ids else []
        rows = _build_results_list(docs, mode)
        rows, _ = await _refresh_group_rows(rows, set(), set(ids))
    by = {row["file_id"]: row for row in rows}
    cards = []
    for group in page_groups:
        members = list(dict.fromkeys(group.get("file_ids") or []))
        ordered = [by[m] for m in members if m in by]
        manual = {row["file_id"]: group for row in ordered}
        cards.extend(group_results(ordered, manual))
    return cards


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
    return hashlib.sha256(
        json.dumps([q.lower(), col, gf], ensure_ascii=False).encode()
    ).hexdigest()[:20]


def _validate_group_cursor(state, context):
    if (
        not isinstance(state, dict)
        or state.get("v") != 1
        or state.get("ctx") != context
        or not isinstance(state.get("groups"), list)
        or len(state["groups"]) > _GROUP_CURSOR_SEEN_LIMIT
        or not isinstance(state.get("seen"), list)
        or len(state["seen"]) > _GROUP_CURSOR_SEEN_LIMIT
        or any(
            not isinstance(item, str) or len(item) > 256
            for item in state["groups"] + state["seen"]
        )
        or not isinstance(state.get("gp"), int)
        or not 0 <= state["gp"] <= len(state["groups"])
        or not isinstance(state.get("fp"), int)
        or not 0 <= state["fp"] <= 100000000
        or not isinstance(state.get("mp", 0), int)
        or not 0 <= state.get("mp", 0) <= 100000000
    ):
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
    inline = _GROUP_CURSOR_PREFIX + base64.urlsafe_b64encode(
        compressed
    ).decode().rstrip("=")
    if (
        len(inline) <= _GROUP_CURSOR_INLINE_LIMIT
        and len(payload) <= _GROUP_CURSOR_INLINE_RAW_LIMIT
    ):
        return inline
    token = uuid.uuid4().hex
    try:
        await group_search_cursors.insert_one(
            {
                "_id": token,
                "payload": compressed,
                "expires_at": datetime.utcnow() + timedelta(seconds=_GROUP_CURSOR_TTL),
            }
        )
    except Exception as exc:
        logger.warning(f"group pagination snapshot write failed: {exc}")
        raise _GroupCursorStorageError from exc
    return _GROUP_CURSOR_STORED_PREFIX + token


async def _decode_group_cursor(value, context):
    try:
        if value.startswith(_GROUP_CURSOR_PREFIX) and len(value) <= 48000:
            encoded = value[len(_GROUP_CURSOR_PREFIX) :]
            compressed = base64.b64decode(
                encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True
            )
            limit = _GROUP_CURSOR_INLINE_RAW_LIMIT
        elif re.fullmatch(r"g2_[0-9a-f]{32}", value):
            try:
                stored = await group_search_cursors.find_one(
                    {
                        "_id": value[len(_GROUP_CURSOR_STORED_PREFIX) :],
                        "expires_at": {"$gt": datetime.utcnow()},
                    }
                )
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
        if (
            len(payload) > limit
            or decoder.unconsumed_tail
            or decoder.unused_data
            or not decoder.eof
        ):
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


async def _cursor_search_page(
    context, col, offset, lim, mode, gf, initial_groups, raw_fetch
):
    value = str(offset or "0")
    if value.startswith((_GROUP_CURSOR_PREFIX, _GROUP_CURSOR_STORED_PREFIX)):
        state = await _decode_group_cursor(value, context)
    else:
        try:
            legacy_offset = max(0, int(value))
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid group pagination offset.") from exc
        found = await initial_groups()
        found = found or []
        if gf in ("quality", "series"):
            found = [group for group in found if group_type(group) == gf]
        group_ids = list(
            dict.fromkeys(str(group["_id"]) for group in found if group.get("_id"))
        )
        gp = min(legacy_offset, len(group_ids))
        state = {
            "v": 1,
            "ctx": context,
            "groups": group_ids,
            "gp": gp,
            "fp": max(0, legacy_offset - len(group_ids)),
            "seen": ["g:" + gid for gid in group_ids[:gp]],
        }

    seen = set(state["seen"])
    cards = []
    positions = {}

    def save_seen():
        state["seen"] = sorted(seen)

    def eligible(card):
        if col != "all":
            if card.get("group"):
                if not any(
                    _row_in_collection(v, col) for v in card.get("variants", [])
                ):
                    return False
            elif not _row_in_collection(card, col):
                return False
        if gf == "group":
            return bool(card.get("group"))
        if gf in ("quality", "series"):
            return bool(card.get("group")) and card.get("group_type") == gf
        return True

    while state["gp"] < len(state["groups"]) and len(cards) < lim:
        wanted = state["groups"][state["gp"] : state["gp"] + max(1, lim - len(cards))]
        page_groups = await get_groups_by_ids(wanted)
        state["gp"] += len(wanted)
        for card in await _group_cards(page_groups, mode):
            token = _card_cursor_token(card)
            if token not in seen and eligible(card):
                positions[token] = len(cards)
                cards.append(card)
                seen.add(token)
    if state["gp"] < len(state["groups"]):
        save_seen()
        return cards, await _encode_group_cursor(state)

    more = False
    for _ in range(4 if gf == "all" else 12):
        pos = state["fp"]
        docs, nxt = await raw_fetch(pos, max(lim * 2, 16))
        if not docs:
            more = False
            break
        by_id = {}
        for index, doc in enumerate(docs):
            by_id.setdefault(doc.get("_id"), index)
        results = await _finalize(_build_results_list(docs, mode), True, mode)
        for card in results:
            ids = (
                [variant.get("file_id") for variant in card.get("variants", [])]
                if card.get("group")
                else [card.get("file_id")]
            )
            anchor = min((by_id[fid] for fid in ids if fid in by_id), default=None)
            if anchor is None or not eligible(card):
                continue
            token = _card_cursor_token(card)
            if token in seen:
                if card.get("group") and token in positions:
                    cards[positions[token]] = card
                continue
            if len(cards) >= lim:
                state["fp"] = pos + anchor
                save_seen()
                return cards, await _encode_group_cursor(state)
            positions[token] = len(cards)
            cards.append(card)
            seen.add(token)
        state["fp"] = pos + len(docs)
        more = bool(nxt)
        if not more:
            break
    if more:
        save_seen()
        return cards, await _encode_group_cursor(state)
    return cards, ""


async def _grouped_cursor_page(q, col, offset, lim, mode, gf):
    context = _cursor_context(q, col, gf)

    async def initial_groups():
        return await _group_hits(q) if q and col in ("all", "master") else []

    async def raw_fetch(pos, count):
        return await _shared_file_page(q, col, pos, count)

    return await _cursor_search_page(
        context, col, offset, lim, mode, gf, initial_groups, raw_fetch
    )


def _group_filter(value, enabled):
    if not enabled:
        return "all"
    if value == "ungroup":
        return "single"
    return value if value in ("single", "group", "quality", "series") else "all"


async def actor_search_page(
    actor_id, search_query, final_tags, col, offset, limit, mode, gf, want_group=True
):
    col = col if col in ("all", "primary", "cloud", "archive") else "all"
    gf = _group_filter(gf, want_group)
    regex, reg_flt, all_terms = build_actor_search_filter(search_query, final_tags)
    if not reg_flt:
        return [], ""

    async def raw_fetch(pos, count):
        return await _ordered_file_page("", col, pos, count, actor_filter=reg_flt)

    if not want_group or gf == "single":
        docs, nxt = await raw_fetch(max(0, int(offset)), limit)
        return await _finalize(_build_results_list(docs, mode), False), nxt

    context = _cursor_context(
        f"actor:{actor_id}:{'|'.join(t.lower() for t in all_terms)}", col, gf
    )

    async def initial_groups():
        return (
            await groups.find(
                library_db.group_match_filter(regex),
                GROUP_PROJECTION,
            )
            .sort(GROUP_LIBRARY_ORDER)
            .limit(600)
            .to_list(length=600)
        )

    return await _cursor_search_page(
        context, col, offset, limit, mode, gf, initial_groups, raw_fetch
    )


async def _ordered_file_page(q, col, offset, limit, plans=None, *, actor_filter=None):
    names = (col,)
    if col == "all":
        names = (
            ("master",)
            if FILE_COLLECTIONS.get("master") is not None
            else ("primary", "cloud", "archive")
        )
    sources = {
        name: FILE_COLLECTIONS[name]
        for name in names
        if FILE_COLLECTIONS.get(name) is not None
    }
    if not q and actor_filter is None:
        return await get_recent_files(
            limit, offset, col, cache_first=True, ordered_sources=sources
        )
    regex = _build_regex(q) if q else None
    base = (
        (actor_filter, False)
        if actor_filter is not None
        else build_query_filter(q, regex)
    )
    return await ordered_search_page(
        tuple(sources.values()), q, regex, offset, limit, plans=plans, base=base
    )


async def _group_records_query(q, first=None, limit=0):
    async def matches(plan):
        if first is None:
            return await groups.find(plan[0], {"_id": 1}).limit(1).to_list(length=1)
        docs, more = await _group_records_page(q, 0, limit, plan)
        if docs:
            first.append((docs, more))
        return docs

    query, projection, sorting = {}, GROUP_PROJECTION, GROUP_LIBRARY_ORDER
    if q:
        if is_group_id_query(q):
            return {"_id": {"$in": await group_tag_gids(q)}}, projection, sorting
        regex = _build_regex(q)
        tag_ids = await group_tag_gids(q, regex)
        clauses = []
        if regex:
            clauses.append(library_db.group_match_filter(regex))
        if tag_ids:
            clauses.append({"_id": {"$in": tag_ids}})
        if clauses:
            union = clauses[0] if len(clauses) == 1 else {"$or": clauses}
            if await matches((union, projection, sorting)):
                return union, projection, sorting
        strict = _strict_text_query(q)
        text_query = {"$text": {"$search": strict}} if strict else None
        if text_query:
            try:
                plan = (
                    text_query,
                    {**GROUP_PROJECTION, "score": {"$meta": "textScore"}},
                    [("score", {"$meta": "textScore"}), ("_id", -1)],
                )
                if await matches(plan):
                    return plan
            except (OperationFailure, NotImplementedError) as exc:
                if not library_db.text_index_unavailable(exc):
                    raise
        return None, projection, sorting
    return query, projection, sorting


async def _group_records_page(q, offset, limit, plan=None):
    query, projection, sorting = (
        plan if plan is not None else await _group_records_query(q)
    )
    if query is None:
        return [], False
    cursor = groups.find(query, projection).sort(sorting).skip(offset).limit(limit + 1)
    docs = await cursor.to_list(length=limit + 1)
    return docs[:limit], len(docs) > limit


async def _saved_member_ids(ids, q="", plan=None, master_only=False):
    if not ids:
        return set()
    query, _, _ = plan if plan is not None else await _group_records_query(q)
    if query is None:
        return set()
    membership = {"file_ids": {"$in": ids}}
    match = {"$and": [query, membership]} if query else membership
    candidates = [
        g
        async for g in groups.find(match, {"file_ids": 1})
        if len(set(g.get("file_ids") or [])) >= 2
    ]
    all_members = list(
        dict.fromkeys(m for g in candidates for m in (g.get("file_ids") or []))
    )
    # This pass only checks membership, so avoid fetching captions, thumbnails
    # and a second set of copy-presence queries for every member.
    live = set()
    collections = (
        (FILE_COLLECTIONS["master"],) if master_only else FILE_COLLECTIONS.values()
    )
    for start in range(0, len(all_members), 1000):
        missing = set(all_members[start : start + 1000])
        for collection in collections:
            if not missing:
                break
            found = {
                row["_id"]
                async for row in collection.find(
                    {"_id": {"$in": list(missing)}}, {"_id": 1}
                )
            }
            live.update(found)
            missing.difference_update(found)
    return {
        m
        for g in candidates
        if len(set(g.get("file_ids") or []) & live) >= 2
        for m in (g.get("file_ids") or [])
    }


async def _collection_results_page(q, col, offset, limit, mode, groups_only):
    context = _cursor_context(q, col, "records_group" if groups_only else "records_all")
    value = str(offset or "0")
    if value.startswith((_GROUP_CURSOR_PREFIX, _GROUP_CURSOR_STORED_PREFIX)):
        state = await _decode_group_cursor(value, context)
        if (
            state.get("phase") not in ("groups", "files")
            or not isinstance(state.get("gg"), int)
            or not 0 <= state["gg"] <= 100000000
        ):
            raise ValueError("Invalid collection cursor")
    else:
        try:
            legacy_offset = max(0, int(value))
        except (ValueError, TypeError) as exc:
            raise ValueError("Invalid collection offset") from exc
        state = {
            "v": 1,
            "ctx": context,
            "groups": [],
            "gp": 0,
            "fp": 0,
            "seen": [],
            "gg": legacy_offset,
            "phase": "groups",
        }
    cards = []
    group_plan = None
    master_only = (
        col in ("all", "master") and FILE_COLLECTIONS.get("master") is not None
    )
    complete_groups = master_only and state["phase"] == "groups" and not state["gg"]
    file_plans = {}
    initial_files = None
    first = []

    async def get_group_plan():
        nonlocal group_plan
        if group_plan is None:
            capture_first = state["phase"] == "groups" and not state["gg"]
            group_plan = await _group_records_query(
                q, first if capture_first else None, limit
            )
        return group_plan

    if state["phase"] == "groups":
        for _ in range(12):
            wanted = max(limit - len(cards), 1)
            plan = await get_group_plan()
            records, more = (
                first.pop()
                if first
                else await _group_records_page(q, state["gg"], wanted, plan)
            )
            if records:
                # Only overlap reads when even one card per group cannot fill the page.
                render = _group_cards(records, mode, master_only=master_only)
                if (
                    master_only
                    and q
                    and not groups_only
                    and not more
                    and len(records) < wanted
                ):
                    rendered, initial_files = await asyncio.gather(
                        render,
                        _ordered_file_page(q, col, state["fp"], limit, file_plans),
                    )
                else:
                    rendered = await render
                cards.extend(
                    card
                    for card in rendered
                    if card.get("group")
                    and (
                        col == "all"
                        or any(
                            _row_in_collection(v, col) for v in card.get("variants", [])
                        )
                    )
                )
                state["gg"] += len(records)
            if not more:
                state["phase"] = "files"
                break
            if len(cards) >= limit:
                break
        if state["phase"] == "groups":
            return cards, await _encode_group_cursor(state)
        if groups_only:
            return cards, ""
    # Even if the last group filled the page, only offer Next if there is
    # a standalone result. Grow batches when many files are already grouped.
    members = (
        {v["file_id"] for card in cards for v in card["variants"]}
        if complete_groups
        else None
    )
    take = max(1, limit)
    for _ in range(12):
        if initial_files is not None:
            docs, nxt = initial_files
            initial_files = None
        else:
            docs, nxt = await _ordered_file_page(q, col, state["fp"], take, file_plans)
        if not docs:
            return cards, ""
        grouped_ids = (
            members
            if members is not None
            else await _saved_member_ids(
                [doc["_id"] for doc in docs], q, await get_group_plan(), master_only
            )
        )
        for index, doc in enumerate(docs):
            if doc["_id"] in grouped_ids:
                continue
            if len(cards) >= limit:
                state["fp"] += index
                return cards, await _encode_group_cursor(state)
            row = _build_results_list([doc], mode)[0]
            row.update(gid="", group_num="")
            cards.append(row)
        state["fp"] += len(docs)
        if not nxt:
            return cards, ""
        take = min(take * 2, max(limit, 96))
    return cards, await _encode_group_cursor(state)


_MASTER_SEARCH_TTL = 60
_master_pages = LRU(32)
_master_pending = {}


async def _catalog_page(q, col, off, limit, mode, groups_only):
    args = (q, col, off, limit, mode, groups_only)
    cacheable = bool(q) and off == "0" and FILE_COLLECTIONS.get("master") is not None
    # Cache only shared catalog data, never the user's role or the HTTP response.
    key = (
        _SEARCH_CACHE_EPOCH,
        library_db._recent_generation,
        id(groups),
        q.lower(),
        *args[1:],
    )
    cached = _master_pages.get(key) if cacheable else None
    if cached and cached[0] > time.monotonic():
        return cached[1]

    async def build():
        page = await _collection_results_page(*args)
        # The home feed only shares in-flight work. Recent data has its own cache.
        if (
            cacheable
            and key[:2] == (_SEARCH_CACHE_EPOCH, library_db._recent_generation)
            and sum(len(c.get("variants", ())) for c in page[0]) <= 300
        ):
            _master_pages[key] = (time.monotonic() + _MASTER_SEARCH_TTL, page)
        return page

    return await shared_read(_master_pending, key, build)


def _card_fields(row):
    # Do not mutate cards shared by concurrent searches or cached for legacy clients.
    if row.get("group"):
        return dict(row, variants=[_card_fields(item) for item in row["variants"]])
    card = row.copy()
    for field in ("stream_id", "watch", "download", "poster"):
        card.pop(field, None)
    return card


def search_response(req, rows, nxt, role, **metadata):
    """All built-in clients request only the fields they display."""
    fields = req.query.get("fields")
    if fields == "cards":
        rows = [_card_fields(row) for row in rows]
    elif fields == "picker" and not any(row.get("group") for row in rows):
        keys = ("file_id", "name", "size", "source", "res", "duration", "tg_thumb")
        rows = [{key: row[key] for key in keys} for row in rows]
    return fast_json_response(
        {"results": rows, "next_offset": nxt, "is_admin": role == "admin", **metadata}
    )


@search_routes.get("/api/search")
async def api_search(req):
    role, tg_id = await get_user_role(req)
    if not role:
        return web.json_response(
            {"error": "Unauthorized Access!"}, status=403, dumps=fast_json
        )
    if role == "admin" and req.query.get("fresh") == "1":
        _invalidate_search_caches()

    q = req.query.get("q", "").strip()
    off = req.query.get("offset", "0")
    col = req.query.get("col", "all").lower()
    if col not in ("all", "master", "primary", "cloud", "archive"):
        return web.json_response({"error": "Invalid collection."}, status=400)
    mode = (
        "none" if req.query.get("mode", DEFAULT_MEDIA_MODE).lower() == "none" else "tg"
    )
    want_group = req.query.get("group", "") == "1" and col in ("all", "master")
    gf = _group_filter(req.query.get("gf", "all").lower(), want_group)

    if want_group and gf == "single":
        try:
            file_offset = max(0, int(off))
            key = (
                "files",
                _SEARCH_CACHE_EPOCH,
                library_db._recent_generation,
                q.lower(),
                col,
                file_offset,
                MAX_WEB_RESULTS,
            )
            # UnGroup matches files directly, except explicit group numbers.
            plans = {} if is_group_id_query(q) else {"_tags": []}
            docs, nxt = await shared_read(
                _file_reads,
                key,
                _ordered_file_page,
                q,
                col,
                file_offset,
                MAX_WEB_RESULTS,
                plans,
            )
            return search_response(
                req,
                _build_results_list(docs, mode),
                nxt,
                role,
                total=file_offset + len(docs) + bool(nxt),
                is_recent=not q,
            )
        except ValueError:
            return web.json_response(
                {"error": "Invalid file offset. Start the search again."},
                status=400,
                dumps=fast_json,
            )
        except Exception as exc:
            logger.warning(f"ungrouped file search failed: {exc}")
            return web.json_response(
                {"error": "File search is temporarily unavailable."},
                status=503,
                dumps=fast_json,
            )

    if want_group:
        try:
            cards, nxt = (
                await _catalog_page(q, col, off, MAX_WEB_RESULTS, mode, gf == "group")
                if gf in ("all", "group")
                else await _grouped_cursor_page(q, col, off, MAX_WEB_RESULTS, mode, gf)
            )
        except ValueError:
            return web.json_response(
                {
                    "error": "Invalid or expired pagination cursor. Start the search again."
                },
                status=400,
                dumps=fast_json,
            )
        except _GroupCursorLimitError:
            return web.json_response(
                {"error": "Too many results to continue. Please narrow your search."},
                status=400,
                dumps=fast_json,
            )
        except _GroupCursorStorageError:
            return web.json_response(
                {"error": "Pagination is temporarily unavailable. Please try again."},
                status=503,
                dumps=fast_json,
            )
        except Exception as exc:
            logger.warning(f"group search failed: {exc}")
            return web.json_response(
                {"error": "Search is temporarily unavailable."},
                status=503,
                dumps=fast_json,
            )
        return search_response(
            req, cards, nxt, role, total=len(cards) + bool(nxt), is_recent=not q
        )

    try:
        off = max(0, int(off))
    except Exception:
        off = 0

    try:
        rows, nxt = await _raw_results(
            tg_id,
            q,
            col,
            mode,
            off,
            MAX_WEB_RESULTS,
            annotate=req.query.get("fields") != "picker",
        )
    except Exception:
        logger.warning("File search failed", exc_info=True)
        return web.json_response(
            {"error": "File search is temporarily unavailable."}, status=503
        )
    return search_response(
        req, rows, nxt, role, total=off + len(rows) + bool(nxt), is_recent=not q
    )


async def _raw_results(tg_id, q, col, mode, off, lim, *, annotate=True):
    """Keep prefetches per user and share only role-independent card data."""
    epoch, generation = _SEARCH_CACHE_EPOCH, library_db._recent_generation
    trend_key = (generation, col, mode, q.lower(), lim)
    cached = TRENDING_CACHE.get(trend_key) if q and not off else None
    if not q:
        docs, nxt = await _shared_file_page(q, col, off, lim)
        rows = _build_results_list(docs, mode)
    elif cached and cached["expiry"] > time.monotonic():
        rows, nxt = cached["results"], cached["next_offset"]
    else:
        key = (generation, tg_id, q, col, mode, off, lim)
        page = PREFETCH_CACHE.pop(key, None)
        docs, nxt = (
            page if page is not None else await _shared_file_page(q, col, off, lim)
        )
        rows = _build_results_list(docs, mode)
        if (
            not off
            and rows
            and epoch == _SEARCH_CACHE_EPOCH
            and generation == library_db._recent_generation
        ):
            TRENDING_CACHE[trend_key] = {
                "results": rows,
                "next_offset": nxt,
                "expiry": time.monotonic() + TRENDING_CACHE_TTL,
            }
    if q and _PREFETCH_NEXT_PAGE and nxt:
        asyncio.create_task(bg_prefetch_worker(tg_id, q, col, mode, nxt, lim))
    if not annotate:
        return rows, nxt
    annotation_key = (epoch, generation, "groups", q.lower(), col, mode, off, lim)
    return await shared_read(_file_reads, annotation_key, _finalize, rows, False), nxt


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


@search_routes.get("/api/thumb")
async def get_telegram_thumb(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.Response(status=403, headers={"Cache-Control": "no-store"})
    fid = req.query.get("file_id")
    col_name = req.query.get("col", "primary").lower()
    is_retry = req.query.get("retry", "false").lower() == "true"
    if not fid:
        return web.Response(status=400)
    if _thumb_rate_limited(req):
        return web.Response(
            status=429, headers={"Retry-After": "5", "Cache-Control": "no-store"}
        )
    version = req.query.get("v", "")[:100]
    if not (version and f"{col_name}:{fid}:{version}" in thumb_cache):
        if await _wait_for_telegram(2.0) is None:
            return web.Response(
                status=503, headers={"Retry-After": "5", "Cache-Control": "no-store"}
            )

    headers = {
        "Content-Disposition": 'inline; filename="poster.jpg"',
        "Cache-Control": "private, no-store",
    }

    res = await _get_or_fetch_thumb(
        fid, col_name=col_name, is_retry=is_retry, version=req.query.get("v", "")
    )
    if res is None:
        return web.Response(status=404)

    return web.Response(body=res, content_type="image/jpeg", headers=headers)


SWITCH_ITEM_LIMIT = 300
SWITCH_EPISODE_LIMIT = 100
_SWITCH_FIELDS = {
    key: 1
    for key in (
        "file_name",
        "file_size",
        "duration",
        "duration_seconds",
        "meta",
        "quality_override",
        "thumb_url",
        "thumb_revision",
    )
}


def _switch_item(fid, doc, label):
    size = get_size(doc.get("file_size")) if doc.get("file_size") else ""
    detected = doc_resolution_text(doc)
    override = str(doc.get("quality_override") or "")
    quality_key, height = _quality_label(override) if override else ("", 0)
    if not height:
        quality_key, _ = _quality_label(detected, str(doc.get("file_name") or ""))
    return {
        "file_id": fid,
        "name": str(doc.get("file_name") or "Untitled"),
        "label": str(label or ""),
        "quality_key": quality_key,
        "thumb_col": doc.get("source_col") or "master",
        "thumb_revision": thumbnail_version(doc),
        "duration": get_duration_str(duration_seconds(doc)),
        "size": size,
        "res": detected,
    }


def _switch_quality(doc):
    label, height = _quality_description(
        doc.get("quality_override"),
        doc_resolution_text(doc),
        str(doc.get("file_name") or ""),
    )
    return height if height > 0 else 10**9, label


def _series_episodes(rows, member_docs, current_id):
    buckets, order = {}, []
    for row in rows:
        member = row["file_id"]
        doc = member_docs[member]
        detected = row.get("episode_detected_label") or episode_identity(
            str(doc.get("file_name") or "")
        )
        key = f"episode:{detected}" if detected else f"file:{member}"
        if key not in buckets:
            buckets[key] = {"key": key, "label": "", "custom": "", "items": []}
            order.append(key)
        bucket = buckets[key]
        if row.get("episode_custom_label") and not bucket["custom"]:
            bucket["custom"] = str(row["episode_custom_label"])
        if row.get("episode_label") and not bucket["label"]:
            bucket["label"] = str(row["episode_label"])
        height, quality = _switch_quality(doc)
        bucket["items"].append(
            (height, str(doc.get("file_name") or "").lower(), member, quality)
        )

    episodes = []
    for position, key in enumerate(order, 1):
        bucket = buckets[key]
        bucket["items"].sort(key=lambda entry: (entry[0], entry[1]))
        items = [
            _switch_item(member, member_docs[member], quality)
            for _, _, member, quality in bucket["items"]
        ]
        for item in items:
            item["current"] = item["file_id"] == current_id
        episodes.append(
            {
                "key": key,
                "label": bucket["custom"] or bucket["label"] or f"#{position}",
                "current": any(item["current"] for item in items),
                "items": items,
            }
        )

    current_episode = next(
        (episode["key"] for episode in episodes if episode["current"]), ""
    )
    total = len(episodes)
    if total > SWITCH_EPISODE_LIMIT:
        current = next(
            (episode for episode in episodes if episode["key"] == current_episode), None
        )
        episodes = episodes[:SWITCH_EPISODE_LIMIT]
        if current and current["key"] not in {episode["key"] for episode in episodes}:
            episodes[-1] = current
    return episodes, current_episode, total


async def _switches_for(fid, *, admin=False):
    candidates = (
        await groups.find({"file_ids": fid}, GROUP_PROJECTION)
        .limit(2)
        .to_list(length=2)
    )
    if not candidates:
        return None
    group = next((g for g in candidates if group_type(g) == "series"), candidates[0])

    members = list(
        dict.fromkeys(str(member) for member in (group.get("file_ids") or []) if member)
    )
    member_docs = {
        d["_id"]: d
        for d in await get_files_by_ids(
            members, include_copies=False, projection=_SWITCH_FIELDS
        )
    }
    apply_group_quality_labels(group, member_docs)
    live = [member for member in members if member in member_docs]
    if fid not in member_docs or len(live) < 2:
        return None

    gtype = group_type(group)
    group_info = {
        "id": str(group["_id"]),
        "num": str(group.get("num") or group["_id"]),
        "name": _display_group_name(group, member_docs.values()),
        "type": gtype,
        "count": len(live),
    }

    if gtype == "series":
        if admin:
            group_info["episode_meta"] = _episode_cards(group)
        ordered = order_series(
            [
                {
                    "file_id": member,
                    "name": str(member_docs[member].get("file_name") or ""),
                }
                for member in live
            ],
            group,
        )
        episodes, current_episode, total = _series_episodes(ordered, member_docs, fid)
        group_info.update(
            {"episode_count": total, "truncated": total > SWITCH_EPISODE_LIMIT}
        )
        return {
            "group": group_info,
            "episodes": episodes,
            "current_episode": current_episode,
        }

    variants = []
    for member in live:
        member_doc = member_docs[member]
        height, quality = _switch_quality(member_doc)
        variants.append(
            (height, str(member_doc.get("file_name") or "").lower(), member, quality)
        )
    variants.sort(key=lambda row: (row[0], row[1]))
    items = [
        _switch_item(member, member_docs[member], quality)
        for _, _, member, quality in variants
    ]

    truncated = len(items) > SWITCH_ITEM_LIMIT
    if truncated:
        items = items[:SWITCH_ITEM_LIMIT]
        if fid not in {item["file_id"] for item in items}:
            height, quality = _switch_quality(member_docs[fid])
            items[-1] = _switch_item(fid, member_docs[fid], quality)
    for item in items:
        item["current"] = item["file_id"] == fid
    group_info["truncated"] = truncated
    return {"group": group_info, "items": items}


@search_routes.get("/api/file/switches")
async def api_file_switches(req):
    def respond(data, status=200):
        return web.json_response(
            data, status=status, dumps=fast_json, headers={"Cache-Control": "no-store"}
        )

    role, _ = await get_user_role(req)
    if not role:
        return respond({"error": "Unauthorized Web Access!"}, status=403)
    fid = str(req.query.get("file_id") or "").strip()
    if not fid or len(fid) > 200:
        return respond({"error": "Enter a valid file."}, status=400)
    try:
        result = await _switches_for(fid, admin=role == "admin")
    except Exception:
        logger.warning("in-player switch lookup failed", exc_info=True)
        return respond(
            {"error": "Could not load other versions. Please try again."}, status=503
        )
    return respond(result or {"group": None, "items": []})


@search_routes.post("/api/watch/switch")
async def api_watch_switch(req):
    def respond(data, status=200):
        return web.json_response(
            data, status=status, dumps=fast_json, headers={"Cache-Control": "no-store"}
        )

    try:
        data = await req.json()
    except Exception:
        return respond({"error": "Invalid request."}, status=400)
    if not isinstance(data, dict):
        return respond({"error": "Invalid request."}, status=400)
    try:
        mid = int(data.get("mid"))
    except (TypeError, ValueError, OverflowError):
        return respond({"error": "Invalid message id."}, status=400)
    e = data.get("e")
    s = data.get("s")
    target_fid = str(data.get("file_id") or "").strip()
    if not target_fid or len(target_fid) > 200:
        return respond({"error": "Enter a valid file."}, status=400)
    if not verify(mid, e, s):
        return respond({"error": "Watch link expired or invalid."}, status=403)
    try:
        info = await get_media_info(mid)
        raw_fid = getattr(info, "file_id", None) if info else None
        origin_fid = unpack_new_file_id(raw_fid) if raw_fid else None
        if not origin_fid:
            return respond({"error": "Original file not found."}, status=404)
        switches = await _switches_for(origin_fid)
        if not switches:
            return respond(
                {"error": "No versions available for this file."}, status=404
            )
        allowed = {origin_fid}
        for item in switches.get("items") or []:
            if item.get("file_id"):
                allowed.add(item["file_id"])
        for ep in switches.get("episodes") or []:
            for item in ep.get("items") or []:
                if item.get("file_id"):
                    allowed.add(item["file_id"])
        if target_fid not in allowed:
            return respond(
                {"error": "Requested file is not part of this group."}, status=403
            )
        url = await _tunnel_stream(target_fid, "inline")
        return respond({"url": url})
    except Exception:
        logger.warning("watch page switch failed", exc_info=True)
        return respond({"error": "Could not switch version."}, status=503)


def stream_target_path(msg_id: int, mode: str) -> str:
    return f"/{'download' if mode in ('download', 'inline') else 'watch'}/{msg_id}"


async def _wait_for_telegram(timeout: float = 6.0):
    client = getattr(temp, "BOT", None)
    if client is not None:
        return client
    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        await asyncio.sleep(0.25)
        client = getattr(temp, "BOT", None)
        if client is not None:
            return client
    return None


_stream_jobs = {}
_stream_lookups = {}
_recent_inline = LRU(64)


async def _stream_reference(fid):
    # Playback needs no captions, thumbnails or cross-collection copy inventory.
    for name in ("master", "primary", "cloud", "archive"):
        collection = FILE_COLLECTIONS.get(name)
        if collection is None:
            continue
        try:
            row = await collection.find_one({"_id": fid}, {"file_ref": 1})
        except Exception:
            logger.warning("Stream reference lookup failed in %s", name, exc_info=True)
            continue
        if row:
            return row.get("file_ref") or fid
    return fid


async def _prepare_stream(client, fid, count_play):
    msg = await client.send_cached_media(chat_id=BIN_CHANNEL, file_id=fid)
    prime_media_info(msg, warm=True)
    cleanup = db.add_to_delete_queue(BIN_CHANNEL, msg.id, STREAM_TTL)
    if count_play:
        await asyncio.gather(cleanup, db.track_video_play())
    else:
        await cleanup
    return msg


class TelegramConnecting(RuntimeError):
    def __init__(self):
        super().__init__(
            "Telegram client is still connecting. Please retry in a few seconds."
        )


async def _tunnel_stream(fid: str, mode: str, *, resolve: bool = True) -> str:
    client = await _wait_for_telegram()
    if client is None:
        raise TelegramConnecting()
    if not isinstance(fid, str) or not fid:
        raise ValueError("Invalid file identifier")
    if resolve:
        lookup_key = (library_db._recent_generation, fid)
        fid = await shared_read(_stream_lookups, lookup_key, _stream_reference, fid)
    key = (client, BIN_CHANNEL, fid)
    # Reopening a normal inline stream must not extend its original expiry.
    reusable = resolve and mode == "inline"
    if reusable:
        cached = _recent_inline.get(key)
        if cached and cached[0] > time.monotonic():
            await db.track_video_play()
            return cached[1]
    count_play = mode in ("watch", "inline")
    task, owner = shared_task(
        _stream_jobs, key, _prepare_stream, client, fid, count_play
    )
    msg = await asyncio.shield(task)
    if count_play and not owner:
        await db.track_video_play()
    inline = "&inline=1" if mode == "inline" else ""
    url = (
        f"{stream_target_path(msg.id, mode)}?{sign_params(msg.id, STREAM_TTL)}{inline}"
    )
    if reusable:
        _recent_inline[key] = (time.monotonic() + min(120, STREAM_TTL // 2), url)
    return url


@search_routes.get("/setup_stream")
@search_routes.post("/setup_stream")
async def setup_stream(req):
    post = req.method == "POST"
    headers = {"Cache-Control": "no-store"}

    def error(message, status):
        if post:
            return fast_json_response(
                {"error": message}, status=status, headers=headers
            )
        return web.Response(text=message, status=status, headers=headers)

    role, _ = await get_user_role(req)
    if not role:
        return error("Unauthorized Web Access!", 403)
    data = req.query
    if post and req.can_read_body:
        try:
            data = await req.json()
        except (
            ValueError,
            LookupError,
            web.HTTPBadRequest,
            web.HTTPUnsupportedMediaType,
        ):
            return error("Invalid request.", 400)
        if not isinstance(data, dict):
            return error("Invalid request.", 400)
    fid, mode = data.get("file_id"), data.get("mode", "watch")
    if not isinstance(fid, str) or not fid.strip():
        return error("Enter a valid file.", 400)
    if mode not in ("watch", "inline", "download"):
        return error("Invalid playback mode.", 400)
    try:
        url = await _tunnel_stream(fid.strip(), mode)
    except TelegramConnecting as exc:
        headers["Retry-After"] = "5"
        return error(str(exc), 503)
    except Exception as exc:
        logger.warning("Could not prepare stream (%s)", type(exc).__name__)
        return error("Could not prepare stream. Please try again.", 500)
    if post:
        return fast_json_response({"url": url}, headers=headers)
    raise web.HTTPFound(url, headers=headers)


def _invalidate_file_caches(fid):
    for source in FILE_COLLECTIONS:
        thumb_cache.pop(f"{source}:{fid}", None)
    _invalidate_search_caches()


@search_routes.post("/api/delete")
async def api_delete(req):
    role, tg_id = await get_user_role(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    try:
        data = await req.json()
        fid = data.get("file_id")
        scope = str(data.get("scope") or data.get("collection") or "primary").lower()
        if not isinstance(fid, str) or not fid:
            return web.json_response(
                {"error": "Missing file_id!"}, status=400, dumps=fast_json
            )
        cleanup_col = None
        permanent = data.get("permanent", False)
        if not isinstance(permanent, bool):
            return web.json_response(
                {"error": "Invalid delete mode."}, status=400, dumps=fast_json
            )
        if permanent and (
            not data.get("scope") or scope not in ("primary", "cloud", "archive")
        ):
            return web.json_response(
                {"error": "Choose one source collection for permanent delete."},
                status=400,
                dumps=fast_json,
            )
        if permanent:
            success = await permanently_delete_source_file(fid, scope)
            cleanup_col = scope
        elif scope == "all":
            success = await delete_single_file(fid, "master", deleted_by=tg_id)
            cleanup_col = "master"
        elif scope == "master":
            success = await hide_from_master(fid, deleted_by=tg_id)
            if success:
                try:
                    await _group_cleanup(pull_ids=[fid], strict=True)
                except Exception as e:
                    logger.error(
                        f"file hidden from Master but group cleanup failed: {e}"
                    )
                    return web.json_response(
                        {
                            "error": "File was hidden from All catalog, but group metadata could not be updated. Please check the group."
                        },
                        status=500,
                        dumps=fast_json,
                    )
        elif scope in COLLECTIONS:
            success = await delete_single_file(fid, scope, deleted_by=tg_id)
            if scope in FILE_COLLECTIONS:
                cleanup_col = scope
        else:
            return web.json_response(
                {"error": "Invalid target collection!"}, status=400, dumps=fast_json
            )
        if not success:
            # A multi-copy operation may already have recycled some copies.
            # Refresh the views and make the partial outcome explicit.
            _invalidate_file_caches(fid)
            msg = (
                "Permanent delete could not be completed. The selected copy may already be deleted; check the library before retrying. Existing Recycle Bin entries were not deleted."
                if permanent
                else "Could not delete every copy. Some copies may already be in the Recycle Bin; check the library and Recycle Bin before retrying."
                if scope == "all"
                else "Could not move this file to the Recycle Bin. Check the library and Recycle Bin before retrying."
            )
            return web.json_response({"error": msg}, status=409, dumps=fast_json)
        try:
            if cleanup_col:
                await _cleanup_deleted_copy(fid, cleanup_col)
            elif scope not in FILE_COLLECTIONS:
                await _group_cleanup()
        except Exception as e:
            logger.error(f"file deleted but group cleanup failed: {e}")
            return web.json_response(
                {
                    "error": "File was deleted, but group metadata could not be updated. Please check the group."
                },
                status=500,
                dumps=fast_json,
            )
        finally:
            _invalidate_file_caches(fid)
        return web.json_response({"success": success}, dumps=fast_json)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500, dumps=fast_json)


@search_routes.get("/api/file_copies")
async def api_file_copies(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    fid = str(req.query.get("file_id") or "")
    if not fid:
        return web.json_response(
            {"error": "Missing file_id"}, status=400, dumps=fast_json
        )
    copies = []
    for name, col in FILE_COLLECTIONS.items():
        try:
            if await col.find_one({"_id": fid}, {"_id": 1}):
                copies.append(name)
        except Exception:
            continue
    return web.json_response({"copies": copies}, dumps=fast_json)


@search_routes.get("/api/file/editor")
async def api_file_editor(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    fid = req.query.get("file_id", "").strip()
    col = req.query.get("collection", "").lower()
    if not fid or col not in FILE_COLLECTIONS:
        return web.json_response(
            {"error": "Invalid file or collection."}, status=400, dumps=fast_json
        )
    try:
        doc = await FILE_COLLECTIONS[col].find_one({"_id": fid})
        if not doc:
            return web.json_response(
                {"error": "File not found. Refresh and try again."},
                status=404,
                dumps=fast_json,
            )
        owner = await groups.find_one({"file_ids": fid}, {"_id": 1, "num": 1})
        detected = (
            doc_resolution_text(doc) or _quality_label("", doc.get("file_name", ""))[0]
        )
        return web.json_response(
            {
                "group_id": str(owner["_id"]) if owner else "",
                "quality_override": str(doc.get("quality_override") or ""),
                "resolution_status": await library_db.editor_verification_status(
                    doc, col
                ),
                "detected_quality": detected,
            },
            dumps=fast_json,
            headers={"Cache-Control": "no-store"},
        )
    except Exception as e:
        logger.warning(f"file editor lookup failed: {e}")
        return web.json_response(
            {"error": "Could not load file details. Please retry."},
            status=500,
            dumps=fast_json,
        )


@search_routes.post("/api/edit_name")
@_serialize_group_writes
async def api_edit_name(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    try:
        data = await req.json()
        fid = data.get("file_id")
        col = data.get("collection", "primary").lower()

        new_name = data.get("new_name", "").strip()
        add_caption = data.get("add_caption", "").strip()
        target_col = data.get("target_collection", col).lower()
        quality = data.get("quality_override") if "quality_override" in data else None
        if quality is not None and (
            not isinstance(quality, str)
            or len(quality.strip()) > 40
            or any(ord(c) < 32 for c in quality)
        ):
            return web.json_response(
                {"error": "Quality must be a single line of at most 40 characters."},
                status=400,
                dumps=fast_json,
            )

        if not fid or col not in FILE_COLLECTIONS or target_col not in FILE_COLLECTIONS:
            return web.json_response(
                {"error": "Missing structural inputs!"}, status=400, dumps=fast_json
            )

        if "master" in (col, target_col) and col != target_col:
            return web.json_response(
                {
                    "error": "All catalog is auto-managed — move between Primary, Cloud and Archive only."
                },
                status=400,
                dumps=fast_json,
            )

        doc = await COLLECTIONS[col].find_one({"_id": fid})
        if not doc:
            return web.json_response(
                {"error": "File not found in database!"}, status=404, dumps=fast_json
            )

        update_fields = {}
        if new_name:
            update_fields["file_name"] = new_name

        update_fields["caption"] = add_caption
        if quality is not None and quality.strip():
            update_fields["quality_override"] = quality.strip()
        clear_quality = quality is not None and not quality.strip()

        if col != target_col:
            # Insert-only: a destination copy is never overwritten, including a
            # concurrent index operation that wins after the initial read.
            moved_doc = {**doc, **update_fields}
            if clear_quality:
                moved_doc.pop("quality_override", None)
            try:
                await COLLECTIONS[target_col].insert_one(moved_doc)
            except DuplicateKeyError:
                return web.json_response(
                    {
                        "error": "A copy already exists in the destination collection. No files were changed; choose another collection."
                    },
                    status=409,
                    dumps=fast_json,
                )
            except Exception:
                logger.exception(
                    "Destination insert failed or timed out during collection move"
                )
                return web.json_response(
                    {
                        "error": "Move could not be confirmed. Check both collections before retrying; the original was not deleted."
                    },
                    status=500,
                    dumps=fast_json,
                )
            try:
                removed = await COLLECTIONS[col].delete_one(
                    {"_id": fid, "$expr": {"$eq": ["$$ROOT", {"$literal": doc}]}}
                )
            except Exception:
                logger.exception(
                    "Source removal failed or timed out during collection move"
                )
                return web.json_response(
                    {
                        "error": "The destination copy was created, but source removal could not be confirmed. Check both collections before retrying."
                    },
                    status=500,
                    dumps=fast_json,
                )
            if not removed.deleted_count:
                return web.json_response(
                    {
                        "error": "The source changed during the move. The destination copy was kept; check both collections before retrying."
                    },
                    status=409,
                    dumps=fast_json,
                )
            master = FILE_COLLECTIONS.get("master")
            if master is not None:
                try:
                    await master.update_one(
                        {"_id": fid}, {"$addToSet": {"sources": target_col}}
                    )
                    await master.update_one({"_id": fid}, {"$pull": {"sources": col}})
                except Exception:
                    logger.exception(
                        "Master source metadata update failed after collection move"
                    )
                    return web.json_response(
                        {
                            "error": "The file moved, but the All catalog could not be updated. Check the library before retrying."
                        },
                        status=500,
                        dumps=fast_json,
                    )
        else:
            update = {"$set": update_fields}
            if clear_quality:
                update["$unset"] = {"quality_override": ""}
            await COLLECTIONS[col].update_one({"_id": fid}, update)

        await propagate_file_edit(
            fid,
            name=new_name or None,
            caption=add_caption,
            quality=(
                quality.strip() if (quality is not None and quality.strip()) else None
            ),
            clear_quality=clear_quality,
        )

        if new_name:
            await groups.update_many(
                {"files.id": fid},
                {
                    "$set": {
                        "files.$.name": new_name,
                        "scanned_at": 0,
                        "updated_at": int(time.time()),
                    },
                    "$addToSet": {
                        "auto_keys": {"$each": sorted(_file_auto_keys(new_name))}
                    },
                },
            )
        if col != target_col:
            await groups.update_many(
                {"thumb_fid": fid, "thumb_col": col},
                {
                    "$set": {
                        "thumb_col": target_col,
                        "thumb_revision": uuid.uuid4().hex,
                        "updated_at": int(time.time()),
                    }
                },
            )
            thumb_cache.pop(f"{col}:{fid}", None)
            thumb_cache.pop(f"{target_col}:{fid}", None)

        try:
            if quality is not None:
                await reconcile_manual_resolution(fid, clear_quality=clear_quality)
        except Exception:
            logger.exception(
                "File edit saved, but manual resolution status could not be synchronized"
            )
            return web.json_response(
                {
                    "partial": True,
                    "error": "File changes were saved, but failed-list status could not be synchronized. Please retry.",
                },
                status=500,
                dumps=fast_json,
            )
        return web.json_response({"success": True}, dumps=fast_json)
    except Exception as e:
        logger.error(f"Edit/Transfer Error: {e}")
        return web.json_response({"error": str(e)}, status=500, dumps=fast_json)
    finally:
        _invalidate_search_caches()


async def _next_group_num():
    try:
        used = set()
        async for g in groups.find({}, {"num": 1, "_id": 1}):
            n = g.get("num")
            if isinstance(n, int):
                used.add(n)
            s = str(g.get("_id") or "")
            if s.isdigit():
                used.add(int(s))
        n = 1
        while n in used and n < 1000000:
            n += 1
        try:
            await group_seq.update_one({"_id": "seq"}, {"$max": {"n": n}}, upsert=True)
        except Exception:
            pass
        return n
    except Exception as e:
        logger.warning(f"gap-filling group num failed: {e}")
        d = await group_seq.find_one_and_update(
            {"_id": "seq"},
            {"$inc": {"n": 1}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return int(d["n"])


async def _group_cleanup(pull_ids=None, strict=False, dissolve_ids=()):
    try:
        affected = set(dissolve_ids)
        if pull_ids:
            async for group in groups.find({"file_ids": {"$in": pull_ids}}, {"_id": 1}):
                affected.add(str(group["_id"]))
            await groups.update_many(
                {"file_ids": {"$in": pull_ids}},
                {
                    "$pull": {
                        "file_ids": {"$in": pull_ids},
                        "files": {"id": {"$in": pull_ids}},
                        "episode_order": {"$in": pull_ids},
                        "episode_labels": {"id": {"$in": pull_ids}},
                        "quality_labels": {"id": {"$in": pull_ids}},
                    }
                },
            )
            await groups.update_many(
                {"thumb_fid": {"$in": pull_ids}},
                {"$set": {"thumb_fid": "", "thumb_col": ""}},
            )
        for gid in affected:
            group = await groups.find_one({"_id": gid}, {"file_ids": 1})
            if not group:
                continue
            members = group.get("file_ids") or []
            if len(set(members)) >= 2:
                continue
            deleted = await groups.delete_one({"_id": gid, "file_ids": members})
            if deleted.deleted_count:
                await _mark_files(members, "", expected_gid=gid, strict=True)
                thumb_cache.pop(f"g:{gid}", None)
        # Targeted cleanup already removed all affected empty groups above.
        if not dissolve_ids and not pull_ids:
            await groups.delete_many({"file_ids": {"$size": 0}})
    except Exception as e:
        logger.warning(f"group cleanup failed: {e}")
        if strict:
            raise
    finally:
        _invalidate_search_caches()


async def cleanup_bot_delete_results(affected):
    """Reconcile groups for confirmed and partially completed bot deletes."""
    by_id = defaultdict(set)
    for name, fid in affected:
        if name in ("primary", "cloud", "archive", "master") and fid:
            by_id[fid].add(name)
    async with _AUTO_GROUP_LOCK:
        ids = list(by_id)
        for start in range(0, len(ids), 200):
            batch = ids[start : start + 200]
            remaining = {}
            for name, col in FILE_COLLECTIONS.items():
                if name == "master":
                    continue
                async for doc in col.find({"_id": {"$in": batch}}, {"file_name": 1}):
                    remaining.setdefault(doc["_id"], (name, doc))
                    # A partial or uncertain delete may leave this exact copy
                    # live; it must not be treated as a removed thumbnail source.
                    by_id[doc["_id"]].discard(name)
            batch = [fid for fid in batch if by_id[fid]]
            pull = [
                fid for fid in batch if "master" in by_id[fid] or fid not in remaining
            ]
            for fid in batch:
                if fid not in remaining or "master" in by_id[fid]:
                    continue
                source, doc = remaining[fid]
                await groups.update_many(
                    {"files.id": fid},
                    {
                        "$set": {
                            "files.$.name": str(doc.get("file_name") or ""),
                            "updated_at": int(time.time()),
                        }
                    },
                )
                await groups.update_many(
                    {"thumb_fid": fid, "thumb_col": {"$in": list(by_id[fid])}},
                    {"$set": {"thumb_col": source, "updated_at": int(time.time())}},
                )
            await _group_cleanup(pull_ids=pull, strict=True)
            for fid in batch:
                for col in FILE_COLLECTIONS:
                    thumb_cache.pop(f"{col}:{fid}", None)
        _invalidate_search_caches()


async def _cleanup_deleted_copy(fid, deleted_col):
    async with _AUTO_GROUP_LOCK:
        thumb_cache.pop(f"{deleted_col}:{fid}", None)
        remaining, source = None, ""
        for name, col in FILE_COLLECTIONS.items():
            if name == "master":
                continue
            remaining = await col.find_one({"_id": fid}, {"file_name": 1})
            if remaining:
                source = name
                break
        if not remaining:
            await _group_cleanup(pull_ids=[fid], strict=True)
            return
        now = int(time.time())
        await groups.update_many(
            {"files.id": fid},
            {
                "$set": {
                    "files.$.name": str(remaining.get("file_name") or ""),
                    "updated_at": now,
                }
            },
        )
        await groups.update_many(
            {"thumb_fid": fid, "thumb_col": deleted_col},
            {"$set": {"thumb_col": source, "updated_at": now}},
        )
        await _group_cleanup(strict=True)


async def _admin_json(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return None, web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    try:
        data = await req.json()
        if not isinstance(data, dict):
            raise ValueError("Expected an object")
        return data, None
    except Exception:
        return None, web.json_response(
            {"error": "Invalid request body!"}, status=400, dumps=fast_json
        )


def _quality_labels(group):
    return {
        entry["id"]: entry["label"]
        for entry in (group or {}).get("quality_labels") or []
        if isinstance(entry, dict) and entry.get("id") and entry.get("label")
    }


def apply_group_quality_labels(group, docs):
    for member, label in _quality_labels(group).items():
        if member in docs:
            docs[member] = dict(docs[member], quality_override=label)


def _quality_updates(data, members, group=None):
    # Patch only submitted files so a single episode edit preserves other episodes.
    if "quality_labels" not in data:
        return {}
    entries = data["quality_labels"]
    if not isinstance(entries, list):
        raise ValueError("Quality labels must be a list.")
    allowed, seen = set(members), set()
    labels = _quality_labels(group)
    for entry in entries:
        fid = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(fid, str) or fid not in allowed or fid in seen:
            raise ValueError("Choose distinct files from this group.")
        seen.add(fid)
        label = entry.get("label")
        if not isinstance(label, str) or len(label.strip()) > 32:
            raise ValueError("Quality labels must be at most 32 characters.")
        if label.strip():
            labels[fid] = label.strip()
        else:
            labels.pop(fid, None)
    return {
        "quality_labels": [{"id": fid, "label": label} for fid, label in labels.items()]
    }


def _episode_updates(data, members):
    allowed = set(members)
    updates = {}
    if "episode_order" in data:
        order = data["episode_order"]
        if not isinstance(order, list) or any(
            not isinstance(i, str) or i not in allowed for i in order
        ):
            raise ValueError("Episode order must contain only files in the group.")
        if len(order) != len(set(order)):
            raise ValueError("Episode order contains duplicates.")
        ordered_ids = set(order)
        updates["episode_order"] = order + [i for i in members if i not in ordered_ids]
    if "episode_labels" in data:
        labels = data["episode_labels"]
        if not isinstance(labels, list):
            raise ValueError("Episode labels must be a list.")
        clean, seen = [], set()
        for item in labels:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
                or item["id"] not in allowed
                or item["id"] in seen
            ):
                raise ValueError(
                    "Episode labels must refer to distinct files in the group."
                )
            label = item.get("label", "")
            if not isinstance(label, str) or len(label.strip()) > 80:
                raise ValueError("Episode labels must be at most 80 characters.")
            seen.add(item["id"])
            if label.strip():
                clean.append({"id": item["id"], "label": label.strip()})
        updates["episode_labels"] = clean
    return updates


SCAN_STATE = {"running": False}
_SCAN_TASK = None


def start_group_scan():
    global _SCAN_TASK
    if SCAN_STATE.get("running"):
        return None
    SCAN_STATE.update(
        running=True,
        phase="starting",
        scanned=0,
        total=0,
        created=0,
        added=0,
        skipped_big=0,
        skipped_keys=[],
        fixed_marks=0,
        existing_groups=0,
        multi_buckets=0,
        error="",
        started=time.time(),
        finished=0,
    )
    try:
        task = asyncio.create_task(_scan_all_groups())
    except BaseException:
        SCAN_STATE.update(
            running=False,
            phase="error",
            error="Could not start group scan",
            finished=time.time(),
        )
        raise
    _SCAN_TASK = task

    def completed(done):
        global _SCAN_TASK
        if _SCAN_TASK is done:
            _SCAN_TASK = None
            if SCAN_STATE.get("running"):
                SCAN_STATE.update(
                    running=False,
                    phase="cancelled",
                    error="Scan stopped",
                    finished=time.time(),
                )

    task.add_done_callback(completed)
    return task


async def stop_group_scan():
    task = _SCAN_TASK
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def _scan_all_groups():
    st = SCAN_STATE
    st.update(
        running=True,
        phase="Loading saved groups",
        scanned=0,
        total=0,
        created=0,
        added=0,
        skipped_big=0,
        skipped_keys=[],
        fixed_marks=0,
        existing_groups=0,
        multi_buckets=0,
        error="",
        started=time.time(),
        finished=0,
    )
    try:
        existing = [group async for group in groups.find({})]
        st["existing_groups"] = len(existing)
        owner = {
            fid: str(group["_id"])
            for group in existing
            for fid in (group.get("file_ids") or [])
        }
        master_scan = "master" in FILE_COLLECTIONS
        scan_cols = (
            {"master": FILE_COLLECTIONS["master"]} if master_scan else FILE_COLLECTIONS
        )
        for col in scan_cols.values():
            try:
                st["total"] += await col.estimated_document_count()
            except Exception:
                pass

        st["phase"] = "Scanning files"
        canonical, runtimes, locations = {}, defaultdict(set), defaultdict(list)
        excluded_ids, fix_set, fix_unset = set(), defaultdict(list), defaultdict(list)
        projection = {
            "file_name": 1,
            "duration": 1,
            "duration_seconds": 1,
            "group_id": 1,
            "group_auto_excluded": 1,
        }
        for cname, col in scan_cols.items():
            async for doc in col.find({}, projection).batch_size(2000):
                st["scanned"] += 1
                if st["scanned"] % 2000 == 0:
                    await asyncio.sleep(0)
                fid = doc["_id"]
                canonical.setdefault(
                    fid, {"_id": fid, "file_name": str(doc.get("file_name") or "")}
                )
                seconds = duration_seconds(doc)
                if seconds:
                    runtimes[fid].add(seconds)
                if master_scan:
                    if fid not in locations:
                        locations[fid] = list(FILE_COLLECTIONS)
                else:
                    locations[fid].append(cname)
                if doc.get("group_auto_excluded") and fid not in owner:
                    excluded_ids.add(fid)
                observed, actual = doc.get("group_id"), owner.get(fid)
                marks_targets = locations[fid] if master_scan else (cname,)
                if actual and observed != actual:
                    for cn in marks_targets:
                        fix_set[(cn, actual)].append(fid)
                elif not actual and observed:
                    for cn in marks_targets:
                        fix_unset[(cn, observed)].append(fid)
        for fid, row in canonical.items():
            values = runtimes[fid]
            row["duration_seconds"] = next(iter(values)) if len(values) == 1 else 0
            row["duration"] = row["duration_seconds"]

        st["phase"] = "Matching files into groups"
        key_groups = defaultdict(list)
        upgrades = []
        for group in existing:
            keys = _stored_auto_keys(group)
            if group.get("auto_keys"):
                for fid in group.get("file_ids") or []:
                    if fid in canonical:
                        keys.update(_file_auto_keys(_row_name(canonical[fid])))
                new_keys = keys.difference(group.get("auto_keys") or [])
                if new_keys:
                    upgrades.append((group, sorted(new_keys)))
            for key in keys:
                key_groups[key].append(group)
        if upgrades:
            async with _AUTO_GROUP_LOCK:
                for group, keys in upgrades:
                    await groups.update_one(
                        {"_id": group["_id"], "file_ids": group.get("file_ids", [])},
                        {"$addToSet": {"auto_keys": {"$each": keys}}},
                    )
                    await asyncio.sleep(0)

        joins = []
        for fid, row in canonical.items():
            if fid in owner or fid in excluded_ids:
                continue
            matches, seen = [], set()
            for key in _file_auto_keys(_row_name(row)):
                for group in key_groups.get(key, []):
                    gid = str(group["_id"])
                    if gid not in seen:
                        seen.add(gid)
                        matches.append(group)
            if any(fid in (group.get("excluded") or []) for group in matches):
                excluded_ids.add(fid)
                continue
            matches.sort(
                key=lambda group: (group_type(group) != "series", str(group["_id"]))
            )
            for group in matches:
                if _join_compatible(group, row, canonical):
                    joins.append((str(group["_id"]), fid, _row_name(row)))
                    break
        if joins:
            accepted, blocked = await _persist_joins(joins, strict=True)
            excluded_ids.update(blocked)
            st["added"] += len(accepted)
            for gid, fid in accepted:
                owner[fid] = gid
                for cname in locations[fid]:
                    fix_set[(cname, gid)].append(fid)
            if accepted:
                await _mark_scanned({gid for gid, _ in accepted})

        available = [
            row
            for fid, row in canonical.items()
            if fid not in owner and fid not in excluded_ids
        ]
        plans = auto_group_plan(available, excluded_ids)
        st["multi_buckets"] = len(plans)
        series_ids = {
            fid
            for plan in plans
            if plan["kind"] == "series"
            for fid, _ in plan["items"]
        }
        series_counts, quality_counts = defaultdict(list), defaultdict(list)
        for row in available:
            name, fid = _row_name(row), row["_id"]
            if episode_identity(name) and series_key(name):
                series_counts[series_key(name)].append(row)
            if (
                fid not in series_ids
                and quality_title_key(name)
                and duration_seconds(row)
            ):
                quality_counts[
                    (
                        quality_title_key(name),
                        duration_seconds(row),
                        episode_identity(name),
                    )
                ].append(row)
        for key, rows in series_counts.items():
            if (
                len(rows) > AUTO_SERIES_MAX
                and len({episode_identity(_row_name(row)) for row in rows}) >= 2
            ):
                st["skipped_big"] += 1
                if len(st["skipped_keys"]) < 20:
                    st["skipped_keys"].append(f"{key} ({len(rows)} files)")
        for (key, _, _), rows in quality_counts.items():
            if len(rows) > AUTO_QUALITY_MAX:
                st["skipped_big"] += 1
                if len(st["skipped_keys"]) < 20:
                    st["skipped_keys"].append(f"{key} ({len(rows)} files)")

        st["phase"] = "Saving groups"
        batch, batch_size = [], 0

        async def save_batch(cards):
            resolved, _, _, stats = await _auto_persist(cards, scan=True)
            st["created"] += stats["created"]
            st["added"] += stats["added"]
            for fid, group in resolved.items():
                gid = str(group["_id"])
                for cname in locations.get(fid, []):
                    fix_set[(cname, gid)].append(fid)

        for plan in plans:
            card = {"variants": [{"file_id": fid} for fid, _ in plan["items"]]}
            if batch and batch_size + len(card["variants"]) > 1500:
                await save_batch(batch)
                batch, batch_size = [], 0
                await asyncio.sleep(0)
            batch.append(card)
            batch_size += len(card["variants"])
        if batch:
            await save_batch(batch)

        st["phase"] = "Updating group IDs for files"
        async with _AUTO_GROUP_LOCK:
            live_members = {}
            gids = list({gid for _, gid in fix_set})
            for start in range(0, len(gids), 1000):
                async for group in groups.find(
                    {"_id": {"$in": gids[start : start + 1000]}}, {"file_ids": 1}
                ):
                    live_members[str(group["_id"])] = set(group.get("file_ids") or [])
            per_col = defaultdict(list)
            for (cname, gid), ids in fix_set.items():
                current = live_members.get(gid, set())
                ids = list({fid for fid in ids if fid in current})
                for start in range(0, len(ids), 1000):
                    per_col[cname].append(
                        UpdateMany(
                            {
                                "_id": {"$in": ids[start : start + 1000]},
                                "group_auto_excluded": {"$ne": True},
                            },
                            {"$set": {"group_id": gid}},
                        )
                    )
            for cname, ops in per_col.items():
                for start in range(0, len(ops), 500):
                    await FILE_COLLECTIONS[cname].bulk_write(
                        ops[start : start + 500], ordered=False
                    )
                    await asyncio.sleep(0)

            stale_ids = {fid for ids in fix_unset.values() for fid in ids}
            still_owned = set()
            stale_list = list(stale_ids)
            for start in range(0, len(stale_list), 1000):
                async for group in groups.find(
                    {"file_ids": {"$in": stale_list[start : start + 1000]}},
                    {"file_ids": 1},
                ):
                    still_owned.update(
                        fid for fid in (group.get("file_ids") or []) if fid in stale_ids
                    )
            for (cname, observed), ids in fix_unset.items():
                ids = [fid for fid in ids if fid not in still_owned]
                ops = [
                    UpdateMany(
                        {
                            "_id": {"$in": ids[start : start + 1000]},
                            "group_id": observed,
                        },
                        {"$unset": {"group_id": ""}},
                    )
                    for start in range(0, len(ids), 1000)
                ]
                for start in range(0, len(ops), 500):
                    await FILE_COLLECTIONS[cname].bulk_write(
                        ops[start : start + 500], ordered=False
                    )
            st["fixed_marks"] = sum(len(set(ids)) for ids in fix_set.values()) + sum(
                len(ids) for ids in fix_unset.values()
            )

        st["phase"] = "complete"
    except asyncio.CancelledError:
        st["error"] = "Scan stopped"
        st["phase"] = "cancelled"
        raise
    except Exception as exc:
        logger.error(f"group scan failed: {exc}")
        st["error"] = str(exc)
        st["phase"] = "error"
    finally:
        _invalidate_search_caches()
        st["running"] = False
        st["finished"] = time.time()
        logger.info(
            f"🗂️ Group scan done: scanned={st.get('scanned')}/{st.get('total')} "
            f"existing_groups={st.get('existing_groups')} buckets={st.get('multi_buckets')} "
            f"created={st.get('created')} added={st.get('added')} fixed_marks={st.get('fixed_marks')} "
            f"skipped_big={st.get('skipped_big')} err={st.get('error')}"
        )
        if st.get("skipped_keys"):
            logger.info("🗂️ Skipped large buckets: " + " | ".join(st["skipped_keys"]))


@search_routes.post("/api/group/scan_all")
async def api_group_scan_all(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    if not start_group_scan():
        return web.json_response({"started": False, "running": True}, dumps=fast_json)
    return web.json_response({"started": True}, dumps=fast_json)


@search_routes.get("/api/group/scan_status")
async def api_group_scan_status(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    return web.json_response({k: v for k, v in SCAN_STATE.items()}, dumps=fast_json)


@search_routes.get("/api/group/list")
async def api_group_list(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    q = req.query.get("q", "").strip().lstrip("#").strip()
    exact = await groups.find_one({"_id": q}) if q.isdigit() else None
    if not q:
        flt = {}
    elif q.isdigit():
        flt = {"_id": {"$ne": q}, "name": {"$regex": re.escape(q), "$options": "i"}}
    else:
        flt = {"name": {"$regex": re.escape(q), "$options": "i"}}

    def summary(g):
        return {
            "id": str(g["_id"]),
            "num": g.get("num", ""),
            "name": _display_group_name(g),
            "group_type": group_type(g),
            "count": len(g.get("file_ids", [])),
        }

    out = [summary(exact)] if exact else []
    async for g in groups.find(flt).sort("updated_at", -1).limit(25 - len(out)):
        out.append(summary(g))
    return web.json_response({"groups": out}, dumps=fast_json)


def _group_preview_signature(group):
    def pairs(key, value_key):
        return [
            [str(item.get("id") or ""), str(item.get(value_key) or "")]
            for item in (group.get(key) or [])
            if isinstance(item, dict)
        ]

    visible = {
        "id": str(group["_id"]),
        "num": str(group.get("num") or group["_id"]),
        "name": str(group.get("name") or ""),
        "type": group_type(group),
        "instance_id": str(group.get("instance_id") or ""),
        "file_ids": [str(fid) for fid in (group.get("file_ids") or [])],
        "files": pairs("files", "name"),
        "episode_keys": pairs("files", "episode_key"),
        "episode_order": [str(fid) for fid in (group.get("episode_order") or [])],
        "episode_labels": pairs("episode_labels", "label"),
        "quality_labels": pairs("quality_labels", "label"),
        "thumb_url": str(group.get("thumb_url") or ""),
        "thumb_fid": str(group.get("thumb_fid") or ""),
        "thumb_col": str(group.get("thumb_col") or ""),
        "thumb_revision": str(group.get("thumb_revision") or ""),
        "created_at": str(group.get("created_at") or ""),
    }
    return hashlib.sha256(fast_json(visible).encode("utf-8")).hexdigest()


def _target_changed_response():
    return web.json_response(
        {
            "error": "Target group changed. Please review it again.",
            "code": "target_changed",
        },
        status=409,
        dumps=fast_json,
    )


def _check_group_preview(data, group):
    if "expected_target" not in data:
        return None
    expected = data["expected_target"]
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        return web.json_response(
            {"error": "Invalid target preview. Please look up the group again."},
            status=400,
            dumps=fast_json,
        )
    if not hmac.compare_digest(expected, _group_preview_signature(group)):
        return _target_changed_response()
    return None


def _preview_write_filter(group, require_preview):
    flt = {"_id": group["_id"]}
    if require_preview:
        for key in (
            "num",
            "name",
            "group_type",
            "instance_id",
            "file_ids",
            "files",
            "episode_order",
            "episode_labels",
            "quality_labels",
            "episode_meta",
            "thumb_url",
            "thumb_fid",
            "thumb_col",
            "thumb_revision",
            "created_at",
        ):
            flt[key] = {"$eq": group[key]} if key in group else {"$exists": False}
    return flt


async def _episode_rows(group):
    names = {
        entry["id"]: entry.get("name")
        for entry in group.get("files") or []
        if isinstance(entry, dict) and entry.get("id")
    }
    ids = group.get("file_ids") or []
    missing = [fid for fid in ids if not names.get(fid)]
    if missing:
        names.update(
            {d["_id"]: d.get("file_name") for d in await get_files_by_ids(missing)}
        )
    return order_series(
        [{"file_id": fid, "name": names.get(fid)} for fid in ids], group
    )


async def _episode_choices(group):
    rows = await _episode_rows(group)
    choices = {}
    for row in rows:
        key = row["episode_detected_label"]
        if not key:
            continue
        option = choices.setdefault(key, {"key": key, "label": key, "count": 0})
        option["count"] += 1
        if row["episode_custom_label"] and option["label"] == key:
            option["label"] = row["episode_custom_label"]
    return list(choices.values())


@search_routes.get("/api/group/preview")
async def api_group_preview(req):
    def respond(data, status=200):
        return web.json_response(
            data, status=status, dumps=fast_json, headers={"Cache-Control": "no-store"}
        )

    role, _ = await get_user_role(req)
    if role != "admin":
        return respond({"error": "Core Admin Authorization Required!"}, status=403)
    gid = req.query.get("id", "").strip()
    if gid.startswith("#"):
        gid = gid[1:].strip()
    if not re.fullmatch(r"[0-9]{1,64}", gid):
        return respond({"error": "Enter a valid group number."}, status=400)
    try:
        g = await groups.find_one({"_id": gid})
        if not g:
            return respond({"error": f"Group #{gid} was not found."}, status=404)

        members = list(g.get("file_ids") or [])
        member_set = set(members)
        ordered = (
            [fid for fid in (g.get("episode_order") or []) if fid in member_set]
            if group_type(g) == "series"
            else []
        )
        ordered = list(dict.fromkeys(ordered + members))
        sample = ordered[:5]
        docs = await library_db.lookup_file_documents(
            sample,
            FILE_COLLECTIONS,
            {
                "file_name": 1,
                "meta": 1,
                "quality_override": 1,
                "thumb_url": 1,
                "thumb_revision": 1,
            },
        )

        labels = {
            item.get("id"): str(item.get("label") or "")
            for item in (g.get("episode_labels") or [])
            if isinstance(item, dict) and item.get("id")
        }
        quality_labels = _quality_labels(g)
        preview_members = []
        for fid in sample:
            doc = docs.get(fid, {})
            source = doc.get("source_col", "")
            name = str(doc.get("file_name") or "")
            label = (
                labels.get(fid, "")
                if group_type(g) == "series"
                else quality_labels.get(fid)
                or _quality_description(
                    doc.get("quality_override"), doc_resolution_text(doc), name
                )[0]
            )
            preview_members.append(
                {
                    "name": name or "File unavailable",
                    "label": label,
                    "source": source,
                    "available": bool(doc),
                }
            )

        cover, cover_label = "", ""
        custom = str(g.get("thumb_url") or "").startswith("TG_ID:")
        if custom or (
            g.get("thumb_fid") in member_set and g.get("thumb_col") in FILE_COLLECTIONS
        ):
            cover = group_cover(g, custom=custom)
            cover_label = "Group cover"
        else:
            for fid in sample:
                if fid in docs:
                    cover = file_thumbnail(docs[fid])
                    cover_label = "Sample file"
                    break
        result = {
            "id": gid,
            "num": g.get("num") or gid,
            "name": _display_group_name(g),
            "group_type": group_type(g),
            "count": len(members),
            "files": preview_members,
            "more": max(0, len(members) - len(sample)),
            "cover": cover,
            "cover_label": cover_label,
            "signature": _group_preview_signature(g),
        }
        if group_type(g) == "series":
            result["episodes"] = await _episode_choices(g)
        return respond({"group": result})
    except Exception as exc:
        logger.warning(f"group preview failed: {exc}")
        return respond(
            {"error": "Could not load group information. Please try again."}, status=503
        )


def _clean_group_tags(data):
    a = c = None
    if "actors" in data:
        raw_list = data.get("actors")
        if not isinstance(raw_list, list):
            raise ValueError("Actors list must be a list of names.")
        a = list(
            dict.fromkeys(
                str(x).strip()[:120] for x in raw_list if str(x or "").strip()
            )
        )[:50]
    if "caption" in data:
        c = str(data.get("caption") or "").strip()[:500]
    return a, c


async def _check_episode_add(target, items, episode):
    if (
        not target
        or group_type(target) != "series"
        or not isinstance(episode, dict)
        or len(items) != 1
    ):
        return "Select one file and a saved series."
    fid, name = items[0]
    members = target.get("file_ids") or []
    if fid not in members and len(members) >= AUTO_SERIES_MAX:
        return "Series is full."
    key = episode.get("key")
    exists = any(option["key"] == key for option in await _episode_choices(target))
    if episode.get("create") is True:
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"(?:S[0-9]{2})?E(?:[0-9]{2}|[1-9][0-9]{2})", key)
            or key.endswith("E00")
        ):
            return "Enter a valid episode number (1–999)."
        if exists:
            return "Episode already exists. Select it from the list."
    elif not exists:
        return "Episode changed. Refresh the series."
    if ambiguous_episode(name):
        return "A multi-episode file cannot be assigned to a single episode."
    if (
        fid in members
        and (episode_assignments(target).get(fid) or episode_identity(name)) == key
    ):
        return "File is already in this episode."
    return None


def _group_cover_fields(data, members):
    fields = {}
    if "thumb_file_id" in data:
        fid = str(data.get("thumb_file_id") or "").strip()
        col = str(data.get("thumb_col") or "").strip().lower()
        if fid and (col not in FILE_COLLECTIONS or fid not in members):
            raise ValueError(
                "Thumbnail must be a file in this group and in a file collection."
            )
        fields.update(thumb_fid=fid, thumb_col=col if fid else "")
    if data.get("clear_custom"):
        fields["thumb_url"] = ""
    if fields:
        fields["thumb_revision"] = uuid.uuid4().hex
    return fields


@search_routes.post("/api/group/save")
@_serialize_group_writes
async def api_group_save(req):
    data, err = await _admin_json(req)
    if err:
        return err
    try:
        supplied = data.get("items", [])
        if not isinstance(supplied, list) or any(
            not isinstance(x, dict) for x in supplied
        ):
            return web.json_response(
                {"error": "Invalid file selection."}, status=400, dumps=fast_json
            )
        file_ids = list(
            dict.fromkeys(
                str(x.get("id") or "").strip() for x in supplied if x.get("id")
            )
        )
        gid = str(data.get("group_id") or "").strip()
        name = str(data.get("name") or "").strip()[:200]
        requested_type = data.get("group_type", "quality")
        if not isinstance(requested_type, str) or requested_type not in GROUP_TYPES:
            return web.json_response(
                {"error": "Choose quality or series."}, status=400, dumps=fast_json
            )
        if not file_ids:
            return web.json_response(
                {"error": "Select a file."}, status=400, dumps=fast_json
            )

        target = await groups.find_one({"_id": gid}) if gid else None
        if gid and not target:
            return web.json_response(
                {"error": "Group not found."}, status=404, dumps=fast_json
            )
        if target:
            preview_error = _check_group_preview(data, target)
            if preview_error is not None:
                return preview_error
        if not gid and not name:
            return web.json_response(
                {"error": "Enter a group name."}, status=400, dumps=fast_json
            )
        if not gid and len(file_ids) < 2:
            return web.json_response(
                {"error": "A group needs at least 2 distinct files."},
                status=400,
                dumps=fast_json,
            )
        try:
            clean_actors, clean_caption = _clean_group_tags(data)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400, dumps=fast_json)
        docs = await get_files_by_ids(file_ids)
        by_id = {d["_id"]: d for d in docs}
        if any(fid not in by_id for fid in file_ids):
            return web.json_response(
                {
                    "error": "Some selected files no longer exist. Refresh and try again."
                },
                status=400,
                dumps=fast_json,
            )
        items = [(fid, str(by_id[fid].get("file_name") or "")) for fid in file_ids]
        episode = data.get("episode")
        if "episode" in data:
            problem = await _check_episode_add(target, items, episode)
            if problem:
                return web.json_response(
                    {"error": problem}, status=409, dumps=fast_json
                )
        auto_keys = sorted(set().union(*(_file_auto_keys(name) for _, name in items)))
        try:
            cover = _group_cover_fields(
                data, set(file_ids).union((target or {}).get("file_ids") or [])
            )
            episode_data = _episode_updates(data, file_ids) if not target else {}
            if not target:
                episode_data.update(_quality_updates(data, file_ids))
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400, dumps=fast_json)
        now = int(time.time())

        if target:
            saved_type = group_type(target)
            num, name = target.get("num") or gid, target.get("name", "")
            fresh = [
                (i, n) for i, n in items if i not in (target.get("file_ids") or [])
            ]
            add = {"file_ids": {"$each": file_ids}}
            if fresh:
                add["files"] = {"$each": [{"id": i, "name": n} for i, n in fresh]}
            if auto_keys:
                add["auto_keys"] = {"$each": auto_keys}
            changes = {"updated_at": now, "scanned_at": 0, "manual_edit": True, **cover}
            if episode and episode.get("create") and target.get("episode_order"):
                # Insert a missing episode without reordering the admin's other entries.
                rank = episode_sort_key(episode["key"])

                ordered = [
                    r
                    for r in await _episode_rows(target)
                    if r["file_id"] != file_ids[0]
                ]
                pos = next(
                    (
                        i
                        for i, r in enumerate(ordered)
                        if r["episode_detected_label"]
                        and episode_sort_key(r["episode_detected_label"]) > rank
                    ),
                    len(ordered),
                )
                changes["episode_order"] = [r["file_id"] for r in ordered]
                changes["episode_order"].insert(pos, file_ids[0])
            if episode and not fresh:
                fid, filename = items[0]
                files = [
                    entry
                    for entry in target.get("files") or []
                    if entry.get("id") != fid
                ]
                files.append(
                    {"id": fid, "name": filename, "episode_key": episode["key"]}
                )
                result = await groups.update_one(
                    _preview_write_filter(target, True),
                    {
                        "$set": {**changes, "files": files},
                        "$pull": {"episode_labels": {"id": fid}},
                    },
                )
                if not result.matched_count:
                    return _target_changed_response()
                _invalidate_search_caches()
                return web.json_response(
                    {
                        "success": True,
                        "group_id": gid,
                        "num": num,
                        "group_name": name,
                        "group_type": saved_type,
                    },
                    dumps=fast_json,
                )
            if episode:
                add["files"]["$each"][0]["episode_key"] = episode["key"]
            result = await groups.update_one(
                _preview_write_filter(
                    target, bool(episode) or "expected_target" in data
                ),
                {
                    "$addToSet": add,
                    "$set": changes,
                    "$pull": {"excluded": {"$in": file_ids}},
                },
            )
            if not result.matched_count:
                return _target_changed_response()
        else:
            num = await _next_group_num()
            gid = str(num)
            saved_type = requested_type
            members = [{"id": i, "name": n} for i, n in items]
            if saved_type == "series" and episode_data.get("episode_labels"):
                members = assign_episode_labels(
                    {"file_ids": file_ids, "files": members},
                    episode_data["episode_labels"],
                )
            await groups.insert_one(
                {
                    "_id": gid,
                    "num": num,
                    "name": name,
                    "instance_id": uuid.uuid4().hex,
                    "file_ids": file_ids,
                    "actors": clean_actors or [],
                    "caption": clean_caption or "",
                    "files": members,
                    "auto_keys": auto_keys,
                    "excluded": [],
                    "group_type": saved_type,
                    **episode_data,
                    "thumb_fid": "",
                    "thumb_col": "",
                    "thumb_url": "",
                    "scanned_at": 0,
                    "created_at": now,
                    "updated_at": now,
                    "manual_edit": True,
                    **cover,
                }
            )

        if cover:
            thumb_cache.pop(f"g:{gid}", None)
        other = {"_id": {"$ne": gid}, "file_ids": {"$in": file_ids}}
        affected = [str(group["_id"]) async for group in groups.find(other, {"_id": 1})]
        await groups.update_many(
            other,
            {
                "$pull": {
                    "file_ids": {"$in": file_ids},
                    "files": {"id": {"$in": file_ids}},
                    "episode_order": {"$in": file_ids},
                    "episode_labels": {"id": {"$in": file_ids}},
                    "quality_labels": {"id": {"$in": file_ids}},
                },
                "$addToSet": {"excluded": {"$each": file_ids}},
                "$set": {"updated_at": now},
            },
        )
        await groups.update_many(
            {"_id": {"$ne": gid}, "thumb_fid": {"$in": file_ids}},
            {"$set": {"thumb_fid": "", "thumb_col": ""}},
        )
        try:
            await _mark_files(file_ids, gid, strict=True)
        finally:
            if affected:
                await _group_cleanup(dissolve_ids=affected, strict=True)
            else:
                _invalidate_search_caches()
        return web.json_response(
            {
                "success": True,
                "group_id": gid,
                "num": num,
                "group_name": name,
                "group_type": saved_type,
            },
            dumps=fast_json,
        )
    except Exception as e:
        logger.error(f"group save error: {e}")
        return web.json_response({"error": str(e)}, status=500, dumps=fast_json)


@search_routes.post("/api/group/update")
@_serialize_group_writes
async def api_group_update(req):
    data, err = await _admin_json(req)
    if err:
        return err
    try:
        gid = str(data.get("group_id") or "").strip()
        g = await groups.find_one({"_id": gid})
        if not g:
            return web.json_response(
                {"error": "Group not found."}, status=404, dumps=fast_json
            )
        if "rename_episode" in data:
            change = data["rename_episode"]
            if (
                group_type(g) != "series"
                or not isinstance(change, dict)
                or not change.get("key")
            ):
                return web.json_response(
                    {"error": "Select a series episode."}, status=400
                )
            ids = [
                r["file_id"]
                for r in await _episode_rows(g)
                if r["episode_detected_label"] == change["key"]
            ]
            if not ids:
                return _target_changed_response()
            labels = [
                entry
                for entry in g.get("episode_labels") or []
                if entry["id"] not in ids
            ]
            labels.extend({"id": fid, "label": change.get("label")} for fid in ids)
            try:
                fields = _episode_updates({"episode_labels": labels}, g["file_ids"])
                fields.update(_quality_updates(change, ids, g))
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=400)
            fields["files"] = assign_episode_labels(
                g, fields["episode_labels"], pin=dict.fromkeys(ids, change["key"])
            )
            meta = _episode_meta(g, change["key"])
            try:
                actors_list, caption = _clean_group_tags(change)
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=400)
            if actors_list is not None:
                meta["actors"] = actors_list
            if caption is not None:
                meta["caption"] = caption
            if "thumb_file_id" in change:
                cover = change["thumb_file_id"]
                if cover != "" and cover not in ids:
                    return web.json_response(
                        {"error": "Choose a file from this episode."}, status=400
                    )
                meta.update(
                    thumb_fid=cover, thumb_url="", thumb_revision=uuid.uuid4().hex
                )
            fields.update(
                updated_at=int(time.time()),
                manual_edit=True,
                episode_meta=_with_episode_meta(g, meta),
            )
            result = await groups.update_one(
                _preview_write_filter(g, True), {"$set": fields}
            )
            if not result.matched_count:
                return _target_changed_response()
            _invalidate_search_caches()
            return web.json_response({"success": True})
        upd = {"updated_at": int(time.time())}
        try:
            upd.update(_group_cover_fields(data, g.get("file_ids") or []))
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400, dumps=fast_json)
        if "group_type" in data:
            kind = data["group_type"]
            if not isinstance(kind, str) or kind not in GROUP_TYPES:
                return web.json_response(
                    {"error": "Choose quality or series."}, status=400, dumps=fast_json
                )
            upd["group_type"] = kind
            if kind != group_type(g):
                upd["scanned_at"] = 0
        try:
            upd.update(_episode_updates(data, g.get("file_ids") or []))
            upd.update(_quality_updates(data, g.get("file_ids") or [], g))
            if (
                upd.get("group_type", group_type(g)) == "series"
                and "episode_labels" in upd
            ):
                upd["files"] = assign_episode_labels(g, upd["episode_labels"])
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400, dumps=fast_json)
        if "name" in data:
            nm = str(data.get("name") or "").strip()[:200]
            if not nm:
                return web.json_response(
                    {"error": "Group name cannot be empty."},
                    status=400,
                    dumps=fast_json,
                )
            upd["name"] = nm
        if "actors" in data or "caption" in data:
            try:
                clean_actors, clean_caption = _clean_group_tags(data)
            except ValueError as exc:
                return web.json_response(
                    {"error": str(exc)}, status=400, dumps=fast_json
                )
            if clean_actors is not None:
                upd["actors"] = clean_actors
            if clean_caption is not None:
                upd["caption"] = clean_caption
        if data.get("clear_custom"):
            thumb_cache.pop(f"g:{gid}", None)
        upd["manual_edit"] = True
        result = await groups.update_one(
            _preview_write_filter(g, "files" in upd), {"$set": upd}
        )
        if not result.matched_count:
            return _target_changed_response()
        await _group_cleanup()
        return web.json_response({"success": True}, dumps=fast_json)
    except Exception as e:
        logger.error(f"group update error: {e}")
        return web.json_response({"error": str(e)}, status=500, dumps=fast_json)


@search_routes.get("/api/actor_suggest")
async def api_actor_suggest(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.json_response({"error": "Admin only."}, status=403, dumps=fast_json)
    q = str(req.rel_url.query.get("q") or "").strip()
    if not q:
        return web.json_response({"items": []}, dumps=fast_json)
    try:
        regex = _build_regex(q)
        if not regex:
            return web.json_response({"items": []}, dumps=fast_json)
        cur = actors.find(
            {"$or": [{"name": regex}, {"tags": regex}]}, {"name": 1}
        ).limit(8)
        docs = await cur.to_list(length=8)
        items = [{"name": str(d.get("name") or "")} for d in docs if d.get("name")]
        return web.json_response({"items": items}, dumps=fast_json)
    except Exception as e:
        logger.error(f"actor_suggest error: {e}")
        return web.json_response({"items": []}, dumps=fast_json)


@search_routes.post("/api/group/remove_file")
@_serialize_group_writes
async def api_group_remove_file(req):
    data, err = await _admin_json(req)
    if err:
        return err
    try:
        gid = str(data.get("group_id") or "").strip()
        fid = str(data.get("file_id") or "").strip()
        if not gid or not fid:
            return web.json_response(
                {"error": "Missing inputs!"}, status=400, dumps=fast_json
            )
        g = await groups.find_one({"_id": gid})
        if not g:
            return web.json_response(
                {"error": "Group not found."}, status=404, dumps=fast_json
            )
        if fid not in (g.get("file_ids") or []):
            return web.json_response(
                {"error": "File is not in this group."}, status=400, dumps=fast_json
            )
        upd = {
            "$pull": {
                "file_ids": fid,
                "files": {"id": fid},
                "episode_order": fid,
                "episode_labels": {"id": fid},
                "quality_labels": {"id": fid},
            },
            "$addToSet": {"excluded": fid},
            "$set": {"updated_at": int(time.time())},
        }
        if g.get("thumb_fid") == fid:
            upd["$set"].update({"thumb_fid": "", "thumb_col": ""})
        await _mark_files([fid], "", expected_gid=gid, suppress_auto=True, strict=True)
        result = await groups.update_one({"_id": gid, "file_ids": fid}, upd)
        if not result.matched_count:
            _invalidate_search_caches()
            return _target_changed_response()
        await _group_cleanup(dissolve_ids=[gid], strict=True)
        return web.json_response(
            {
                "success": True,
                "group_deleted": not bool(
                    await groups.find_one({"_id": gid}, {"_id": 1})
                ),
            },
            dumps=fast_json,
        )
    except Exception as e:
        logger.error(f"group remove error: {e}")
        return web.json_response({"error": str(e)}, status=500, dumps=fast_json)


@search_routes.post("/api/group/delete")
async def api_group_delete(req):
    data, err = await _admin_json(req)
    if err:
        return err
    try:
        gid = str(data.get("group_id") or "").strip()
        async with _AUTO_GROUP_LOCK:
            old = await groups.find_one({"_id": gid}, {"file_ids": 1})
            if not old:
                return web.json_response(
                    {"error": "Group not found."}, status=404, dumps=fast_json
                )
            await _mark_files(
                old.get("file_ids", []),
                "",
                expected_gid=gid,
                suppress_auto=True,
                strict=True,
            )
            await groups.delete_one({"_id": gid})
        thumb_cache.pop(f"g:{gid}", None)
        await _group_cleanup()
        return web.json_response({"success": True}, dumps=fast_json)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500, dumps=fast_json)


@search_routes.post("/api/group/merge")
@_serialize_group_writes
async def api_group_merge(req):
    data, err = await _admin_json(req)
    if err:
        return err
    try:
        src_id = str(data.get("source") or "").strip()
        tgt_id = str(data.get("target") or "").strip().lstrip("#")
        if not src_id or not tgt_id:
            return web.json_response(
                {"error": "Enter a group number."}, status=400, dumps=fast_json
            )
        if src_id == tgt_id:
            return web.json_response(
                {"error": "A group cannot be merged with itself."},
                status=400,
                dumps=fast_json,
            )
        src = await groups.find_one({"_id": src_id})
        tgt = await groups.find_one({"_id": tgt_id})
        if not src:
            return web.json_response(
                {"error": "Source group not found."}, status=404, dumps=fast_json
            )
        if not tgt:
            return web.json_response(
                {"error": f"Group #{tgt_id} not found."}, status=404, dumps=fast_json
            )
        preview_error = _check_group_preview(data, tgt)
        if preview_error is not None:
            return preview_error
        add = {"file_ids": {"$each": src.get("file_ids", [])}}
        if src.get("files"):
            add["files"] = {"$each": src["files"]}
        if src.get("auto_keys"):
            add["auto_keys"] = {"$each": src["auto_keys"]}
        if src.get("excluded"):
            add["excluded"] = {"$each": src["excluded"]}
        updates = {"updated_at": int(time.time()), "scanned_at": 0}
        if src.get("quality_labels"):
            labels = {}
            for group in (tgt, src):
                members = set(group.get("file_ids") or [])
                for item in group.get("quality_labels") or []:
                    if not isinstance(item, dict):
                        continue
                    fid, label = item.get("id"), item.get("label")
                    if (
                        isinstance(fid, str)
                        and fid in members
                        and isinstance(label, str)
                        and 0 < len(label.strip()) <= 32
                    ):
                        labels.setdefault(fid, label.strip())
            updates["quality_labels"] = [
                {"id": k, "label": v} for k, v in labels.items()
            ]
        if group_type(tgt) == "series":
            if tgt.get("episode_order") or src.get("episode_order"):

                def complete_order(group):
                    saved = group.get("episode_order") or []
                    seen = set(saved)
                    return saved + [
                        i for i in group.get("file_ids") or [] if i not in seen
                    ]

                updates["episode_order"] = list(
                    dict.fromkeys(complete_order(tgt) + complete_order(src))
                )
            labels = {
                x.get("id"): x
                for x in (tgt.get("episode_labels") or [])
                if isinstance(x, dict)
            }
            for item in src.get("episode_labels") or []:
                if isinstance(item, dict) and item.get("id") not in labels:
                    labels[item.get("id")] = item
            if labels:
                updates["episode_labels"] = list(labels.values())
        result = await groups.update_one(
            _preview_write_filter(tgt, "expected_target" in data),
            {"$addToSet": add, "$set": updates},
        )
        if not result.matched_count:
            return _target_changed_response()
        await groups.update_one(
            {"_id": tgt_id}, {"$pull": {"excluded": {"$in": src.get("file_ids", [])}}}
        )
        await groups.delete_one({"_id": src_id})
        try:
            await _mark_files(src.get("file_ids", []), tgt_id, strict=True)
        finally:
            thumb_cache.pop(f"g:{src_id}", None)
            await _group_cleanup()
        return web.json_response(
            {
                "success": True,
                "num": tgt.get("num", ""),
                "group_name": tgt.get("name", ""),
                "group_type": group_type(tgt),
            },
            dumps=fast_json,
        )
    except Exception as e:
        logger.error(f"group merge error: {e}")
        return web.json_response({"error": str(e)}, status=500, dumps=fast_json)


@search_routes.post("/api/group/upload_thumb")
@_serialize_group_writes
async def api_group_upload_thumb(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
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
            return web.json_response(
                {"error": "Missing required assets!"}, status=400, dumps=fast_json
            )
        group = await groups.find_one({"_id": gid})
        if not group:
            return web.json_response(
                {"error": "Group not found."}, status=404, dumps=fast_json
            )
        if episode is not None and (
            not episode
            or group_type(group) != "series"
            or not any(
                row["episode_detected_label"] == episode
                for row in await _episode_rows(group)
            )
        ):
            return _target_changed_response()

        with io.BytesIO(image_bytes) as buf:
            buf.name = "group_poster.jpg"
            msg = await temp.BOT.send_photo(chat_id=MEDIA_STORAGE_CHANNEL, photo=buf)
        if not msg or not msg.photo:
            return web.json_response(
                {"error": "Telegram Node failed!"}, status=500, dumps=fast_json
            )
        try:
            new_id = (
                msg.photo.sizes[-1].file_id
                if getattr(msg.photo, "sizes", None)
                else msg.photo.file_id
            )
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
        result = await groups.update_one(
            _preview_write_filter(group, True), {"$set": fields}
        )
        if not result.matched_count:
            return _target_changed_response()
        thumb_cache.pop(cache_key, None)
        _remember_upload(cache_key, revision, image_bytes)
        await _group_cleanup()
        return web.json_response({"success": True}, dumps=fast_json)
    except Exception as e:
        logger.error(f"❌ Group thumb upload crash: {e}")
        return web.json_response({"error": str(e)}, status=500, dumps=fast_json)


@search_routes.get("/api/group/thumb")
async def api_group_thumb(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.Response(status=403, headers={"Cache-Control": "no-store"})
    gid = req.query.get("gid", "").strip()
    if not gid:
        return web.Response(status=400)
    revision = req.query.get("v", "")[:100]
    episode = req.query.get("episode", "")
    if episode and label_episode_key(episode) != episode:
        return web.Response(status=400)
    ck = (
        f"g:{gid}"
        + (f":ep:{episode}" if episode else "")
        + (f":{revision}" if revision else "")
    )
    img = await _get_or_fetch_group_thumb(gid, ck, episode)
    if not img:
        return web.Response(status=404)
    return web.Response(
        body=img,
        content_type="image/jpeg",
        headers={
            "Content-Disposition": 'inline; filename="poster.jpg"',
            "Cache-Control": "private, no-store",
        },
    )


async def _get_or_fetch_group_thumb(gid, cache_key, episode=""):
    img = thumb_cache.get(cache_key)
    if img is not None:
        return img
    async with _thumbnail_lock(cache_key):
        img = thumb_cache.get(cache_key)
        if img is not None:
            return img
        async with thumb_semaphore:
            g = await groups.find_one(
                {"_id": gid}, {"episode_meta" if episode else "thumb_url": 1}
            )
            if episode:
                g = _episode_meta(g or {}, episode)
            tu = (g or {}).get("thumb_url", "")
            if not tu.startswith("TG_ID:"):
                return None
            try:
                fd = await temp.BOT.download_media(
                    tu.removeprefix("TG_ID:"), in_memory=True
                )
                img = fd.getvalue() if fd else None
            except Exception as e:
                logger.warning(f"group thumb fetch failed: {e}")
                return None
            if img:
                thumb_cache[cache_key] = img
            return img


@search_routes.post("/api/upload_thumb")
async def api_upload_thumb(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    try:
        reader = await req.multipart()
        file_id_field, collection_field, image_bytes = None, None, None
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "file_id":
                file_id_field = (await part.read()).decode().strip()
            elif part.name == "collection":
                collection_field = (await part.read()).decode().strip().lower()
            elif part.name == "image":
                image_bytes = await part.read()

        if not file_id_field or not collection_field or not image_bytes:
            return web.json_response(
                {"error": "Missing required assets!"}, status=400, dumps=fast_json
            )
        if collection_field not in COLLECTIONS:
            return web.json_response(
                {"error": "Target collection missing!"}, status=400, dumps=fast_json
            )

        cache_k = f"{collection_field}:{file_id_field}"

        with io.BytesIO(image_bytes) as img_buffer:
            img_buffer.name = "poster.jpg"
            msg = await temp.BOT.send_photo(
                chat_id=MEDIA_STORAGE_CHANNEL, photo=img_buffer
            )

        if not msg or not msg.photo:
            return web.json_response(
                {"error": "Telegram Node failed!"}, status=500, dumps=fast_json
            )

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
            {
                "$set": {
                    "thumb_url": db_save_value,
                    "thumb_revision": revision,
                    "thumb_source": "web",
                    "is_thumb_permanent": True,
                    "thumb_admin_set": True,
                }
            },
        )
        if not result.matched_count:
            return web.json_response(
                {"error": "File not found in database."}, status=404, dumps=fast_json
            )

        try:
            try:
                await propagate_file_fields(
                    file_id_field,
                    set_fields={
                        "thumb_url": db_save_value,
                        "thumb_revision": revision,
                        "thumb_source": "web",
                        "is_thumb_permanent": True,
                        "thumb_admin_set": True,
                    },
                    skip_collections=[collection_field],
                    strict=True,
                )
            except Exception:
                logger.exception(
                    "Thumbnail saved, but synchronization to another collection failed"
                )
                return web.json_response(
                    {
                        "partial": True,
                        "error": "Thumbnail saved in the selected collection, but other copies may not be updated. Check them and upload again to retry.",
                    },
                    status=500,
                    dumps=fast_json,
                )
            try:
                await groups.update_many(
                    {"thumb_fid": file_id_field}, {"$set": {"thumb_revision": revision}}
                )
            except Exception as exc:
                logger.error(f"Thumbnail saved, but group cover revision failed: {exc}")
                return web.json_response(
                    {
                        "partial": True,
                        "error": "Could not refresh the selected group cover. Edit the group to retry.",
                    },
                    status=500,
                    dumps=fast_json,
                )
        finally:
            thumb_cache.pop(cache_k, None)
            _invalidate_file_caches(file_id_field)

        _remember_upload(cache_k, revision, image_bytes)
        if collection_field != "master":
            _remember_upload(f"master:{file_id_field}", revision, image_bytes)
        return web.json_response(
            {"success": True, "thumb_revision": revision}, dumps=fast_json
        )

    except Exception as e:
        logger.error(f"❌ Upload thumb endpoint crash: {e}")
        return web.json_response({"error": str(e)}, status=500, dumps=fast_json)


@search_routes.get("/api/db_stats")
async def api_db_stats(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.json_response(
            {"error": "Admin Authorization Required!"}, status=403, dumps=fast_json
        )

    try:
        stats = await filter_db.command("dbstats")
        used_bytes = stats.get("storageSize", 0) + stats.get("indexSize", 0)
        limit_bytes = 512 * 1024 * 1024
        percent = (used_bytes / limit_bytes) * 100

        return web.json_response(
            {
                "used": get_size(used_bytes),
                "total": "512.0 MB",
                "percent": min(round(percent, 2), 100),
            },
            dumps=fast_json,
        )
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500, dumps=fast_json)


@search_routes.post("/api/flush_cache")
async def api_flush_cache(req):
    role, _ = await get_user_role(req)
    if role != "admin":
        return web.json_response(
            {"error": "Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    try:
        thumb_cache.clear()
        _invalidate_search_caches()
        gc.collect()
        return web.json_response({"success": True}, dumps=fast_json)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500, dumps=fast_json)


@cache
def _miniapp_template():
    # Only static markup is shared. Telegram initialization happens in the browser.
    html_src = Path(__file__).with_name("miniapp.html").read_text(encoding="utf-8")
    html_src = (
        html_src.replace("__DEFAULT_MEDIA_MODE__", DEFAULT_MEDIA_MODE)
        .replace("__MEDIA_CARD_JS__", MEDIA_CARD_JS)
        .replace("__BRAND_CSS__", BRAND_CSS)
        .replace("__BRAND_MARKUP__", BRAND_MARKUP)
        .replace("__FAVICON_LINKS__", FAVICON_LINKS)
        .replace("__THEME_TOKENS__", THEME_TOKENS)
        .replace("__MINI_SKIN__", MINI_SKIN)
        .replace("__PLAYLIST_PICKER__", PLAYLIST_PICKER)
        .replace("__PLAYER_UI__", PLAYER_UI)
    )
    return html_src.encode("utf-8")


@search_routes.get("/miniapp")
async def miniapp_page(req):
    try:
        body = await asyncio.to_thread(_miniapp_template)
    except FileNotFoundError:
        return web.Response(text="miniapp.html page template not found.", status=404)
    return web.Response(body=body, content_type="text/html", charset="utf-8")
