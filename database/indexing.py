import asyncio
import logging
import os
import re
import time

from pymongo import InsertOne
from pymongo.errors import BulkWriteError
from pyrogram.errors import FloodWait

from database.metadata import (
    RESOLUTION_POLICY_FIELD,
    best_thumbnail_id,
    build_media_meta,
    has_legacy_poster,
    media_true_type,
    unpack_new_file_id,
)
from database.recent import _changes_library
from database.store import FILE_COLLECTIONS, _master_col, source_file_collections
from info import USE_CAPTION_FILTER
from library_maintenance import (
    ERROR_FIELD,
    RESOLUTION_FAILURE_FIELD,
    RETRY_FIELD,
    has_repair_failure,
)
from media_probe import probe_telegram_file, should_probe_media
from utils import temp

logger = logging.getLogger(__name__)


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
            d["_id"] async for d in mcol.find({"_id": {"$in": [d["_id"] for d in docs]}}, {"_id": 1})
        }
        if existing:
            try:
                await mcol.update_many({"_id": {"$in": list(existing)}}, {"$addToSet": {"sources": tag}})
            except Exception:
                if strict:
                    raise
                logger.warning("Master sources tag write failed", exc_info=True)
        ops = [InsertOne({**d, "sources": [tag]}) for d in docs if d["_id"] not in existing]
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
        logger.warning("Master mirror write failed (source copies are safe)", exc_info=True)
        return 0


async def prune_master_orphans(ids, *, strict=False):
    mcol = _master_col()
    if mcol is None or not ids:
        return 0
    removed = 0
    ids = list({i for i in ids if i})
    for start in range(0, len(ids), 1000):
        chunk = ids[start:start + 1000]
        still_live = set()
        for col in source_file_collections().values():
            try:
                async for doc in col.find({"_id": {"$in": chunk}}, {"_id": 1}):
                    still_live.add(doc["_id"])
            except Exception:
                logger.warning("Master orphan check failed (%s)", col.name, exc_info=True)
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
        await mcol.update_many({"_id": {"$in": [i for i in ids if i]}}, {"$pull": {"sources": tag}})
    except Exception:
        logger.warning("Master sources pull failed", exc_info=True)
        if strict:
            raise


def _prepare_file_fields(media, probed=None, *, file_id=None):
    file_id = file_id or unpack_new_file_id(media.file_id)
    if not file_id:
        return None, None, None

    f_name = re.sub(r"@\w+|(_|\-|\.|\+)", " ", str(getattr(media, "file_name", None) or "")).strip()
    caption = re.sub(r"@\w+|(_|\-|\.|\+)", " ", str(getattr(media, "caption", None) or "")).strip()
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
            media, getattr(media, "file_name", "") or ""):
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


_probe_resume_at = 0.0
_probe_all = os.getenv("INDEX_PROBE_ALL", "").lower() in ("1", "true", "yes")


async def _index_probe(client, media):
    global _probe_resume_at
    name = getattr(media, "file_name", None) or ""
    if not client or not should_probe_media(media, name):
        return None
    if not _probe_all and all(getattr(media, k, 0) for k in ("width", "height", "duration")):
        return None
    if time.monotonic() < _probe_resume_at or getattr(temp, "CANCEL", False):
        return None
    try:
        return await asyncio.wait_for(probe_telegram_file(
            client, media.file_id, file_size=getattr(media, "file_size", None) or 0,
            file_name=name, head_mb=1, tail_mb=2), timeout=12)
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
        projection = {"_id": 1, "master_hidden": 1, RESOLUTION_POLICY_FIELD: 1, "thumb_url": 1,
                      RETRY_FIELD: 1, RESOLUTION_FAILURE_FIELD: 1, ERROR_FIELD: 1}
        return [doc async for doc in other.find(query, projection)]

    try:
        others = [other for other in FILE_COLLECTIONS.values() if other is not col]
        existing, *copies = await asyncio.gather(
            _index_retry(read_source),
            *(_index_retry(lambda other=other: other_copies(other)) for other in others))
        hidden = {d["_id"] for batch in copies for d in batch if d.get("master_hidden")}
        legacy = {d["_id"] for batch in copies for d in batch
                  if has_legacy_poster(d) and not has_repair_failure(d)}
        legacy.difference_update(d["_id"] for batch in copies for d in batch if has_repair_failure(d))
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

    await asyncio.gather(*(prepare(k, m) for k, m in unique.items() if k not in existing))
    errors += len(unique) - len(existing) - len(pending)
    confirmed = dict(existing)
    for attempt in range(2):
        if not pending:
            break
        try:
            await col.bulk_write([InsertOne(d) for d in pending.values()], ordered=False)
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
            return {d["_id"] async for d in other.find(
                {"_id": {"$in": ids}, "master_hidden": True}, {"_id": 1})}

        async def mirror():
            blocked = await asyncio.gather(*(hidden_in(col) for key, col in sources.items() if key != name))
            hidden = set().union(*blocked)
            visible = [d for d in batch if not d.get("master_hidden") and d["_id"] not in hidden]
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
            stats["scanned"], stats["copied"], stats["existing"], stats["errors"],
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
            return bool(await mcol.count_documents({"sources": {"$exists": False}}, limit=1))
        counts = await asyncio.gather(
            *(col.estimated_document_count() for col in source_file_collections().values())
        )
        return any(counts)
    except Exception:
        return False
