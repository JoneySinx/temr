import asyncio
import logging
import time

from bson import BSON
from bson.objectid import ObjectId
from pymongo import DeleteOne
from pyrogram.errors import FloodWait

from database.files import propagate_file_fields
from database.indexing import _pull_master_tags, prune_master_orphans
from database.queries import _build_regex
from database.recent import _changes_library
from database.store import (
    COLLECTIONS,
    FILE_COLLECTIONS,
    _master_col,
    groups,
    recycle_bin,
    source_file_collections,
)
from info import DELETE_CHANNEL
from utils import temp

logger = logging.getLogger(__name__)


async def _send_permanent_delete_backup(doc):
    """Best-effort channel copy after the selected record was permanently removed."""
    if not DELETE_CHANNEL:
        return
    if not getattr(temp, "BOT", None):
        logger.warning("Delete channel copy skipped for %s: Telegram is unavailable", doc.get('_id'))
        return
    file_ref = doc.get("file_ref")
    if not file_ref:
        logger.warning("Delete channel copy skipped for %s: no Telegram file reference", doc.get('_id'))
        return
    caption = doc.get("caption") or doc.get("file_name") or ""
    for attempt in range(2):
        try:
            await temp.BOT.send_cached_media(chat_id=DELETE_CHANNEL, file_id=file_ref, caption=caption)
            return
        except FloodWait as e:
            if attempt == 0:
                await asyncio.sleep(e.value)
            else:
                logger.warning("Delete channel copy failed for %s: Telegram flood wait", doc.get('_id'))
        except Exception as e:
            logger.warning(f"Delete channel copy failed for {doc.get('_id')}: {e}")
            return


async def _move_to_recycle(source_col, docs, deleted_by=None, group_snapshot=None,
                           group_snapshots=None, entry_ids=None):
    """Save new bin entries without ever overwriting an earlier deleted version."""
    if not docs:
        return []
    now = int(time.time())
    payloads = []
    for original in docs:
        fid = original.get("_id")
        if fid is None:
            continue
        payloads.append({
            "_id": ObjectId(),
            "source_col": source_col,
            "file_id": str(fid),
            "file_name": str(original.get("file_name") or ""),
            "deleted_at": now,
            "deleted_by": deleted_by,
            "original": original,
            "group_snapshot": (group_snapshots or {}).get(str(fid), group_snapshot),
        })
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
        logger.warning("Recycle Bin batch write incomplete for %s (%s)", source_col, type(e).__name__)
        try:
            stored = {doc["_id"] async for doc in recycle_bin.find(
                {"_id": {"$in": [p["_id"] for p in payloads]}}, {"_id": 1})}
            return [p["original"]["_id"] for p in payloads if p["_id"] in stored]
        except Exception:
            logger.exception("Could not verify Recycle Bin batch; no source files will be removed")
            return []


async def _recycle_and_delete(source_col, col, flt, *,
                              deleted_by=None, batch_size=200, collect_ids=None, expected=None,
                              cleanup_results=None):
    deleted = failed = 0
    batch = []
    seen = set()

    async def flush():
        nonlocal batch, deleted, failed
        if not batch:
            return
        try:
            snapshots = {}
            batch_ids = {str(doc['_id']) for doc in batch if doc.get('_id') is not None}
            async for group in groups.find({'file_ids': {'$in': list(batch_ids)}}):
                for fid in group.get('file_ids') or []:
                    if str(fid) in batch_ids:
                        snapshots.setdefault(str(fid), group)
            ids = await _move_to_recycle(source_col, batch, deleted_by, group_snapshots=snapshots)
            failed += len(batch) - len(ids)
            if ids:
                try:
                    originals = {doc['_id']: doc for doc in batch}
                    operations = [DeleteOne({'_id': fid, '$expr': {'$eq': ['$$ROOT', {'$literal': originals[fid]}]}})
                                  for fid in ids]
                    res = await col.bulk_write(operations, ordered=False)
                except Exception:
                    # An unordered write may have partially succeeded; reconcile all
                    # candidates against live copies when the outcome is unknown.
                    if collect_ids is not None:
                        collect_ids.extend(ids)
                    if cleanup_results is not None:
                        cleanup_results.extend((source_col, fid) for fid in ids)
                    failed += len(ids)
                    logger.warning("Source deletion incomplete for %s; check bin and library", source_col, exc_info=True)
                else:
                    deleted += res.deleted_count
                    failed += len(ids) - res.deleted_count
                    try:
                        remaining = {d['_id'] async for d in col.find({'_id': {'$in': ids}}, {'_id': 1})}
                        gone = [fid for fid in ids if fid not in remaining]
                    except Exception:
                        # Preserve reconciliation after an uncertain read, too,
                        # but do not remove source tags without verification.
                        gone = None
                        failed += 1
                        logger.warning("Could not verify source deletions for %s", source_col, exc_info=True)
                    reconcile = ids if gone is None else gone
                    if collect_ids is not None:
                        collect_ids.extend(reconcile)
                    if cleanup_results is not None:
                        cleanup_results.extend((source_col, fid) for fid in reconcile)
                    try:
                        await _pull_master_tags(gone or [], source_col, strict=True)
                    except Exception:
                        failed += 1
                        logger.warning("Master source tag cleanup failed for %s", source_col, exc_info=True)
        except Exception:
            failed += len(batch)
            logger.warning("Could not prepare delete batch for %s", source_col, exc_info=True)
        finally:
            batch = []

    try:
        async for doc in col.find(flt):
            if expected is not None:
                fid = doc.get('_id')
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
        logger.warning("Could not finish reading %s for deletion", source_col, exc_info=True)
    if expected is not None:
        failed += len(set(expected) - seen)
    return deleted, failed


async def preview_source_delete(query, collection_type, *, max_records=5000, max_bytes=8 * 1024 * 1024):
    """Capture bounded, exact source records matching a literal name or search tag."""
    if collection_type not in ('primary', 'cloud', 'archive', 'all'):
        raise ValueError('Invalid source collection.')
    query = str(query or '').strip()
    regex = _build_regex(query)
    if not regex or query == '*':
        raise ValueError('Enter a more specific search term.')
    flt = {'$or': [{'file_name': regex}, {'caption': regex}]}
    captured, count, size = {}, 0, 0
    for name, col in source_file_collections().items():
        if collection_type != 'all' and name != collection_type:
            continue
        docs = []
        async for doc in col.find(flt):
            count += 1
            size += len(BSON.encode(doc))
            if count > max_records or size > max_bytes:
                raise ValueError('Too many matches to preview safely. Use a more specific search term.')
            docs.append(doc)
        if docs:
            captured[name] = docs
    return captured


async def execute_source_delete_preview(snapshot, deleted_by=None, *, cleanup_results=None):
    """Recycle only unchanged source records captured in a confirmed preview."""
    deleted = failed = 0
    collected = []
    for name, docs in snapshot.items():
        col = source_file_collections().get(name)
        if col is None:
            failed += len(docs)
            continue
        for start in range(0, len(docs), 200):
            batch = docs[start:start + 200]
            expected = {doc['_id']: doc for doc in batch}
            moved, skipped = await _recycle_and_delete(
                name, col, {'_id': {'$in': list(expected)}},
                deleted_by=deleted_by, collect_ids=collected, expected=expected,
                cleanup_results=cleanup_results)
            deleted += moved
            failed += skipped
    try:
        await prune_master_orphans(collected, strict=True)
    except Exception:
        logger.exception('Master cleanup failed after confirmed delete')
        failed += 1
    return deleted, failed


@_changes_library
async def delete_files(query, collection_type="all", deleted_by=None, *, detailed=False, cleanup_results=None):
    deleted = failed = 0
    try:
        if collection_type == "master":
            return await hide_matching_files(query, deleted_by=deleted_by, detailed=detailed, cleanup_results=cleanup_results)

        cols = [(name, col) for name, col in source_file_collections().items()
                if collection_type == "all" or name == collection_type]
        collected = []
        if query == "*":
            flt = {}
        else:
            regex = _build_regex(str(query))
            if not regex:
                return (0, 0) if detailed else 0
            flt = {"file_name": regex}
        for name, col in cols:
            moved, skipped = await _recycle_and_delete(name, col, flt,
                                                       deleted_by=deleted_by, collect_ids=collected,
                                                       cleanup_results=cleanup_results)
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
        saved = await _move_to_recycle("master", [original], deleted_by, entry_ids=entry_ids,
                                       group_snapshot=group_snapshot)
        if not saved:
            return False
        if mcol is not None and master_doc is not None:
            result = await mcol.delete_one({"_id": file_id, "$expr": {"$eq": ["$$ROOT", {"$literal": master_doc}]}})
            if not result.deleted_count:
                await recycle_bin.delete_one({"_id": entry_ids[0]})
                return False
        await propagate_file_fields(file_id, set_fields={"master_hidden": True},
                                    skip_collections=["master"], strict=True)
        return True
    except Exception as e:
        logger.error(f"hide_from_master error: {e}")
        return False


@_changes_library
async def hide_matching_files(query, deleted_by=None, *, detailed=False, cleanup_results=None):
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
                cleanup_results.append(('master', fid))
        else:
            failed += 1
    return (hidden, failed) if detailed else hidden


@_changes_library
async def delete_single_file(file_id, collection_type="primary", deleted_by=None, *, expected_doc=None):
    try:
        if collection_type == "master":
            # An absent copy is not a failure, but failure to recycle an existing
            # copy must not be reported as a successful all-collection delete.
            names = [name for name, col in source_file_collections().items()
                     if await col.find_one({"_id": file_id}, {"_id": 1})]
            deleted_any = False
            failed = False
            for name in names:
                if await delete_single_file(file_id, name, deleted_by=deleted_by):
                    deleted_any = True
                else:
                    failed = True
            if failed:
                logger.warning("All-collection delete incomplete for %s; a copy remains", file_id)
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
            ids = await _move_to_recycle(collection_type, [doc], deleted_by,
                                         group_snapshot=group_snapshot)
            if not ids:
                return False
        res = await col.delete_one({"_id": file_id, "$expr": {"$eq": ["$$ROOT", {"$literal": doc}]}})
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
        doc = await col.find_one({'_id': file_id})
        if not doc:
            return False
        result = await col.delete_one({'_id': file_id, '$expr': {'$eq': ['$$ROOT', {'$literal': doc}]}})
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
                logger.warning('Delete channel copy failed after permanent source delete', exc_info=True)
        return True
    except Exception:
        logger.exception('Permanent source delete or cleanup failed for %s (%s)', file_id, collection_type)
        return False
