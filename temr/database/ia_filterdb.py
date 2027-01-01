import logging
import os
from copy import deepcopy
from functools import wraps
from lru import LRU
from heapq import merge
from itertools import islice
import hashlib
import re
import base64
import asyncio
import time
import uuid
from . import spelling
import weakref

from struct import pack
from bson.objectid import ObjectId
from bson import BSON
from pymongo import AsyncMongoClient, DeleteOne, InsertOne, ReturnDocument
from pymongo.errors import DuplicateKeyError, BulkWriteError, OperationFailure
from pyrogram.file_id import FileId
from pyrogram.errors import FloodWait
from temr.config import DATABASE_URL, DATABASE_NAME, USE_CAPTION_FILTER, DELETE_CHANNEL
from temr.shared_work import shared_read
from temr.common import temp
from temr.media.maintenance import (
    ERROR_FIELD,
    FAILED_QUERY,
    PROBE_ERROR_FIELD,
    RESOLUTION_FAILURE_FIELD,
    RETRY_FIELD,
    has_repair_failure,
)
from temr.media.probe import should_probe_media, probe_telegram_file

logger = logging.getLogger(__name__)

client = AsyncMongoClient(
    DATABASE_URL,
    maxPoolSize=15,
    minPoolSize=2,
    maxIdleTimeMS=300000,
    waitQueueTimeoutMS=10000,
    serverSelectionTimeoutMS=5000,
    connectTimeoutMS=10000,
    socketTimeoutMS=20000,
    retryWrites=True,
    retryReads=True,
)
db = client[DATABASE_NAME]

primary = db["Primary"]
cloud = db["Cloud"]
archive = db["Archive"]
master = db["Master"]
actors = db["Actors"]
posts = db["Posts"]
groups = db["QualityGroups"]
group_seq = db["QualityGroupSeq"]
group_search_cursors = db["GroupSearchCursors"]
recycle_bin = db["RecycleBin"]

COLLECTIONS = {
    "primary": primary,
    "cloud": cloud,
    "archive": archive,
    "master": master,
    "actors": actors,
}

FILE_COLLECTIONS = {k: v for k, v in COLLECTIONS.items() if k != "actors"}


def _master_col():
    return FILE_COLLECTIONS.get("master")


def source_file_collections():
    return {k: v for k, v in FILE_COLLECTIONS.items() if k != "master"}


def _master_cols_for_groups():
    mcol = _master_col()
    if mcol is not None:
        return [mcol]
    return [primary, cloud, archive]


async def _insert_missing_into_master(docs, tag="primary", *, strict=False):
    mcol = _master_col()
    if mcol is None:
        if strict:
            raise RuntimeError("Master collection unavailable")
        return 0
    docs = [d for d in docs if d and d.get("_id") is not None]
    docs = [d for d in docs if not d.get("master_hidden")]
    if not docs:
        return 0
    tag = str(tag or "primary")
    try:
        existing = {
            d["_id"]
            async for d in mcol.find(
                {"_id": {"$in": [d["_id"] for d in docs]}}, {"_id": 1}
            )
        }
        if existing:
            try:
                await mcol.update_many(
                    {"_id": {"$in": list(existing)}}, {"$addToSet": {"sources": tag}}
                )
            except Exception:
                if strict:
                    raise
                logger.warning("Master sources tag write failed", exc_info=True)
        ops = [
            InsertOne({**d, "sources": [tag]}) for d in docs if d["_id"] not in existing
        ]
        if not ops:
            return 0
        try:
            res = await mcol.bulk_write(ops, ordered=False)
            ins = getattr(res, "inserted_count", None)
            return len(ops) if ins is None else int(ins)
        except BulkWriteError as bwe:
            if strict:
                raise
            return int((bwe.details or {}).get("nInserted") or 0)
    except Exception:
        if strict:
            raise
        logger.warning(
            "Master mirror write failed (source copies are safe)", exc_info=True
        )
        return 0


async def prune_master_orphans(ids, *, strict=False):
    mcol = _master_col()
    if mcol is None or not ids:
        return 0
    removed = 0
    ids = list({i for i in ids if i})
    for start in range(0, len(ids), 1000):
        chunk = ids[start : start + 1000]
        still_live = set()
        for col in source_file_collections().values():
            try:
                async for doc in col.find({"_id": {"$in": chunk}}, {"_id": 1}):
                    still_live.add(doc["_id"])
            except Exception:
                logger.warning(
                    "Master orphan check failed (%s)", col.name, exc_info=True
                )
                if strict:
                    raise
                return removed
        gone = [fid for fid in chunk if fid not in still_live]
        if gone:
            try:
                res = await mcol.delete_many({"_id": {"$in": gone}})
                removed += int(res.deleted_count or 0)
            except Exception:
                logger.warning("Master orphan prune failed", exc_info=True)
                if strict:
                    raise
    return removed


async def _pull_master_tags(ids, tag, *, strict=False):
    mcol = _master_col()
    if mcol is None or not ids or not tag:
        return
    try:
        await mcol.update_many(
            {"_id": {"$in": [i for i in ids if i]}}, {"$pull": {"sources": tag}}
        )
    except Exception:
        logger.warning("Master sources pull failed", exc_info=True)
        if strict:
            raise


_stats_cache = None
_stats_cache_time = 0
STATS_CACHE_TTL = 60

GROUP_LIBRARY_ORDER = [("created_at", -1), ("num", -1), ("_id", -1)]
RECENT_ORDER = [("added_on", -1), ("_id", -1)]
RECYCLE_ORDER = [("deleted_at", -1), ("_id", -1)]


async def ensure_indexes():
    failed = []
    index_info = {}

    async def ensure(collection, keys, name, *, legacy_name=None, **options):
        try:
            if legacy_name or options.get("default_language") == "none":
                if collection.name not in index_info:
                    index_info[collection.name] = await collection.index_information()
                indexes = index_info[collection.name]
                # Reuse the old name only for the same ascending key. Let MongoDB
                # validate options via its normal idempotent create_index call.
                if (
                    legacy_name
                    and name not in indexes
                    and indexes.get(legacy_name, {}).get("key") == [(keys, 1)]
                ):
                    name = legacy_name
            if options.get("default_language") == "none":
                # Preserve existing language semantics. Never drop a live search index.
                existing = indexes.get(name, {})
                if existing.get("default_language") == "english":
                    options["default_language"] = "english"
                    logger.info("Keeping existing English text index %s", name)
            await collection.create_index(keys, name=name, **options)
        except Exception as exc:
            failed.append(name)
            logger.warning("Index %s on %s unavailable: %s", name, collection.name, exc)

    text_keys = [("file_name", "text")]
    if USE_CAPTION_FILTER:
        text_keys.append(("caption", "text"))
    for name, col in FILE_COLLECTIONS.items():
        await ensure(col, text_keys, f"{name}_text", default_language="none")
        await ensure(col, "file_name", f"{name}_filename_idx")
        await ensure(col, RECENT_ORDER, f"{name}_recent_idx")
        await ensure(col, "group_id", f"{name}_group_idx", sparse=True)
        for marker in (RESOLUTION_FAILURE_FIELD, RETRY_FIELD):
            await ensure(col, marker, f"{name}{marker}_idx", sparse=True)

    await ensure(
        db["Playlists"], [("updated_at", -1), ("_id", -1)], "playlist_recent_idx"
    )
    for catalog in (actors, posts):
        await ensure(catalog, [("created_at", -1), ("_id", -1)], "catalog_recent_idx")
    await ensure(
        actors, [("name", "text")], "actors_name_text", default_language="none"
    )
    for old in ("groups_members_idx", "groups_name_idx"):
        try:
            await db["Groups"].drop_index(old)
        except Exception:
            pass
    await ensure(groups, "file_ids", "qg_file_ids_idx")
    await ensure(groups, "num", "qg_num_idx")
    await ensure(groups, "actors", "qg_actors_idx")
    await ensure(
        groups,
        "episode_meta.actors",
        "qg_episode_actors_idx",
        legacy_name="qg_ep_actors_idx",
    )
    await ensure(groups, "auto_keys", "qg_autokeys_idx")
    await ensure(groups, "name", "qg_name_idx")
    await ensure(
        groups,
        [("name", "text"), ("files.name", "text")],
        "qg_text_idx",
        default_language="none",
    )
    await ensure(groups, [("updated_at", -1), ("_id", -1)], "qg_recent_idx")
    await ensure(groups, GROUP_LIBRARY_ORDER, "qg_library_order_idx")
    await ensure(
        group_search_cursors,
        "expires_at",
        "group_search_cursor_ttl",
        expireAfterSeconds=0,
    )
    await ensure(
        recycle_bin,
        [("source_col", 1), ("file_id", 1)],
        "recycle_file_idx",
        unique=True,
    )
    await ensure(recycle_bin, RECYCLE_ORDER, "recycle_recent_idx")
    await ensure(
        recycle_bin, [("source_col", 1), *RECYCLE_ORDER], "recycle_source_recent_idx"
    )
    await ensure(
        posts,
        [("title", "text"), ("tags", "text")],
        "posts_search_idx",
        default_language="none",
    )
    return failed


async def db_count_documents():
    global _stats_cache, _stats_cache_time
    now = time.time()
    if _stats_cache and (now - _stats_cache_time < STATS_CACHE_TTL):
        return _stats_cache

    try:
        p_task = primary.estimated_document_count()
        c_task = cloud.estimated_document_count()
        a_task = archive.estimated_document_count()

        thumb_query = {"thumb_url": SAVED_THUMBNAIL}
        pt_task = primary.count_documents(thumb_query)
        ct_task = cloud.count_documents(thumb_query)
        at_task = archive.count_documents(thumb_query)

        p, c, a, pt, ct, at = await asyncio.gather(
            p_task, c_task, a_task, pt_task, ct_task, at_task
        )

        mcol = _master_col()
        if mcol is not None:
            m, mt = await asyncio.gather(
                mcol.estimated_document_count(), mcol.count_documents(thumb_query)
            )
        else:
            m, mt = 0, 0

        _stats_cache = {
            "primary": p,
            "cloud": c,
            "archive": a,
            "master": m,
            "total": p + c + a,
            "master_total": m,
            "primary_thumb": pt,
            "cloud_thumb": ct,
            "archive_thumb": at,
            "master_thumb": mt,
            "total_thumb": pt + ct + at,
        }
        _stats_cache_time = now
        return _stats_cache
    except Exception as e:
        logger.error(f"Count Breakdown error: {e}")
        return {
            "primary": 0,
            "cloud": 0,
            "archive": 0,
            "master": 0,
            "total": 0,
            "master_total": 0,
            "primary_thumb": 0,
            "cloud_thumb": 0,
            "archive_thumb": 0,
            "master_thumb": 0,
            "total_thumb": 0,
        }


async def get_saved_group_counts():
    pipeline = [
        {
            "$group": {
                "_id": {
                    "$cond": [
                        {"$eq": [{"$ifNull": ["$group_type", "quality"]}, "series"]},
                        "series",
                        "quality",
                    ]
                },
                "count": {"$sum": 1},
            }
        }
    ]
    counts = {"quality": 0, "series": 0}
    try:
        async for row in await groups.aggregate(pipeline):
            counts[row["_id"]] = row["count"]
    except Exception:
        logger.exception("Could not count saved groups")
        raise
    return {"total": counts["quality"] + counts["series"], **counts}


async def get_directory_counts():
    try:
        pipeline = [{"$group": {"_id": "$category", "count": {"$sum": 1}}}]
        total = apps = websites = 0
        async for row in await actors.aggregate(pipeline):
            total += row["count"]
            if row["_id"] == "app":
                apps += row["count"]
            elif row["_id"] == "website":
                websites += row["count"]
        return total, total - apps - websites, apps, websites
    except Exception as e:
        logger.error(f"Directory Stats Error: {e}")
        return 0, 0, 0, 0


async def get_post_category_counts():
    counts = {}
    try:
        pipeline = [
            {
                "$group": {
                    "_id": {"$ifNull": ["$category", "Uncategorized"]},
                    "count": {"$sum": 1},
                }
            }
        ]
        async for doc in await posts.aggregate(pipeline):
            counts[doc["_id"]] = doc["count"]
    except Exception as e:
        logger.error(f"Post Stats Error: {e}")
    return (
        sum(counts.values()),
        counts.get("Movies", 0),
        counts.get("Web Series", 0),
        counts.get("App Video", 0),
        counts.get("Porn", 0),
    )


META_SCHEMA_VERSION = 2


def build_media_meta(media, probed=None):
    w = int(getattr(media, "width", 0) or 0)
    h = int(getattr(media, "height", 0) or 0)
    if probed:
        try:
            pw, ph = int(probed.get("w") or 0), int(probed.get("h") or 0)
        except (TypeError, ValueError):
            pw = ph = 0
        if pw > 0 and ph > 0:
            w, h = pw, ph
    return {
        "v": META_SCHEMA_VERSION,
        "w": w,
        "h": h,
        "mime": str(getattr(media, "mime_type", None) or ""),
    }


def msg_media(msg):
    return getattr(msg, msg.media.value, None) if getattr(msg, "media", None) else None


_DOC_MIME_TYPE_MAP = (
    ("video/", "video"),
    ("audio/", "audio"),
)


def media_true_type(media):
    obj_type = type(media).__name__.lower()
    if obj_type != "document":
        return obj_type
    mime = (getattr(media, "mime_type", None) or "").lower()
    for prefix, real in _DOC_MIME_TYPE_MAP:
        if mime.startswith(prefix):
            return real
    return obj_type


# v1 was also written by indexing. Only a successful library repair writes v2.
RESOLUTION_PROBE_VERSION = 2
RESOLUTION_MANUAL_FIELD = "_resolution_manual_complete"
# quality_override is only written by the admin file editor. It also covers
# existing admin edits made before a poster was required to clear a failure.
ADMIN_QUALITY = re.compile(r"\S")
NO_ADMIN_QUALITY = {"quality_override": {"$not": ADMIN_QUALITY}}
# The former _resolution_policy is present on some existing files. Only
# first inserts after this rollout carry the new marker, including mirrors.
RESOLUTION_POLICY_FIELD = "_library_repair_v"
SAVED_THUMBNAIL = re.compile(r"^(?:TG_ID:(?!NO_THUMB$)|https?://)\S+$", re.I)
LEGACY_POSTER = {
    RESOLUTION_POLICY_FIELD: {"$exists": False},
    "thumb_url": SAVED_THUMBNAIL,
}
# A saved poster never waives a failed or interrupted repair.
ACCEPTED_LEGACY_FILE = {**LEGACY_POSTER, "$nor": FAILED_QUERY["$or"]}
UNVERIFIED_RESOLUTION = {
    **NO_ADMIN_QUALITY,
    "meta.resolution_probe_v": {"$ne": RESOLUTION_PROBE_VERSION},
    "$nor": [ACCEPTED_LEGACY_FILE],
}


def has_legacy_poster(doc):
    thumb = doc.get("thumb_url")
    return (
        RESOLUTION_POLICY_FIELD not in doc
        and isinstance(thumb, str)
        and bool(SAVED_THUMBNAIL.match(thumb))
    )


def resolution_status(doc):
    quality = doc.get("quality_override")
    if isinstance(quality, str) and quality.strip():
        return "admin"
    meta = doc.get("meta")
    if (
        isinstance(meta, dict)
        and meta.get("resolution_probe_v") == RESOLUTION_PROBE_VERSION
    ):
        return "repair"
    if has_repair_failure(doc):
        return "failed"
    return "legacy" if has_legacy_poster(doc) else "pending"


async def editor_verification_status(doc, source):
    """A stored poster on one mirror must not conceal a failed source."""
    if has_repair_failure(doc):
        return "failed"
    status = resolution_status(doc)
    if status == "legacy":
        projection = {
            "thumb_url": 1,
            RETRY_FIELD: 1,
            RESOLUTION_FAILURE_FIELD: 1,
            ERROR_FIELD: 1,
        }
        mirrors = await asyncio.gather(
            *(
                col.find_one({"_id": doc["_id"]}, projection)
                for name, col in FILE_COLLECTIONS.items()
                if name != source
            )
        )
        if any(has_repair_failure(copy) for copy in mirrors if copy):
            return "failed"
        if any(
            not SAVED_THUMBNAIL.match(str(copy.get("thumb_url") or ""))
            for copy in mirrors
            if copy
        ):
            return "pending"
    return status


async def reconcile_manual_resolution(file_id, *, clear_quality=False):
    """A saved admin quality is independent of the file's thumbnail."""
    for col in FILE_COLLECTIONS.values():
        if clear_quality:
            # Removing an override exposes the last repair result, if any.
            # An unverified file returns to pending without inventing a failure.
            await col.update_one(
                {"_id": file_id, **NO_ADMIN_QUALITY},
                {"$unset": {RESOLUTION_MANUAL_FIELD: ""}},
            )
            continue
        manual = {"_id": file_id, "quality_override": ADMIN_QUALITY}
        # Preserve unrelated failures and live claims. Older repairs sometimes
        # left a retry token solely for a resolution failure.
        await col.update_one(
            {
                **manual,
                RESOLUTION_FAILURE_FIELD: True,
                ERROR_FIELD: {"$exists": False},
                RETRY_FIELD: {"$exists": True, "$not": re.compile("^running:")},
            },
            {"$unset": {RETRY_FIELD: ""}},
        )
        await col.update_one(
            manual,
            {
                "$unset": {
                    RESOLUTION_FAILURE_FIELD: "",
                    PROBE_ERROR_FIELD: "",
                    RESOLUTION_MANUAL_FIELD: "",
                }
            },
        )


def build_meta_migration_query():
    return {
        "$and": [
            {"meta.err": {"$exists": False}},
            {
                "$or": [
                    {"meta.v": {"$ne": META_SCHEMA_VERSION}},
                    {
                        "$and": [
                            {"file_type": "document"},
                            {"meta.mime": {"$regex": r"^(video|audio)/"}},
                        ]
                    },
                ]
            },
        ],
    }


async def apply_media_meta_update(
    col,
    file_id,
    media,
    current_type=None,
    probed=None,
    *,
    extra_meta=None,
    clear_resolution_failure=False,
    repair=False,
):
    meta = build_media_meta(media, probed)
    set_payload = {f"meta.{k}": v for k, v in meta.items()}
    if extra_meta:
        set_payload.update({f"meta.{k}": v for k, v in extra_meta.items()})

    probed_dur = 0
    if probed:
        try:
            probed_dur = int(probed.get("duration") or 0)
        except (TypeError, ValueError):
            probed_dur = 0
    if probed_dur > 0:
        set_payload["duration"] = probed_dur
    else:
        duration = getattr(media, "duration", None)
        if duration:
            set_payload["duration"] = int(duration)

    if current_type is not None:
        true_type = media_true_type(media)
        if true_type != current_type:
            set_payload["file_type"] = true_type

    unset_fields = ["meta.err"]
    if clear_resolution_failure:
        unset_fields.extend(
            [RESOLUTION_FAILURE_FIELD, PROBE_ERROR_FIELD, RESOLUTION_MANUAL_FIELD]
        )
    if repair and not clear_resolution_failure:
        # A metadata-only refresh must not replace already checked dimensions
        # with Telegram attributes on this record or its mirrors.
        set_payload.pop("meta.w", None)
        set_payload.pop("meta.h", None)
    guard = NO_ADMIN_QUALITY if repair and clear_resolution_failure else {}
    result = await col.update_one(
        {"_id": file_id, **guard},
        {"$set": set_payload, "$unset": {key: "" for key in unset_fields}},
    )
    if repair and not result.matched_count:
        return None
    await propagate_file_fields(
        file_id,
        set_fields=set_payload,
        guard=guard,
        unset_fields=unset_fields,
        skip_collections=[col],
        strict=repair,
    )
    return meta


def _prepare_file_fields(media, probed=None, *, file_id=None):
    file_id = file_id or unpack_new_file_id(media.file_id)
    if not file_id:
        return None, None, None

    f_name = re.sub(
        r"@\w+|(_|\-|\.|\+)", " ", str(getattr(media, "file_name", None) or "")
    ).strip()
    caption = re.sub(
        r"@\w+|(_|\-|\.|\+)", " ", str(getattr(media, "caption", None) or "")
    ).strip()
    file_type = media_true_type(media)

    probed_dur = 0
    if probed:
        try:
            probed_dur = int(probed.get("duration") or 0)
        except (TypeError, ValueError):
            probed_dur = 0
    duration = probed_dur if probed_dur > 0 else int(getattr(media, "duration", 0) or 0)
    meta = build_media_meta(media, probed)

    # Indexing provides display hints only. Verification belongs to repair.
    if not (probed and probed.get("w") and probed.get("h")) and should_probe_media(
        media, getattr(media, "file_name", "") or ""
    ):
        meta["v"] = 1

    fields = {
        RESOLUTION_POLICY_FIELD: 1,
        "file_ref": media.file_id,
        "file_name": f_name,
        "file_size": getattr(media, "file_size", None) or 0,
        "file_type": file_type,
        "duration": duration,
        "meta": meta,
    }
    # Only new inserts use these fields. Existing custom posters stay intact.
    thumb = best_thumbnail_id(media)
    if thumb:
        fields["thumb_url"] = "TG_ID:" + thumb
    return file_id, fields, (caption if (USE_CAPTION_FILTER and caption) else "")


_recent_pages = LRU(16)
_recent_positions = LRU(256)
_recent_generation = 0


def invalidate_recent():
    global _recent_generation
    _recent_generation += 1
    _recent_pages.clear()
    _recent_positions.clear()


def _changes_library(operation):
    @wraps(operation)
    async def wrapped(*args, **kwargs):
        try:
            return await operation(*args, **kwargs)
        finally:
            invalidate_recent()

    return wrapped


def stored_thumbnail_fields(message):
    """Only storage-channel photos qualify as permanent, not index previews."""
    photo = getattr(message, "photo", None)
    sizes = getattr(photo, "sizes", None)
    photo_id = getattr(photo, "file_id", None) or (
        getattr(sizes[-1], "file_id", None) if sizes else None
    )
    if photo_id:
        return {"thumb_url": f"TG_ID:{photo_id}", "is_thumb_permanent": True}
    return None


def best_thumbnail_id(media):
    choices = (
        t
        for t in getattr(media, "thumbs", None) or ()
        if isinstance(getattr(t, "file_id", None), str)
        and len(t.file_id.strip()) > 20
        and "NO_THUMB" not in t.file_id
    )
    best = max(
        choices,
        default=None,
        key=lambda t: (getattr(t, "width", 0) or 0) * (getattr(t, "height", 0) or 0),
    )
    return best.file_id.strip() if best else None


_probe_resume_at = 0.0
_probe_all = os.getenv("INDEX_PROBE_ALL", "").lower() in ("1", "true", "yes")


async def _index_probe(client, media):
    global _probe_resume_at
    name = getattr(media, "file_name", None) or ""
    if not client or not should_probe_media(media, name):
        return None
    if not _probe_all and all(
        getattr(media, k, 0) for k in ("width", "height", "duration")
    ):
        return None
    if time.monotonic() < _probe_resume_at or getattr(temp, "CANCEL", False):
        return None
    try:
        return await asyncio.wait_for(
            probe_telegram_file(
                client,
                media.file_id,
                file_size=getattr(media, "file_size", None) or 0,
                file_name=name,
                head_mb=1,
                tail_mb=2,
            ),
            timeout=12,
        )
    except FloodWait as exc:
        _probe_resume_at = max(_probe_resume_at, time.monotonic() + exc.value + 1)
    except Exception:
        logger.debug("Index probe deferred to repair", exc_info=True)
    return None


async def _index_retry(operation):
    try:
        return await operation()
    except Exception:
        logger.warning("Retrying index database operation", exc_info=True)
        await asyncio.sleep(0.4)
        return await operation()


@_changes_library
async def save_files_batch(medias, collection_type="primary", *, client=None):
    """Only mirror confirmed source records. Replaying a batch never replaces edits."""
    col = FILE_COLLECTIONS[collection_type]
    unique = {}
    errors = duplicate = 0
    for media in medias:
        try:
            fid = unpack_new_file_id(media.file_id)
            if not fid:
                raise ValueError("Missing file ID")
            if fid in unique:
                duplicate += 1
            else:
                unique[fid] = media
        except Exception:
            errors += 1
            logger.warning("Invalid index file ID", exc_info=True)
    if not unique:
        return 0, duplicate, errors

    async def read_source():
        return {d["_id"]: d async for d in col.find({"_id": {"$in": list(unique)}})}

    async def other_copies(other):
        # A file indexed into another source keeps its original eligibility.
        # Fetch only policy and visibility, in the same batched lookup.
        query = {"_id": {"$in": list(unique)}}
        projection = {
            "_id": 1,
            "master_hidden": 1,
            RESOLUTION_POLICY_FIELD: 1,
            "thumb_url": 1,
            RETRY_FIELD: 1,
            RESOLUTION_FAILURE_FIELD: 1,
            ERROR_FIELD: 1,
        }
        return [doc async for doc in other.find(query, projection)]

    try:
        others = [other for other in FILE_COLLECTIONS.values() if other is not col]
        existing, *copies = await asyncio.gather(
            _index_retry(read_source),
            *(
                _index_retry(lambda other=other: other_copies(other))
                for other in others
            ),
        )
        hidden = {d["_id"] for batch in copies for d in batch if d.get("master_hidden")}
        legacy = {
            d["_id"]
            for batch in copies
            for d in batch
            if has_legacy_poster(d) and not has_repair_failure(d)
        }
        legacy.difference_update(
            d["_id"] for batch in copies for d in batch if has_repair_failure(d)
        )
    except Exception:
        logger.exception("Index lookup failed")
        return 0, duplicate, errors + len(unique)
    duplicate += len(existing)
    pending = {}
    slots = asyncio.Semaphore(2)
    now = time.time()
    deadline = time.monotonic() + 12

    async def prepare(fid, media):
        try:
            probe = None
            if fid not in legacy:
                async with slots:
                    if time.monotonic() < deadline:
                        probe = await _index_probe(client, media)
            _, fields, caption = _prepare_file_fields(media, probe, file_id=fid)
            if fid in legacy:
                fields.pop(RESOLUTION_POLICY_FIELD)
            doc = {"_id": fid, **fields, "added_on": now}
            if caption:
                doc["caption"] = caption
            if fid in hidden:
                doc["master_hidden"] = True
            pending[fid] = doc
        except Exception:
            logger.warning("Could not prepare index record", exc_info=True)

    await asyncio.gather(
        *(prepare(k, m) for k, m in unique.items() if k not in existing)
    )
    errors += len(unique) - len(existing) - len(pending)
    confirmed = dict(existing)
    for attempt in range(2):
        if not pending:
            break
        try:
            await col.bulk_write(
                [InsertOne(d) for d in pending.values()], ordered=False
            )
            confirmed.update(pending)
            pending.clear()
        except Exception:
            # An unordered write can partially succeed, even on a network timeout.
            logger.warning("Checking index batch after write error", exc_info=True)
            try:
                actual = await _index_retry(read_source)
            except Exception:
                logger.exception("Cannot confirm source writes")
                break
            for fid in pending.keys() & actual.keys():
                confirmed[fid] = actual[fid]
                del pending[fid]
            if pending and not attempt:
                await asyncio.sleep(0.4)
    errors += len(pending)
    saved = len(confirmed) - len(existing)
    if collection_type != "master" and confirmed:

        async def mirror():
            docs = [doc for fid, doc in confirmed.items() if fid not in hidden]
            await _insert_missing_into_master(docs, tag=collection_type, strict=True)

        try:
            await _index_retry(mirror)
        except Exception:
            logger.exception("Source saved but Master sync failed")
            errors += 1
    return saved, duplicate, errors


_MASTER_SYNC_STATE = {"running": False}


def is_master_sync_running():
    return bool(_MASTER_SYNC_STATE.get("running"))


@_changes_library
async def sync_master_collection(batch_size=500):
    mcol = _master_col()
    if mcol is None:
        return None
    if _MASTER_SYNC_STATE.get("running"):
        return {"error": "already running"}
    _MASTER_SYNC_STATE["running"] = True
    stats = dict(scanned=0, copied=0, existing=0, errors=0, hidden=0, unconfirmed=0)
    sources = source_file_collections()

    async def sync_batch(name, batch):
        stats["scanned"] += len(batch)
        ids = [doc["_id"] for doc in batch if not doc.get("master_hidden")]

        async def hidden_in(other):
            return {
                d["_id"]
                async for d in other.find(
                    {"_id": {"$in": ids}, "master_hidden": True}, {"_id": 1}
                )
            }

        async def mirror():
            blocked = await asyncio.gather(
                *(hidden_in(col) for key, col in sources.items() if key != name)
            )
            hidden = set().union(*blocked)
            visible = [
                d
                for d in batch
                if not d.get("master_hidden") and d["_id"] not in hidden
            ]
            count = await _insert_missing_into_master(visible, tag=name, strict=True)
            return len(visible), count

        try:
            visible, copied = await _index_retry(mirror)
        except Exception:
            stats["errors"] += 1
            stats["unconfirmed"] += len(batch)
            logger.exception("Master batch failed for %s", name)
            return
        stats["hidden"] += len(batch) - visible
        stats["copied"] += copied
        stats["existing"] += visible - copied

    try:
        for name, col in sources.items():
            buf = []
            try:
                async for doc in col.find({}).batch_size(batch_size):
                    buf.append(doc)
                    if len(buf) >= batch_size:
                        await sync_batch(name, buf)
                        buf = []
            except Exception:
                logger.exception("Master scan interrupted for %s", name)
                stats["errors"] += 1
            if buf:
                await sync_batch(name, buf)
        # Existing mirrors receive their source tags in the same bulk pass.
        logger.info(
            "🌟 Master sync done: scanned=%s copied=%s existing=%s errors=%s",
            stats["scanned"],
            stats["copied"],
            stats["existing"],
            stats["errors"],
        )
        return stats
    finally:
        _MASTER_SYNC_STATE["running"] = False


async def master_needs_backfill():
    mcol = _master_col()
    if mcol is None:
        return False
    try:
        if await mcol.estimated_document_count():
            return bool(
                await mcol.count_documents({"sources": {"$exists": False}}, limit=1)
            )
        counts = await asyncio.gather(
            *(
                col.estimated_document_count()
                for col in source_file_collections().values()
            )
        )
        return any(counts)
    except Exception:
        return False


async def propagate_file_fields(
    file_id,
    set_fields=None,
    unset_fields=None,
    guard=None,
    skip_collections=(),
    strict=False,
):
    upd = {}
    clean_set = {k: v for k, v in (set_fields or {}).items()}
    if clean_set:
        upd["$set"] = clean_set
    if unset_fields:
        upd["$unset"] = {k: "" for k in unset_fields}
    if not upd:
        return
    skip_items = tuple(skip_collections)
    skip = {str(name).lower() for name in skip_items}
    for cname, col in FILE_COLLECTIONS.items():
        if (
            cname in skip
            or str(col.name).lower() in skip
            or any(item is col for item in skip_items)
        ):
            continue
        flt = {"_id": file_id}
        if guard:
            flt.update(guard)
        try:
            await col.update_one(flt, upd)
        except Exception:
            logger.warning("File field propagate failed (%s)", cname, exc_info=True)
            if strict:
                raise


async def propagate_file_edit(
    file_id, *, name=None, caption=None, quality=None, clear_quality=False
):
    set_fields = {}
    if name is not None:
        set_fields["file_name"] = name
    if caption is not None:
        set_fields["caption"] = caption
    if quality:
        set_fields["quality_override"] = quality
    await propagate_file_fields(
        file_id,
        set_fields=set_fields or None,
        unset_fields=["quality_override"] if clear_quality else None,
    )


ALLOWED_SHORT = {
    "hd",
    "4k",
    "3d",
    "8k",
    "5.1",
    "7.1",
    "kg",
    "rr",
    "uhd",
    "hevc",
    "x265",
    "x264",
}


def _build_regex(query: str):
    query = " ".join(query.split())
    if not query:
        return None
    q_lower = query.lower()

    if len(query) < 2 or (len(query) == 2 and q_lower not in ALLOWED_SHORT):
        return None
    if " " not in query:
        raw = r"(\b|[\.\+\-_])" + re.escape(query) + r"(\b|[\.\+\-_])"
    else:
        raw = re.escape(query).replace(r"\ ", r".*[\s\.\+\-_]")

    try:
        return re.compile(raw, flags=re.IGNORECASE)
    except Exception:
        return re.compile(re.escape(query), flags=re.IGNORECASE)


FILE_PROJECTION = {
    "_id": 1,
    "file_name": 1,
    "file_size": 1,
    "file_type": 1,
    "file_ref": 1,
    "caption": 1,
    "thumb_url": 1,
    "thumb_revision": 1,
    "duration": 1,
    "duration_seconds": 1,
    "meta": 1,
    "quality_override": 1,
    "group_id": 1,
    "group_auto_excluded": 1,
}
FILE_PROJECTION_SCORED = {**FILE_PROJECTION, "score": {"$meta": "textScore"}}

_FILENAME_RES_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d{3,4})[x×](\d{3,4})(?![A-Za-z0-9])", re.IGNORECASE
)
_FILENAME_QUALITY_RE = re.compile(
    r"(?<![A-Za-z0-9])((?:240|360|480|540|576|720|1080|1440|2160|4320)\s*p|[48]k|uhd)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_RES_MIN_W, _RES_MAX_W = 320, 7680
_RES_MIN_H, _RES_MAX_H = 200, 4320


def get_resolution_text(width, height, file_name=""):
    try:
        w = int(width or 0)
        h = int(height or 0)
    except (TypeError, ValueError, OverflowError):
        w = h = 0

    if w > 0 and h > 0:
        return f"{w}×{h}"

    if file_name:
        m = _FILENAME_RES_RE.search(str(file_name))
        if m:
            fw, fh = int(m.group(1)), int(m.group(2))
            if _RES_MIN_W <= fw <= _RES_MAX_W and _RES_MIN_H <= fh <= _RES_MAX_H:
                return f"{fw}×{fh}"
        m = _FILENAME_QUALITY_RE.search(str(file_name))
        if m:
            value = re.sub(r"\s+", "", m.group(1)).lower()
            return value.upper() if value.endswith("k") or value == "uhd" else value
    return ""


def doc_resolution_text(doc):
    meta = doc.get("meta") or {}
    return get_resolution_text(
        meta.get("w", 0), meta.get("h", 0), doc.get("file_name", "")
    )


def _strict_text_query(raw_query: str) -> str:
    clean = (raw_query or "").replace('"', "").replace("'", "").strip()
    words = clean.split()
    return " ".join(f'"{w}"' for w in words)


def build_query_filter(raw_query: str, regex, lang=None):
    strict_query = _strict_text_query(raw_query)
    if strict_query:
        flt = {"$text": {"$search": strict_query}}
        if lang:
            flt = {"$and": [flt, {"file_name": re.compile(lang, re.IGNORECASE)}]}
        return flt, True

    if regex:
        flt = (
            {"$or": [{"file_name": regex}, {"caption": regex}]}
            if USE_CAPTION_FILTER
            else {"file_name": regex}
        )
        if lang:
            flt = {"$and": [flt, {"file_name": re.compile(lang, re.IGNORECASE)}]}
        return flt, False

    return None, False


def _apply_group_filter(flt, exclude_grouped=False, grouped_only=False):
    if exclude_grouped:
        return {"$and": [flt, {"group_id": {"$exists": False}}]}
    if grouped_only:
        return {"$and": [flt, {"group_id": {"$exists": True}}]}
    return flt


def _tag_docs(docs, col_name: str):
    for doc in docs:
        doc["file_id"] = doc["_id"]
        doc["source_col"] = col_name
    return docs


def text_index_unavailable(error):
    # NotImplementedError is raised by database adapters without text search.
    return isinstance(error, NotImplementedError) or (
        isinstance(error, OperationFailure) and error.code in (27, 291)
    )


async def _search(
    col,
    raw_query,
    regex,
    offset,
    limit,
    lang=None,
    bypass_count=False,
    exclude_grouped=False,
    grouped_only=False,
    cached_total=None,
    *,
    plans=None,
    base=None,
    count_skipped=False,
):
    """Run one source of a bot, dashboard, profile or Mini App search.

    Keep the chosen text/regex ordering per source for all batches of a page.
    Only a missing text index or a genuinely empty text search needs a fallback.
    """
    plans = {} if plans is None else plans
    source = col.name.lower()
    if "_tags" not in plans:
        plans["_tags"] = await group_tag_gids(raw_query, regex) if raw_query else []
    tags = plans["_tags"]
    by_number = is_group_id_query(raw_query)

    def plan(query, scored):
        if by_number or tags:
            clause = {"group_id": {"$in": tags}}
            query = clause if by_number or not query else {"$or": [query, clause]}
            scored = False
        if query:
            query = _apply_group_filter(query, exclude_grouped, grouped_only)
        return query, scored

    async def read(query, scored):
        if not query:
            return []
        fields = FILE_PROJECTION_SCORED if scored else FILE_PROJECTION
        order = (
            [("score", {"$meta": "textScore"}), ("_id", -1)]
            if scored
            else [("_id", -1)]
        )
        return (
            await col.find(query, fields)
            .sort(order)
            .skip(offset)
            .limit(limit)
            .to_list(length=limit)
        )

    async def has_text(query):
        return bool(await col.find(query, {"_id": 1}).limit(1).to_list(length=1))

    if source in plans:
        query, scored = plans[source]
        docs = await read(query, scored)
    else:
        initial, text = (
            base if base is not None else build_query_filter(raw_query, regex, lang)
        )
        query, scored = plan(initial, text)
        try:
            # A tag hit can mask an empty text result. Keep filename matches
            # alongside the independently matched groups in that case.
            fallback = (
                text and not by_number and bool(tags) and not await has_text(initial)
            )
            if not fallback:
                docs = await read(query, scored)
                fallback = (
                    scored and not docs and (not offset or not await has_text(query))
                )
        except (OperationFailure, NotImplementedError) as exc:
            if not text or by_number or not text_index_unavailable(exc):
                raise
            fallback = True
            cached_total = None
        if fallback:
            query, scored = plan(*build_query_filter("", regex, lang))
            docs = await read(query, scored)
        plans[source] = query, scored

    count = 0
    if docs and not bypass_count:
        if cached_total is not None:
            count = cached_total
        elif len(docs) < limit:
            count = offset + len(docs)
        else:
            count = await col.count_documents(query)
    elif not docs and offset and count_skipped and query:
        count = await col.count_documents(query)
    return _tag_docs(docs, source), count


async def ordered_search_page(
    sources,
    term,
    regex,
    offset,
    limit,
    *,
    plans=None,
    base=None,
    lang=None,
    exclude_grouped=False,
    grouped_only=False,
):
    """Read one extra result to detect the end without counting every source."""
    plans = {} if plans is None else plans
    rows = []
    skip = offset
    for index, col in enumerate(sources):
        take = limit + 1 - len(rows)
        docs, skipped = await _search(
            col,
            term,
            regex,
            skip,
            take,
            lang,
            True,
            exclude_grouped,
            grouped_only,
            plans=plans,
            base=base,
            count_skipped=index + 1 < len(sources),
        )
        rows.extend(docs)
        if len(rows) > limit:
            return rows[:limit], offset + limit
        skip = 0 if docs else max(0, skip - skipped)
    return rows, ""


async def get_search_results(
    query,
    max_results,
    offset=0,
    lang=None,
    collection_type="primary",
    bypass_count=False,
    cached_counts=None,
    counts_out=None,
    exclude_grouped=False,
    grouped_only=False,
):
    if collection_type == "all" and _master_col() is not None:
        collection_type = "master"
    term = str(query or "").strip()
    if not term:
        return [], "", 0, collection_type
    regex = _build_regex(term)
    offset = max(0, offset)
    combined = collection_type == "all"
    sources = (
        (primary, cloud, archive)
        if combined
        else (FILE_COLLECTIONS.get(collection_type, primary),)
    )
    actual = "All" if collection_type == "master" else collection_type.capitalize()
    options = dict(
        lang=lang, exclude_grouped=exclude_grouped, grouped_only=grouped_only
    )
    if bypass_count:
        rows, nxt = await ordered_search_page(
            sources, term, regex, offset, max_results, **options
        )
        total = offset + len(rows) + bool(nxt)
        if combined:
            found = {row["source_col"].capitalize() for row in rows}
            actual = "All" if len(found) > 1 else next(iter(found), "None")
        return rows, nxt, total, actual

    counts = dict(cached_counts or {})
    if not combined:
        rows, total = await _search(
            sources[0],
            term,
            regex,
            offset,
            max_results,
            cached_total=counts.get(collection_type),
            **options,
        )
        counts = {collection_type: total}
    else:
        # Legacy databases with no Master still page across three collections.
        # Keep the initial reads for page one and reuse counts on subsequent pages.
        plans = {"_tags": await group_tag_gids(term, regex)}
        initial = {}
        if not all(col.name.lower() in counts for col in sources):
            pages = await asyncio.gather(
                *(
                    _search(col, term, regex, 0, max_results, plans=plans, **options)
                    for col in sources
                )
            )
            counts = {}
            for col, (page, count) in zip(sources, pages):
                initial[col.name] = page
                counts[col.name.lower()] = count
        found = [c.name for c in sources if counts[c.name.lower()]]
        actual = "All" if len(found) > 1 else (found[0] if found else "None")
        total = sum(counts[c.name.lower()] for c in sources)
        rows, skip = [], offset
        for col in sources:
            count = counts[col.name.lower()]
            if skip >= count:
                skip -= count
                continue
            take = max_results - len(rows)
            if not skip and col.name in initial:
                docs = initial[col.name][:take]
            else:
                docs, _ = await _search(
                    col,
                    term,
                    regex,
                    skip,
                    take,
                    plans=plans,
                    bypass_count=True,
                    **options,
                )
            rows.extend(docs)
            if len(rows) >= max_results:
                break
            skip = 0
    if counts_out is not None:
        counts_out.update(counts)
    nxt = offset + max_results
    return rows, (nxt if nxt < total else ""), total, actual


_SPELL_CANDIDATES_PER_COLLECTION = 50
_SPELL_MAX_VERIFICATIONS = 12
_SPELL_MAX_TIME_MS = 1200
_SPELL_LOOKUP_GATES = weakref.WeakKeyDictionary()


async def get_db_spell_suggestions(query, limit=5, collection_type="all"):
    if collection_type == "all" and _master_col() is not None:
        collection_type = "master"
    loop = asyncio.get_running_loop()
    gate = _SPELL_LOOKUP_GATES.get(loop)
    if gate is None:
        gate = _SPELL_LOOKUP_GATES[loop] = asyncio.Semaphore(2)
    if gate.locked():
        return []
    async with gate:
        try:
            return await asyncio.wait_for(
                _find_db_spell_suggestions(query, limit, collection_type), timeout=8
            )
        except asyncio.TimeoutError:
            logger.warning("Spell suggestion lookup timed out")
            return []


async def _find_db_spell_suggestions(query, limit, collection_type):
    q = str(query or "").strip()
    words = spelling.tokenize(q, 8)
    if not words or len(q) > 120 or limit <= 0:
        return []
    limit = min(limit, 5)
    cols = (
        [primary, cloud, archive]
        if collection_type == "all"
        else [COLLECTIONS.get(collection_type, primary)]
    )
    text_query = " ".join(words)
    fragments = spelling.fragments(words)

    async def candidates_from(col, use_text):
        try:
            if use_text:
                cursor = col.find(
                    {"$text": {"$search": text_query}},
                    {"file_name": 1, "score": {"$meta": "textScore"}},
                )
                cursor = cursor.sort([("score", {"$meta": "textScore"})])
            else:
                cursor = col.find(
                    {
                        "$or": [
                            {"file_name": re.compile(re.escape(part), re.IGNORECASE)}
                            for part in fragments
                        ]
                    },
                    {"file_name": 1},
                )
            return (
                await cursor.limit(_SPELL_CANDIDATES_PER_COLLECTION)
                .max_time_ms(_SPELL_MAX_TIME_MS)
                .to_list(length=_SPELL_CANDIDATES_PER_COLLECTION)
            )
        except Exception as exc:
            logger.warning("Spell candidate lookup failed in %s: %s", col.name, exc)
            return []

    tasks = [candidates_from(col, True) for col in cols]
    if fragments:
        tasks.extend(candidates_from(col, False) for col in cols)
    rows = await asyncio.gather(*tasks)
    ranked, seen = [], set()
    examined = 0
    for row in rows:
        for doc in row:
            examined += 1
            if examined % 5 == 0:
                await asyncio.sleep(0)
            name = doc.get("file_name")
            if not isinstance(name, str):
                continue
            title = re.sub(r"\s+", " ", name).strip()
            key = title.casefold()
            if not title or key in seen or key == q.casefold():
                continue
            seen.add(key)
            score = spelling.score(words, title)
            if score:
                ranked.append((score, title))
    ranked.sort(key=lambda item: (-item[0], item[1].casefold()))

    async def searchable(title):
        try:
            files, _, _, _ = await get_search_results(
                title, 1, 0, collection_type=collection_type, bypass_count=True
            )
            return bool(files)
        except Exception as exc:
            logger.warning("Spell suggestion verification failed: %s", exc)
            return False

    verified = []
    candidates = [title for _, title in ranked[:_SPELL_MAX_VERIFICATIONS]]
    for offset in range(0, len(candidates), 3):
        batch = candidates[offset : offset + 3]
        checks = await asyncio.gather(*(searchable(title) for title in batch))
        verified.extend(title for title, ok in zip(batch, checks) if ok)
        if len(verified) >= limit:
            break
    return verified[:limit]


def _after_recent(position):
    if position is None:
        return {}
    when, fid = position
    return {
        "$or": [
            {"added_on": {"$lt": when}},
            {"added_on": when, "_id": {"$lt": fid}},
            {"added_on": None},
        ]
    }


async def get_recent_files(
    max_results,
    offset=0,
    collection_type="all",
    *,
    cache_first=False,
    ordered_sources=None,
):
    """Merge the Mini App timeline or preserve the dashboard's source order."""
    if ordered_sources is not None:
        named = ordered_sources
    elif collection_type == "all" and _master_col() is None:
        named = {"primary": primary, "cloud": cloud, "archive": archive}
    else:
        name = "master" if collection_type == "all" else collection_type
        named = {name: COLLECTIONS.get(name, primary)}
    sources = tuple(named.values())
    timeline = len(named) > 1 and ordered_sources is None
    proj = {**FILE_PROJECTION, "added_on": 1}
    # Numeric offsets remain valid for old clients and arbitrary jumps.
    # A sequential request resumes each source after its last emitted document.
    generation = _recent_generation
    key = (timeline, max_results, tuple((name, id(col)) for name, col in named.items()))
    now = time.monotonic()
    if cache_first and not offset and key in _recent_pages:
        expiry, snapshot = _recent_pages[key]
        if expiry > now:
            return deepcopy(snapshot)
    positions = {}
    skip = offset
    if offset and (key, offset) in _recent_positions:
        expiry, saved = _recent_positions[key, offset]
        if expiry > now:
            positions = saved.copy()
            skip = 0

    if timeline:
        take = skip + max_results + 1
        # Deep numeric offsets need only ordering keys for skipped records.
        compact = skip >= 4 * max_results
        fields = {"_id": 1, "added_on": 1} if compact else proj

        async def read(col):
            cursor = (
                col.find(_after_recent(positions.get(col.name.lower())), fields)
                .sort(RECENT_ORDER)
                .limit(take)
            )
            return _tag_docs(await cursor.to_list(length=take), col.name.lower())

        batches = await asyncio.gather(*(read(col) for col in sources))
        ordered = merge(
            *batches,
            key=lambda d: (d.get("added_on") or 0, str(d["_id"])),
            reverse=True,
        )
        docs = list(islice(ordered, skip, take))
        if compact:

            async def load_page(col):
                name = col.name.lower()
                ids = [d["_id"] for d in docs[:max_results] if d["source_col"] == name]
                if not ids:
                    return {}
                rows = await col.find({"_id": {"$in": ids}}, proj).to_list(
                    length=len(ids)
                )
                return {(name, d["_id"]): d for d in _tag_docs(rows, name)}

            pages = await asyncio.gather(*(load_page(col) for col in sources))
            lookup = {key: row for page in pages for key, row in page.items()}
            keys = [(d["source_col"], d["_id"]) for d in docs[:max_results]]
            page = [lookup[key] for key in keys if key in lookup]
        else:
            page = docs[:max_results]
    else:
        docs = []
        # For ordered sources only the last consumed source can have more rows.
        resume = next(iter(positions), None)
        for name, col in named.items():
            if resume and name != resume:
                continue
            resume = None
            take = max_results + 1 - len(docs)
            query = _after_recent(positions.get(name))
            cursor = col.find(query, proj).sort(RECENT_ORDER).skip(skip).limit(take)
            rows = await cursor.to_list(length=take)
            if not rows and skip:
                skip = max(0, skip - await col.count_documents(query))
                continue
            docs.extend(_tag_docs(rows, name))
            skip = 0
            if len(docs) > max_results:
                break
        page = docs[:max_results]

    nxt = offset + max_results if len(docs) > max_results else ""
    if generation == _recent_generation:
        if cache_first and not offset:
            _recent_pages[key] = (now + 3, deepcopy((page, nxt)))
        if (
            nxt
            and (not skip or not timeline)
            and all(isinstance(d.get("added_on"), (float, int)) for d in page)
        ):
            if not timeline:
                positions = {}
            for doc in page if timeline else page[-1:]:
                positions[doc["source_col"]] = (doc["added_on"], doc["_id"])
            _recent_positions[key, nxt] = (now + 60, positions)
    return page, nxt


async def _send_permanent_delete_backup(doc):
    """Best-effort channel copy after the selected record was permanently removed."""
    if not DELETE_CHANNEL:
        return
    if not getattr(temp, "BOT", None):
        logger.warning(
            "Delete channel copy skipped for %s: Telegram is unavailable",
            doc.get("_id"),
        )
        return
    file_ref = doc.get("file_ref")
    if not file_ref:
        logger.warning(
            "Delete channel copy skipped for %s: no Telegram file reference",
            doc.get("_id"),
        )
        return
    caption = doc.get("caption") or doc.get("file_name") or ""
    for attempt in range(2):
        try:
            await temp.BOT.send_cached_media(
                chat_id=DELETE_CHANNEL, file_id=file_ref, caption=caption
            )
            return
        except FloodWait as e:
            if attempt == 0:
                await asyncio.sleep(e.value)
            else:
                logger.warning(
                    "Delete channel copy failed for %s: Telegram flood wait",
                    doc.get("_id"),
                )
        except Exception as e:
            logger.warning(f"Delete channel copy failed for {doc.get('_id')}: {e}")
            return


async def _move_to_recycle(
    source_col,
    docs,
    deleted_by=None,
    group_snapshot=None,
    group_snapshots=None,
    entry_ids=None,
):
    """Save new bin entries without ever overwriting an earlier deleted version."""
    if not docs:
        return []
    now = int(time.time())
    payloads = []
    for original in docs:
        fid = original.get("_id")
        if fid is None:
            continue
        payloads.append(
            {
                "_id": ObjectId(),
                "source_col": source_col,
                "file_id": str(fid),
                "file_name": str(original.get("file_name") or ""),
                "deleted_at": now,
                "deleted_by": deleted_by,
                "original": original,
                "group_snapshot": (group_snapshots or {}).get(str(fid), group_snapshot),
            }
        )
    if not payloads:
        return []
    if entry_ids is not None:
        entry_ids.extend(p["_id"] for p in payloads)
    try:
        await recycle_bin.insert_many(payloads, ordered=False)
        return [p["original"]["_id"] for p in payloads]
    except Exception as e:
        # An unordered batch may have partly succeeded, including on timeout.
        # Only delete source records whose uniquely assigned bin entry exists.
        logger.warning(
            "Recycle Bin batch write incomplete for %s (%s)",
            source_col,
            type(e).__name__,
        )
        try:
            stored = {
                doc["_id"]
                async for doc in recycle_bin.find(
                    {"_id": {"$in": [p["_id"] for p in payloads]}}, {"_id": 1}
                )
            }
            return [p["original"]["_id"] for p in payloads if p["_id"] in stored]
        except Exception:
            logger.exception(
                "Could not verify Recycle Bin batch; no source files will be removed"
            )
            return []


async def _recycle_and_delete(
    source_col,
    col,
    flt,
    *,
    deleted_by=None,
    batch_size=200,
    collect_ids=None,
    expected=None,
    cleanup_results=None,
):
    deleted = failed = 0
    batch = []
    seen = set()

    async def flush():
        nonlocal batch, deleted, failed
        if not batch:
            return
        try:
            snapshots = {}
            batch_ids = {str(doc["_id"]) for doc in batch if doc.get("_id") is not None}
            async for group in groups.find({"file_ids": {"$in": list(batch_ids)}}):
                for fid in group.get("file_ids") or []:
                    if str(fid) in batch_ids:
                        snapshots.setdefault(str(fid), group)
            ids = await _move_to_recycle(
                source_col, batch, deleted_by, group_snapshots=snapshots
            )
            failed += len(batch) - len(ids)
            if ids:
                try:
                    originals = {doc["_id"]: doc for doc in batch}
                    operations = [
                        DeleteOne(
                            {
                                "_id": fid,
                                "$expr": {
                                    "$eq": ["$$ROOT", {"$literal": originals[fid]}]
                                },
                            }
                        )
                        for fid in ids
                    ]
                    res = await col.bulk_write(operations, ordered=False)
                except Exception:
                    # An unordered write may have partially succeeded; reconcile all
                    # candidates against live copies when the outcome is unknown.
                    if collect_ids is not None:
                        collect_ids.extend(ids)
                    if cleanup_results is not None:
                        cleanup_results.extend((source_col, fid) for fid in ids)
                    failed += len(ids)
                    logger.warning(
                        "Source deletion incomplete for %s; check bin and library",
                        source_col,
                        exc_info=True,
                    )
                else:
                    deleted += res.deleted_count
                    failed += len(ids) - res.deleted_count
                    try:
                        remaining = {
                            d["_id"]
                            async for d in col.find({"_id": {"$in": ids}}, {"_id": 1})
                        }
                        gone = [fid for fid in ids if fid not in remaining]
                    except Exception:
                        # Preserve reconciliation after an uncertain read, too,
                        # but do not remove source tags without verification.
                        gone = None
                        failed += 1
                        logger.warning(
                            "Could not verify source deletions for %s",
                            source_col,
                            exc_info=True,
                        )
                    reconcile = ids if gone is None else gone
                    if collect_ids is not None:
                        collect_ids.extend(reconcile)
                    if cleanup_results is not None:
                        cleanup_results.extend((source_col, fid) for fid in reconcile)
                    try:
                        await _pull_master_tags(gone or [], source_col, strict=True)
                    except Exception:
                        failed += 1
                        logger.warning(
                            "Master source tag cleanup failed for %s",
                            source_col,
                            exc_info=True,
                        )
        except Exception:
            failed += len(batch)
            logger.warning(
                "Could not prepare delete batch for %s", source_col, exc_info=True
            )
        finally:
            batch = []

    try:
        async for doc in col.find(flt):
            if expected is not None:
                fid = doc.get("_id")
                seen.add(fid)
                if fid not in expected or doc != expected[fid]:
                    failed += 1
                    continue
            batch.append(doc)
            if len(batch) >= batch_size:
                await flush()
        await flush()
    except Exception:
        failed += len(batch) + 1  # a read error can leave an unknown number unprocessed
        logger.warning(
            "Could not finish reading %s for deletion", source_col, exc_info=True
        )
    if expected is not None:
        failed += len(set(expected) - seen)
    return deleted, failed


async def preview_source_delete(
    query, collection_type, *, max_records=5000, max_bytes=8 * 1024 * 1024
):
    """Capture bounded, exact source records matching a literal name or search tag."""
    if collection_type not in ("primary", "cloud", "archive", "all"):
        raise ValueError("Invalid source collection.")
    query = str(query or "").strip()
    regex = _build_regex(query)
    if not regex or query == "*":
        raise ValueError("Enter a more specific search term.")
    flt = {"$or": [{"file_name": regex}, {"caption": regex}]}
    captured, count, size = {}, 0, 0
    for name, col in source_file_collections().items():
        if collection_type != "all" and name != collection_type:
            continue
        docs = []
        async for doc in col.find(flt):
            count += 1
            size += len(BSON.encode(doc))
            if count > max_records or size > max_bytes:
                raise ValueError(
                    "Too many matches to preview safely. Use a more specific search term."
                )
            docs.append(doc)
        if docs:
            captured[name] = docs
    return captured


async def execute_source_delete_preview(
    snapshot, deleted_by=None, *, cleanup_results=None
):
    """Recycle only unchanged source records captured in a confirmed preview."""
    deleted = failed = 0
    collected = []
    for name, docs in snapshot.items():
        col = source_file_collections().get(name)
        if col is None:
            failed += len(docs)
            continue
        for start in range(0, len(docs), 200):
            batch = docs[start : start + 200]
            expected = {doc["_id"]: doc for doc in batch}
            moved, skipped = await _recycle_and_delete(
                name,
                col,
                {"_id": {"$in": list(expected)}},
                deleted_by=deleted_by,
                collect_ids=collected,
                expected=expected,
                cleanup_results=cleanup_results,
            )
            deleted += moved
            failed += skipped
    try:
        await prune_master_orphans(collected, strict=True)
    except Exception:
        logger.exception("Master cleanup failed after confirmed delete")
        failed += 1
    return deleted, failed


@_changes_library
async def delete_files(
    query,
    collection_type="all",
    deleted_by=None,
    *,
    detailed=False,
    cleanup_results=None,
):
    deleted = failed = 0
    try:
        if collection_type == "master":
            return await hide_matching_files(
                query,
                deleted_by=deleted_by,
                detailed=detailed,
                cleanup_results=cleanup_results,
            )

        cols = [
            (name, col)
            for name, col in source_file_collections().items()
            if collection_type == "all" or name == collection_type
        ]
        collected = []
        if query == "*":
            flt = {}
        else:
            regex = _build_regex(str(query))
            if not regex:
                return (0, 0) if detailed else 0
            flt = {"file_name": regex}
        for name, col in cols:
            moved, skipped = await _recycle_and_delete(
                name,
                col,
                flt,
                deleted_by=deleted_by,
                collect_ids=collected,
                cleanup_results=cleanup_results,
            )
            deleted += moved
            failed += skipped
        await prune_master_orphans(collected, strict=True)
    except Exception as e:
        logger.error("delete_files error: %s", e)
        failed += 1
    return (deleted, failed) if detailed else deleted


@_changes_library
async def hide_from_master(file_id, deleted_by=None, *, expected_doc=None):
    try:
        mcol = _master_col()
        master_doc = await mcol.find_one({"_id": file_id}) if mcol is not None else None
        source_doc = None
        if master_doc is None:
            for col in source_file_collections().values():
                source_doc = await col.find_one({"_id": file_id})
                if source_doc:
                    break
        original = master_doc or source_doc
        if expected_doc is not None and original != expected_doc:
            return False
        if not original:
            return False
        group_snapshot = await groups.find_one({"file_ids": file_id})
        entry_ids = []
        saved = await _move_to_recycle(
            "master",
            [original],
            deleted_by,
            entry_ids=entry_ids,
            group_snapshot=group_snapshot,
        )
        if not saved:
            return False
        if mcol is not None and master_doc is not None:
            result = await mcol.delete_one(
                {"_id": file_id, "$expr": {"$eq": ["$$ROOT", {"$literal": master_doc}]}}
            )
            if not result.deleted_count:
                await recycle_bin.delete_one({"_id": entry_ids[0]})
                return False
        await propagate_file_fields(
            file_id,
            set_fields={"master_hidden": True},
            skip_collections=["master"],
            strict=True,
        )
        return True
    except Exception as e:
        logger.error(f"hide_from_master error: {e}")
        return False


@_changes_library
async def hide_matching_files(
    query, deleted_by=None, *, detailed=False, cleanup_results=None
):
    ids = []
    try:
        if query == "*":
            flt = {}
        else:
            regex = _build_regex(str(query))
            if not regex:
                return (0, 0) if detailed else 0
            flt = {"file_name": regex}
        for col in source_file_collections().values():
            async for doc in col.find(flt, {"_id": 1}):
                ids.append(doc["_id"])
    except Exception as e:
        logger.error(f"hide_matching_files lookup error: {e}")
        return (0, 1) if detailed else 0
    hidden = failed = 0
    for fid in dict.fromkeys(ids):
        if await hide_from_master(fid, deleted_by=deleted_by):
            hidden += 1
            if cleanup_results is not None:
                cleanup_results.append(("master", fid))
        else:
            failed += 1
    return (hidden, failed) if detailed else hidden


@_changes_library
async def delete_single_file(
    file_id, collection_type="primary", deleted_by=None, *, expected_doc=None
):
    try:
        if collection_type == "master":
            # An absent copy is not a failure, but failure to recycle an existing
            # copy must not be reported as a successful all-collection delete.
            names = [
                name
                for name, col in source_file_collections().items()
                if await col.find_one({"_id": file_id}, {"_id": 1})
            ]
            deleted_any = False
            failed = False
            for name in names:
                if await delete_single_file(file_id, name, deleted_by=deleted_by):
                    deleted_any = True
                else:
                    failed = True
            if failed:
                logger.warning(
                    "All-collection delete incomplete for %s; a copy remains", file_id
                )
                return False
            mcol = _master_col()
            if mcol is not None and not names:
                # Even a master-only orphan must enter the bin before removal.
                return await hide_from_master(file_id, deleted_by=deleted_by)
            if mcol is not None:
                # The per-copy orphan prune is best effort; verify the source
                # state and finish removing the derived master record here.
                for col in source_file_collections().values():
                    if await col.find_one({"_id": file_id}, {"_id": 1}):
                        return False
                await mcol.delete_one({"_id": file_id})
            return deleted_any

        col = COLLECTIONS.get(collection_type)
        if col is None:
            return False
        doc = await col.find_one({"_id": file_id})
        if not doc or (expected_doc is not None and doc != expected_doc):
            return False
        if collection_type in FILE_COLLECTIONS:
            group_snapshot = await groups.find_one({"file_ids": file_id})
            ids = await _move_to_recycle(
                collection_type, [doc], deleted_by, group_snapshot=group_snapshot
            )
            if not ids:
                return False
        res = await col.delete_one(
            {"_id": file_id, "$expr": {"$eq": ["$$ROOT", {"$literal": doc}]}}
        )
        if res.deleted_count and collection_type in source_file_collections():
            await _pull_master_tags([file_id], collection_type, strict=True)
            await prune_master_orphans([file_id], strict=True)
        return bool(res.deleted_count)
    except Exception as e:
        logger.error(f"delete_single_file error: {e}")
        return False


@_changes_library
async def permanently_delete_source_file(file_id, collection_type):
    """Remove only an active source record, leaving existing bin entries untouched."""
    try:
        col = source_file_collections().get(collection_type)
        if col is None:
            return False
        doc = await col.find_one({"_id": file_id})
        if not doc:
            return False
        result = await col.delete_one(
            {"_id": file_id, "$expr": {"$eq": ["$$ROOT", {"$literal": doc}]}}
        )
        if not result.deleted_count:
            return False
        # Reconcile the catalogue before a potentially slow Telegram request.
        # Even if that cleanup fails, the selected source record is already gone.
        try:
            await _pull_master_tags([file_id], collection_type, strict=True)
            await prune_master_orphans([file_id], strict=True)
        finally:
            try:
                await _send_permanent_delete_backup(doc)
            except Exception:
                logger.warning(
                    "Delete channel copy failed after permanent source delete",
                    exc_info=True,
                )
        return True
    except Exception:
        logger.exception(
            "Permanent source delete or cleanup failed for %s (%s)",
            file_id,
            collection_type,
        )
        return False


async def list_recycle_files(query="", offset=0, limit=24, collection="all"):
    limit = max(1, min(int(limit), 100))
    offset = max(0, int(offset))
    flt = {}
    q = str(query or "").strip()
    if q:
        flt["file_name"] = re.compile(re.escape(q), re.IGNORECASE)
    collection = str(collection or "all").lower()
    if collection in FILE_COLLECTIONS:
        flt["source_col"] = collection
    projection = {
        "source_col": 1,
        "file_id": 1,
        "file_name": 1,
        "deleted_at": 1,
        "deleted_by": 1,
        "original.file_name": 1,
        "original.file_size": 1,
        "original.thumb_url": 1,
        "original.group_id": 1,
        "original.file_ref": 1,
    }
    try:
        cursor = recycle_bin.find(flt, projection).sort(RECYCLE_ORDER)
        total, docs = await asyncio.gather(
            recycle_bin.count_documents(flt),
            cursor.skip(offset).limit(limit).to_list(length=limit),
        )
        return total, docs
    except Exception:
        logger.exception("list_recycle_files error")
        raise


async def recycle_file_count():
    try:
        return await recycle_bin.count_documents({})
    except Exception:
        logger.exception("recycle_file_count error")
        raise


async def _restore_group_membership(snapshot, original, fid):
    # A numeric group ID may have been reused while the file was in the bin.
    # Rejoin only the exact saved group instance, never a group guessed from group_id.
    fid = str(fid)
    owner = await groups.find_one({"file_ids": fid}, {"_id": 1})
    if owner:
        await propagate_file_fields(
            fid, set_fields={"group_id": str(owner["_id"])}, strict=True
        )
        return

    async def leave_ungrouped():
        await propagate_file_fields(fid, unset_fields=["group_id"], strict=True)

    if not snapshot or not snapshot.get("instance_id"):
        await leave_ungrouped()
        return
    gid, token = snapshot.get("_id"), snapshot["instance_id"]
    if gid in (None, "") or fid not in (snapshot.get("file_ids") or []):
        await leave_ungrouped()
        return

    existing = await groups.find_one({"_id": gid})
    if existing:
        if existing.get("instance_id") != token or fid in (
            existing.get("excluded") or []
        ):
            await leave_ungrouped()
            return
        add = {"file_ids": fid}
        if not any(
            item.get("id") == fid
            for item in (existing.get("files") or [])
            if isinstance(item, dict)
        ):
            add["files"] = {"id": fid, "name": str(original.get("file_name") or "")}
        result = await groups.update_one(
            {"_id": gid, "instance_id": token, "excluded": {"$ne": fid}},
            {"$addToSet": add},
        )
        if result.matched_count:
            await propagate_file_fields(
                fid,
                set_fields={"group_id": str(gid)},
                unset_fields=["group_auto_excluded"],
                strict=True,
            )
        else:
            await leave_ungrouped()
        return

    live = {fid}
    for member in snapshot.get("file_ids") or []:
        if str(member) == fid:
            continue
        if await groups.find_one({"file_ids": member}, {"_id": 1}):
            continue
        copies = [
            doc
            for col in source_file_collections().values()
            if (doc := await col.find_one({"_id": member}, {"group_auto_excluded": 1}))
        ]
        if copies and not any(doc.get("group_auto_excluded") for doc in copies):
            live.add(str(member))
    if len(live) < 2:
        await leave_ungrouped()
        return

    rebuilt = dict(snapshot)
    rebuilt["file_ids"] = [
        str(m) for m in (snapshot.get("file_ids") or []) if str(m) in live
    ]
    rebuilt["files"] = [
        f
        for f in (snapshot.get("files") or [])
        if isinstance(f, dict) and str(f.get("id")) in live
    ]
    if not any(str(f.get("id")) == fid for f in rebuilt["files"]):
        rebuilt["files"].append(
            {"id": fid, "name": str(original.get("file_name") or "")}
        )
    if rebuilt.get("episode_order"):
        rebuilt["episode_order"] = [
            str(x) for x in rebuilt["episode_order"] if str(x) in live
        ]
    for field in ("episode_labels", "quality_labels"):
        if rebuilt.get(field):
            rebuilt[field] = [x for x in rebuilt[field] if str(x.get("id")) in live]
    if str(rebuilt.get("thumb_fid") or "") not in live:
        rebuilt["thumb_fid"] = ""
        rebuilt["thumb_col"] = ""

    try:
        await groups.insert_one(rebuilt)
    except DuplicateKeyError:
        await leave_ungrouped()
        return
    for member in live:
        await propagate_file_fields(
            member,
            set_fields={"group_id": str(gid)},
            unset_fields=["group_auto_excluded"],
            strict=True,
        )


async def get_recycle_original(recycle_id):
    try:
        rid = ObjectId(str(recycle_id))
    except Exception:
        return None
    try:
        item = await recycle_bin.find_one({"_id": rid}, {"original": 1})
        return (item or {}).get("original") or None
    except Exception as e:
        logger.error(f"get_recycle_original error: {e}")
        return None


def _preserve_admin_thumb(restored, current):
    """Keep the active admin artwork when replacing an older recycle snapshot.

    Older web uploads already carry thumb_source=web; is_thumb_permanent alone
    cannot identify admin artwork because automatic repair also sets it.
    """
    if not current or not (
        current.get("thumb_admin_set") is True or current.get("thumb_source") == "web"
    ):
        return
    thumb = current.get("thumb_url")
    if not isinstance(thumb, str) or not thumb or thumb == "NO_THUMB":
        return
    for field in (
        "thumb_url",
        "thumb_revision",
        "thumb_source",
        "is_thumb_permanent",
        "thumb_admin_set",
    ):
        if field in current:
            restored[field] = current[field]
        else:
            restored.pop(field, None)
    restored.update(thumb_source="web", is_thumb_permanent=True, thumb_admin_set=True)


def _restore_revision(doc):
    """Opaque fingerprint for detecting a live record changed after confirmation."""
    return hashlib.sha256(BSON.encode(doc)).hexdigest()


def _restore_conflict(source_col, current):
    return {
        "ok": False,
        "conflict": True,
        "collection": source_col,
        "current_name": str(current.get("file_name") or "Untitled file"),
        "revision": _restore_revision(current),
        "error": "This file already exists in the original collection.",
    }


async def _replace_if_unchanged(col, current, replacement):
    # MongoDB checks the whole document and replaces it atomically. Never
    # overwrite a newer admin edit/index operation made after the confirmation.
    result = await col.replace_one(
        {"_id": current["_id"], "$expr": {"$eq": ["$$ROOT", {"$literal": current}]}},
        replacement,
    )
    return bool(result.matched_count)


async def _restore_source_mirror(restored, source_col, *, replace=False):
    mcol = _master_col()
    if mcol is None or restored.get("master_hidden"):
        return
    fid = restored["_id"]
    current = await mcol.find_one({"_id": fid})
    if current:
        if replace:
            mirror = dict(restored)
            mirror["sources"] = list(
                dict.fromkeys((current.get("sources") or []) + [source_col])
            )
            if not await _replace_if_unchanged(mcol, current, mirror):
                raise RuntimeError("Master changed while restoring")
        else:
            result = await mcol.update_one(
                {"_id": fid}, {"$addToSet": {"sources": source_col}}
            )
            if not result.matched_count:
                raise RuntimeError("Master changed while restoring")
    else:
        await mcol.insert_one({**restored, "sources": [source_col]})


# A short-lived bin-entry claim prevents concurrent restore/purge decisions from
# both acting on the same saved version. The lease recovers after process death.
_RESTORE_LEASE_SECONDS = 1800


def _unclaimed_bin_filter(rid):
    return {
        "_id": rid,
        "$or": [
            {"restore_lock": {"$exists": False}},
            {"restore_lock.expires": {"$lt": time.time()}},
        ],
    }


@_changes_library
async def restore_recycle_file(recycle_id, *, replace=False, revision=None):
    try:
        rid = ObjectId(str(recycle_id))
    except Exception:
        return {"ok": False, "error": "Invalid Recycle Bin ID."}
    claim = uuid.uuid4().hex
    acquired = False
    try:
        item = await recycle_bin.find_one_and_update(
            _unclaimed_bin_filter(rid),
            {
                "$set": {
                    "restore_lock": {
                        "token": claim,
                        "expires": time.time() + _RESTORE_LEASE_SECONDS,
                    }
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        if not item:
            return {
                "ok": False,
                "changed": True,
                "error": "This item is unavailable or another restore is in progress. Please refresh.",
            }
        acquired = True
        return await _restore_claimed_item(
            item, claim, replace=replace, revision=revision
        )
    except Exception as e:
        logger.error("restore_recycle_file error: %s", e)
        return {
            "ok": False,
            "error": "Could not complete restore. Check the library and Recycle Bin before retrying.",
        }
    finally:
        if acquired:
            try:
                await recycle_bin.update_one(
                    {"_id": rid, "restore_lock.token": claim},
                    {"$unset": {"restore_lock": ""}},
                )
            except Exception:
                logger.warning(
                    "Could not release recycle restore claim; it will expire",
                    exc_info=True,
                )


async def _restore_journal_mirror(restored, source_col, progress):
    """Complete a replace without overwriting a mirror changed during a retry."""
    mcol = _master_col()
    if mcol is None or restored.get("master_hidden"):
        return
    before, after = progress.get("mirror_before"), progress.get("mirror_after")
    current = await mcol.find_one({"_id": restored["_id"]})
    if current == after:
        return
    if current != before:
        raise RuntimeError("Master changed after the restore was confirmed")
    if before is None:
        await mcol.insert_one(after)
    elif not await _replace_if_unchanged(mcol, before, after):
        raise RuntimeError("Master changed while restoring")


def _restore_progress_matches(current, progress):
    if not current or current.get("_restore_pending") != progress.get("token"):
        return False
    actual = dict(current)
    actual.pop("_restore_pending", None)
    expected = dict(progress["restored"])
    # A fresh restore may have updated group metadata in an earlier attempt.
    # Preserve later group/visibility choices rather than mistaking them for
    # a different re-indexed record. All other fields must match exactly.
    if not progress.get("replacing"):
        for field in ("group_id", "group_auto_excluded", "master_hidden"):
            actual.pop(field, None)
            expected.pop(field, None)
    return actual == expected


async def _restore_claimed_item(item, claim, *, replace=False, revision=None):
    rid = item["_id"]
    try:
        source_col = str(item.get("source_col") or "")
        original = item.get("original") or {}
        fid = original.get("_id")
        if fid is None:
            return {"ok": False, "error": "The stored file record is incomplete."}
        if source_col not in FILE_COLLECTIONS:
            return {"ok": False, "error": "The original collection is no longer valid."}

        target = FILE_COLLECTIONS[source_col]
        current = await target.find_one({"_id": fid})
        progress = item.get("restore_progress")
        continuing = bool(progress and _restore_progress_matches(current, progress))
        # A saved plan is safe to resume before the source write only if the
        # original confirmed record still matches. No new copy is overwritten.
        prepared = bool(progress and not current and not progress.get("replacing"))
        prepared_replace = bool(
            progress
            and progress.get("replacing")
            and current == progress.get("previous")
        )
        if not (continuing or prepared or prepared_replace):
            if current and (not replace or revision != _restore_revision(current)):
                return _restore_conflict(source_col, current)
            if replace and not current:
                return {
                    "ok": False,
                    "changed": True,
                    "error": "The existing file changed or was removed. Refresh and try again.",
                }
            progress = None
        if not progress:
            restored = dict(original)
            restored.pop("_restore_pending", None)
            restored["_id"] = fid
            _preserve_admin_thumb(restored, current)
            if source_col == "master":
                restored.pop("master_hidden", None)
                sources = []
                for name, col in source_file_collections().items():
                    if await col.find_one({"_id": fid}, {"_id": 1}):
                        sources.append(name)
                restored["sources"] = sources or list(original.get("sources") or [])
            elif current:
                for field in ("master_hidden", "group_id", "group_auto_excluded"):
                    if field in current:
                        restored[field] = current[field]
                    else:
                        restored.pop(field, None)
            else:
                live_copies = []
                for name, col in source_file_collections().items():
                    if name != source_col:
                        doc = await col.find_one({"_id": fid}, {"master_hidden": 1})
                        if doc:
                            live_copies.append(doc)
                if live_copies:
                    if any(doc.get("master_hidden") for doc in live_copies):
                        restored["master_hidden"] = True
                    else:
                        restored.pop("master_hidden", None)
            progress = {
                "token": uuid.uuid4().hex,
                "restored": restored,
                "replacing": bool(current),
                "previous": current,
            }
            if (
                current
                and source_col != "master"
                and _master_col() is not None
                and not restored.get("master_hidden")
            ):
                before = await _master_col().find_one({"_id": fid})
                after = dict(restored)
                _preserve_admin_thumb(after, before)
                after["sources"] = list(
                    dict.fromkeys(((before or {}).get("sources") or []) + [source_col])
                )
                progress.update(mirror_before=before, mirror_after=after)
            saved = await recycle_bin.update_one(
                {
                    "_id": rid,
                    "restore_lock.token": claim,
                    "restore_lock.expires": {"$gt": time.time()},
                },
                {"$set": {"restore_progress": progress}},
            )
            if not saved.matched_count:
                raise RuntimeError("Restore claim expired before preparing the write")
            continuing = False
        restored = dict(progress["restored"])
        if not continuing:
            marked = {**restored, "_restore_pending": progress["token"]}
            if progress.get("replacing"):
                if not await _replace_if_unchanged(
                    target, progress["previous"], marked
                ):
                    return {
                        "ok": False,
                        "changed": True,
                        "error": "The existing file changed. Refresh and try again.",
                    }
            else:
                try:
                    await target.insert_one(marked)
                except DuplicateKeyError:
                    competing = await target.find_one({"_id": fid})
                    if competing:
                        return _restore_conflict(source_col, competing)
                    raise
        else:
            # Group or visibility may legitimately have changed since insertion.
            restored = dict(current)
            restored.pop("_restore_pending", None)

        claim_doc = await recycle_bin.find_one(
            {
                "_id": rid,
                "restore_lock.token": claim,
                "restore_lock.expires": {"$gt": time.time()},
            },
            {"_id": 1},
        )
        if not claim_doc:
            raise RuntimeError("Restore claim expired before finishing")
        if source_col == "master":
            await propagate_file_fields(
                fid,
                unset_fields=["master_hidden"],
                skip_collections=["master"],
                strict=True,
            )
        elif progress.get("replacing"):
            await _restore_journal_mirror(restored, source_col, progress)
        else:
            await _restore_source_mirror(restored, source_col, replace=False)
        if not progress.get("replacing") and not (
            continuing and restored.get("group_auto_excluded")
        ):
            await _restore_group_membership(item.get("group_snapshot"), original, fid)

        # Never finish an operation after the inserted record was independently
        # edited, removed or re-indexed during the restore.
        latest = await target.find_one({"_id": fid})
        if not _restore_progress_matches(latest, progress):
            if latest:
                return _restore_conflict(source_col, latest)
            return {
                "ok": False,
                "changed": True,
                "error": "The restored file changed or was removed. Check the collection.",
            }
        removed = await recycle_bin.delete_one(
            {
                "_id": rid,
                "restore_lock.token": claim,
                "restore_lock.expires": {"$gt": time.time()},
            }
        )
        if not removed.deleted_count:
            raise RuntimeError("Recycle Bin restore claim expired or was removed")
        try:
            await target.update_one(
                {"_id": fid, "_restore_pending": progress["token"]},
                {"$unset": {"_restore_pending": ""}},
            )
        except Exception:
            logger.warning(
                "Restored file marker cleanup failed; the file is still restored",
                exc_info=True,
            )
        result = {"ok": True, "collection": source_col}
        if progress.get("replacing"):
            result["replaced"] = True
        return result
    except Exception as e:
        logger.error("restore_recycle_file error: %s", e)
        return {
            "ok": False,
            "error": "Could not complete restore. Check the library and Recycle Bin before retrying.",
        }


async def purge_recycle_file(recycle_id, *, send_to_channel=True):
    try:
        rid = ObjectId(str(recycle_id))
    except Exception:
        return False
    try:
        item = await recycle_bin.find_one_and_delete(_unclaimed_bin_filter(rid))
        if not item:
            return False
        progress = item.get("restore_progress") or {}
        col = FILE_COLLECTIONS.get(item.get("source_col"))
        fid = (item.get("original") or {}).get("_id")
        if col is not None and fid is not None and progress.get("token"):
            try:
                await col.update_one(
                    {"_id": fid, "_restore_pending": progress["token"]},
                    {"$unset": {"_restore_pending": ""}},
                )
            except Exception:
                logger.warning("Could not clear a purged restore marker", exc_info=True)
        if send_to_channel:
            # Use the deleted bin snapshot, not a possibly re-indexed active copy.
            try:
                await _send_permanent_delete_backup(item.get("original") or {})
            except Exception:
                logger.warning(
                    "Delete channel copy failed after permanent bin purge",
                    exc_info=True,
                )
        return True
    except Exception as e:
        logger.error(f"purge_recycle_file error: {e}")
        return False


async def get_file_details(file_id):
    try:
        for col in [primary, cloud, archive]:
            doc = await col.find_one({"_id": file_id}, FILE_PROJECTION)
            if doc:
                doc["file_id"] = doc["_id"]
                return doc
        mcol = _master_col()
        if mcol is not None:
            doc = await mcol.find_one({"_id": file_id}, FILE_PROJECTION)
            if doc:
                doc["file_id"] = doc["_id"]
                return doc
        return None
    except Exception as e:
        logger.error(f"get_file_details error: {e}")
        return None


# file_ids is the authoritative ordered list; files stores searchable ID/name snapshots.
GROUP_PROJECTION = {
    "name": 1,
    "num": 1,
    "file_ids": 1,
    "files": 1,
    "auto_created": 1,
    "auto_keys": 1,
    "excluded": 1,
    "group_type": 1,
    "episode_order": 1,
    "episode_labels": 1,
    "quality_labels": 1,
    "episode_meta": 1,
    "actors": 1,
    "caption": 1,
    "thumb_fid": 1,
    "thumb_col": 1,
    "thumb_url": 1,
    "thumb_revision": 1,
    "updated_at": 1,
    "scanned_at": 1,
}


_GROUP_ID_QUERY = re.compile(r"^(?:\s*#\d+\s*[,;]?\s*)+$")

_GROUP_TAG_CACHE = LRU(500)
_group_tag_reads = {}
_GROUP_TAG_CACHE_TTL = 300
_group_tag_generation = 0


def invalidate_group_tag_cache():
    global _group_tag_generation
    _group_tag_generation += 1
    _GROUP_TAG_CACHE.clear()


async def group_tag_gids(raw_query, regex=None, limit=400):
    raw = str(raw_query or "").strip()
    if not raw:
        return []
    generation = _group_tag_generation
    cache_key = (raw.lower(), limit)
    now = time.monotonic()
    hit = _GROUP_TAG_CACHE.get(cache_key)
    if hit and hit[0] > now:
        return list(hit[1])

    key = (generation, cache_key)
    result = await shared_read(
        _group_tag_reads, key, _lookup_group_tags, raw, regex, limit
    )
    if result is None:
        return []
    if generation == _group_tag_generation:
        _GROUP_TAG_CACHE[cache_key] = (now + _GROUP_TAG_CACHE_TTL, result)
    return list(result)


def group_match_filter(regex, *, tags_only=False):
    fields = ("caption", "actors", "episode_meta.caption", "episode_meta.actors")
    if not tags_only:
        fields = ("name", "files.name", *fields)
    return {"$or": [{field: regex} for field in fields]}


async def _lookup_group_tags(raw, regex, limit):
    try:
        if _GROUP_ID_QUERY.match(raw):
            # Resolve the entire list in one indexed read. Prefer the displayed
            # number over legacy string IDs, preserving the order the user typed.
            numbers = {}
            for token in re.findall(r"#(\d+)", raw):
                try:
                    number = int(token)
                except ValueError:
                    continue
                if number <= 2**63 - 1:
                    numbers[number] = str(number)
            if not numbers:
                return []
            query = {
                "$or": [
                    {"num": {"$in": list(numbers)}},
                    {"_id": {"$in": list(numbers.values())}},
                ]
            }
            by_num, by_id = {}, set()
            async for row in groups.find(query, {"num": 1}):
                gid = str(row["_id"])
                by_id.add(gid)
                if row.get("num") in numbers:
                    by_num[row["num"]] = gid
            matches = (
                by_num.get(n, gid if gid in by_id else None)
                for n, gid in numbers.items()
            )
            return list(dict.fromkeys(gid for gid in matches if gid))
        if regex is None:
            regex = _build_regex(raw)
        if not regex:
            return []
        out, seen = [], set()

        def _add(doc):
            gid = str(doc.get("_id") or "")
            if gid and gid not in seen:
                seen.add(gid)
                out.append(gid)

        async def direct_tags():
            cur = groups.find(group_match_filter(regex, tags_only=True), {"_id": 1})
            return await cur.limit(limit).to_list(length=limit)

        async def actor_tags():
            try:
                acur = actors.find(
                    {"$or": [{"name": regex}, {"tags": regex}]}, {"name": 1}
                )
                names = [
                    a.get("name")
                    for a in await acur.limit(200).to_list(length=200)
                    if a.get("name")
                ]
                if names:
                    ecur = groups.find(
                        {
                            "$or": [
                                {"actors": {"$in": names}},
                                {"episode_meta.actors": {"$in": names}},
                            ]
                        },
                        {"_id": 1},
                    )
                    return await ecur.limit(limit).to_list(length=limit)
            except Exception as exc:
                logger.debug(f"group_tag_gids actor expansion failed: {exc}")
            return []

        # Independent direct-tag and actor lookups can run together. Preserve
        # direct matches first and keep actor lookup failures non-fatal.
        direct, expanded = await asyncio.gather(
            direct_tags(), actor_tags(), return_exceptions=True
        )
        if isinstance(direct, BaseException):
            raise direct
        if isinstance(expanded, BaseException):
            raise expanded
        for d in direct + expanded:
            _add(d)
        return out
    except Exception as e:
        logger.warning(f"group_tag_gids failed: {e}")
        return None


def is_group_id_query(raw_query) -> bool:
    return bool(_GROUP_ID_QUERY.match(str(raw_query or "").strip()))


async def search_groups(query, limit=600):
    raw = str(query or "").strip()
    if not raw:
        return []
    if is_group_id_query(raw):
        try:
            ids = await group_tag_gids(raw)
            if not ids:
                return []
            return (
                await groups.find({"_id": {"$in": ids}}, GROUP_PROJECTION)
                .limit(limit)
                .to_list(length=limit)
            )
        except Exception as e:
            logger.warning(f"search_groups id lookup failed: {e}")
            return None
    try:
        regex = _build_regex(raw)
        strict = _strict_text_query(raw)
        docs = []
        if strict:
            try:
                cur = groups.find(
                    {"$text": {"$search": strict}},
                    {**GROUP_PROJECTION, "score": {"$meta": "textScore"}},
                )
                cur = cur.sort([("score", {"$meta": "textScore"})]).limit(limit)
                docs = await cur.to_list(length=limit)
            except (OperationFailure, NotImplementedError) as exc:
                if not text_index_unavailable(exc):
                    raise
        if not docs and regex:
            docs = (
                await groups.find(group_match_filter(regex), GROUP_PROJECTION)
                .limit(limit)
                .to_list(length=limit)
            )
        try:
            tag_ids = await group_tag_gids(raw, regex)
            if tag_ids:
                extra = (
                    await groups.find({"_id": {"$in": tag_ids}}, GROUP_PROJECTION)
                    .limit(limit)
                    .to_list(length=limit)
                )
                have = {d["_id"] for d in docs}
                for d in extra:
                    if d["_id"] not in have:
                        have.add(d["_id"])
                        docs.append(d)
        except Exception as exc:
            logger.warning(f"search_groups tag merge failed: {exc}")
        return docs
    except Exception as e:
        logger.warning(f"search_groups failed: {e}")
        return None


async def get_groups_by_ids(ids):
    ids = [i for i in ids if i]
    if not ids:
        return []
    try:
        docs = await groups.find({"_id": {"$in": ids}}, GROUP_PROJECTION).to_list(
            length=len(ids)
        )
    except Exception as e:
        logger.warning(f"get_groups_by_ids error: {e}")
        return []
    by = {d["_id"]: d for d in docs}
    return [by[i] for i in ids if i in by]


async def get_group_for_file(file_id, group_id=None):
    fid = str(file_id or "")
    gid = str(group_id or "").strip()
    if not fid:
        return None
    try:
        if gid:
            group = await groups.find_one(
                {"_id": gid, "file_ids": fid}, GROUP_PROJECTION
            )
            if group:
                return group
        return await groups.find_one({"file_ids": fid}, GROUP_PROJECTION)
    except Exception as e:
        logger.warning(f"get_group_for_file error: {e}")
        return None


async def lookup_file_documents(
    ids, sources, projection=FILE_PROJECTION, *, tolerate_errors=False
):
    """Read only outstanding IDs, using the caller's collection order and visibility."""
    remaining = {fid for fid in ids if fid}
    found = {}
    for name, collection in sources.items():
        if not remaining:
            break
        wanted = list(remaining)
        for start in range(0, len(wanted), 1000):
            batch = wanted[start : start + 1000]
            try:
                cursor = collection.find({"_id": {"$in": batch}}, projection)
                docs = await cursor.to_list(length=len(batch))
            except Exception:
                if not tolerate_errors:
                    raise
                logger.warning("File lookup failed in %s", name, exc_info=True)
                break
            for doc in docs:
                fid = doc["_id"]
                doc["source_col"] = name
                found[fid] = doc
                remaining.discard(fid)
    return found


async def get_files_by_ids(ids, *, include_copies=True, projection=FILE_PROJECTION):
    master = _master_col()
    sources = {"master": master} if master is not None else {}
    sources.update(primary=primary, cloud=cloud, archive=archive)
    docs = await lookup_file_documents(ids, sources, projection, tolerate_errors=True)
    out = list(docs.values())
    for doc in out:
        doc["file_id"] = doc["_id"]
    if out and include_copies:
        presence = {}
        wanted = [d["_id"] for d in out]

        async def find_copies(name, col):
            found = []
            try:
                async for hit in col.find({"_id": {"$in": wanted}}, {"_id": 1}):
                    found.append(hit["_id"])
            except Exception:
                logger.warning("file copies lookup failed (%s)", name, exc_info=True)
            return name, found

        # Copy-presence queries are independent; keep their existing failure
        # isolation while avoiding one network round trip per source in series.
        copies = await asyncio.gather(
            *(find_copies(name, col) for name, col in source_file_collections().items())
        )
        for name, found_ids in copies:
            for fid in found_ids:
                presence.setdefault(fid, set()).add(name)
        for d in out:
            copies = set(presence.get(d["_id"], ()))
            if d.get("source_col") != "master":
                copies.add(d.get("source_col") or "primary")
            d["copies"] = sorted(copies)
    return out


_MONGO_ENGLISH_STOP_WORDS = frozenset(
    """
a about above after again against all am an and any are as at be because been
before being below between both but by cannot could did do does doing down during
each few for from further had has have having he her here hers herself him
himself his how i if in into is it its itself me more most my myself no nor not
of off on once only or other ought our ours ourselves out over own same she
should so some such than that the their theirs them themselves then there these
they this those through to too under until up very was we were what when where
which while who whom why with would you your yours yourself yourselves
""".split()
)


async def find_phrase_files(phrase, limit=100):
    words = str(phrase or "").split()[:12]
    if not words:
        return []
    indexed = [
        word for word in words if word.casefold() not in _MONGO_ENGLISH_STOP_WORDS
    ]
    pattern = "^" + "".join("(?=.*" + re.escape(word) + ")" for word in words)
    q = {"file_name": re.compile(pattern, re.I)}
    if indexed:
        longest = max(indexed, key=len).replace('"', " ")
        q["$text"] = {"$search": f'"{longest}"'}

    async def one(col):
        try:
            docs = await col.find(q, FILE_PROJECTION).limit(limit).to_list(length=limit)
            _tag_docs(docs, col.name.lower())
            return docs
        except Exception as exc:
            logger.warning(f"find_phrase_files error ({col.name}): {exc}")
            return None

    results = await asyncio.gather(*(one(col) for col in (_master_cols_for_groups())))
    if any(part is None for part in results):
        raise RuntimeError("Could not search all file collections for group siblings")
    return [doc for part in results for doc in part]


def encode_file_id(s: bytes) -> str:
    r, n = b"", 0
    for i in s + bytes([22]) + bytes([4]):
        if i == 0:
            n += 1
        else:
            if n:
                r += b"\x00" + bytes([n])
                n = 0
            r += bytes([i])
    return base64.urlsafe_b64encode(r).decode().rstrip("=")


def unpack_new_file_id(new_file_id: str):
    try:
        decoded = FileId.decode(new_file_id)
        return encode_file_id(
            pack(
                "<iiqq",
                int(decoded.file_type),
                decoded.dc_id,
                decoded.media_id,
                decoded.access_hash,
            )
        )
    except Exception as e:
        logger.error(f"unpack_new_file_id error: {e}")
        return None


def build_actor_search_filter(actor_name, tags_list=None):
    all_terms = []
    if actor_name and str(actor_name).strip():
        all_terms.append(str(actor_name).strip())
    if tags_list and isinstance(tags_list, list):
        for t in tags_list:
            if t and str(t).strip():
                t_str = str(t).strip()
                if t_str not in all_terms:
                    all_terms.append(t_str)
    if not all_terms:
        return None, None, []

    escaped_terms = [re.escape(term) for term in all_terms]
    combined_raw = r"(" + "|".join(escaped_terms) + r")"
    try:
        regex = re.compile(combined_raw, flags=re.IGNORECASE)
    except Exception:
        regex = re.compile(re.escape(all_terms[0]), flags=re.IGNORECASE)

    reg_flt = (
        {"$or": [{"file_name": regex}, {"caption": regex}]}
        if USE_CAPTION_FILTER
        else {"file_name": regex}
    )
    return regex, reg_flt, all_terms


async def delete_actor_profile(actor_id):
    try:
        res = await actors.delete_one({"_id": ObjectId(actor_id)})
        return bool(res.deleted_count)
    except Exception as e:
        logger.error(f"delete_actor_profile error: {e}")
        return False


async def delete_gallery_image_by_index(actor_id, index: int):
    try:
        oid = ObjectId(actor_id)
        doc = await actors.find_one({"_id": oid}, {"gallery": 1})
        gallery = (doc or {}).get("gallery")
        if not isinstance(gallery, list) or index < 0 or index >= len(gallery):
            return False
        remaining = gallery[:index] + gallery[index + 1 :]
        res = await actors.update_one(
            {"_id": oid, "gallery": gallery},
            {
                "$set": {
                    "gallery": remaining,
                    "gallery_updated_at": int(time.time()),
                    "gallery_revision": uuid.uuid4().hex,
                }
            },
        )
        return bool(res.matched_count)
    except Exception as e:
        logger.error(f"delete_gallery_image error: {e}")
        return False
