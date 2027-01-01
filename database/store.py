import asyncio
import logging
import re
import time

from pymongo import AsyncMongoClient

from info import DATABASE_NAME, DATABASE_URL, USE_CAPTION_FILTER
from library_maintenance import RESOLUTION_FAILURE_FIELD, RETRY_FIELD

logger = logging.getLogger(__name__)


def mongo_client(**options):
    """Keep separate pools for identity and media, with the same capacity limits."""
    return AsyncMongoClient(
        DATABASE_URL, maxPoolSize=15, minPoolSize=2, maxIdleTimeMS=300000,
        waitQueueTimeoutMS=10000, serverSelectionTimeoutMS=5000, **options,
    )


client = mongo_client(connectTimeoutMS=10000, socketTimeoutMS=20000, retryWrites=True, retryReads=True)
db = client[DATABASE_NAME]

primary = db["Primary"]
cloud   = db["Cloud"]
archive = db["Archive"]
master  = db["Master"]
actors  = db["Actors"]
posts   = db["Posts"]
groups  = db["QualityGroups"]
group_seq = db["QualityGroupSeq"]
group_search_cursors = db["GroupSearchCursors"]
recycle_bin = db["RecycleBin"]

COLLECTIONS = {
    "primary": primary,
    "cloud":   cloud,
    "archive": archive,
    "master":  master,
    "actors":  actors,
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
                if (legacy_name and name not in indexes
                        and indexes.get(legacy_name, {}).get("key") == [(keys, 1)]):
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

    await ensure(db["Playlists"], [("updated_at", -1), ("_id", -1)], "playlist_recent_idx")
    for catalog in (actors, posts):
        await ensure(catalog, [("created_at", -1), ("_id", -1)], "catalog_recent_idx")
    await ensure(actors, [("name", "text")], "actors_name_text", default_language="none")
    for old in ("groups_members_idx", "groups_name_idx"):
        try:
            await db["Groups"].drop_index(old)
        except Exception:
            pass
    await ensure(groups, "file_ids", "qg_file_ids_idx")
    await ensure(groups, "num", "qg_num_idx")
    await ensure(groups, "actors", "qg_actors_idx")
    await ensure(groups, "episode_meta.actors", "qg_episode_actors_idx", legacy_name="qg_ep_actors_idx")
    await ensure(groups, "auto_keys", "qg_autokeys_idx")
    await ensure(groups, "name", "qg_name_idx")
    await ensure(groups, [("name", "text"), ("files.name", "text")], "qg_text_idx", default_language="none")
    await ensure(groups, [("updated_at", -1), ("_id", -1)], "qg_recent_idx")
    await ensure(groups, GROUP_LIBRARY_ORDER, "qg_library_order_idx")
    await ensure(group_search_cursors, "expires_at", "group_search_cursor_ttl", expireAfterSeconds=0)
    await ensure(recycle_bin, [("source_col", 1), ("file_id", 1)], "recycle_file_idx", unique=True)
    await ensure(recycle_bin, RECYCLE_ORDER, "recycle_recent_idx")
    await ensure(recycle_bin, [("source_col", 1), *RECYCLE_ORDER], "recycle_source_recent_idx")
    await ensure(posts, [("title", "text"), ("tags", "text")], "posts_search_idx", default_language="none")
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

        p, c, a, pt, ct, at = await asyncio.gather(p_task, c_task, a_task, pt_task, ct_task, at_task)

        mcol = _master_col()
        if mcol is not None:
            m, mt = await asyncio.gather(mcol.estimated_document_count(), mcol.count_documents(thumb_query))
        else:
            m, mt = 0, 0

        _stats_cache = {
            "primary": p, "cloud": c, "archive": a, "master": m,
            "total": p + c + a, "master_total": m,
            "primary_thumb": pt, "cloud_thumb": ct, "archive_thumb": at,
            "master_thumb": mt, "total_thumb": pt + ct + at,
        }
        _stats_cache_time = now
        return _stats_cache
    except Exception as e:
        logger.error(f"Count Breakdown error: {e}")
        return {"primary": 0, "cloud": 0, "archive": 0, "master": 0, "total": 0, "master_total": 0,
                "primary_thumb": 0, "cloud_thumb": 0, "archive_thumb": 0, "master_thumb": 0, "total_thumb": 0}


async def get_saved_group_counts():
    pipeline = [{"$group": {
        "_id": {"$cond": [{"$eq": [{"$ifNull": ["$group_type", "quality"]}, "series"]}, "series", "quality"]},
        "count": {"$sum": 1},
    }}]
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
        pipeline = [{"$group": {"_id": {"$ifNull": ["$category", "Uncategorized"]},
                                "count": {"$sum": 1}}}]
        async for doc in await posts.aggregate(pipeline):
            counts[doc["_id"]] = doc["count"]
    except Exception as e:
        logger.error(f"Post Stats Error: {e}")
    return (sum(counts.values()),
            counts.get("Movies", 0),
            counts.get("Web Series", 0),
            counts.get("App Video", 0),
            counts.get("Porn", 0))


SAVED_THUMBNAIL = re.compile(r"^(?:TG_ID:(?!NO_THUMB$)|https?://)\S+$", re.I)


FILE_PROJECTION = {"_id": 1, "file_name": 1, "file_size": 1, "file_type": 1,
                   "file_ref": 1, "caption": 1, "thumb_url": 1, "thumb_revision": 1, "duration": 1,
                   "duration_seconds": 1, "meta": 1, "quality_override": 1, "group_id": 1, "group_auto_excluded": 1}
FILE_PROJECTION_SCORED = {**FILE_PROJECTION, "score": {"$meta": "textScore"}}
