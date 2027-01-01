import asyncio
import hashlib
import logging
import re
import time
import uuid

from bson import BSON
from bson.objectid import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from database.deletion import _send_permanent_delete_backup
from database.files import propagate_file_fields
from database.recent import _changes_library
from database.store import (
    FILE_COLLECTIONS,
    RECYCLE_ORDER,
    _master_col,
    groups,
    recycle_bin,
    source_file_collections,
)

logger = logging.getLogger(__name__)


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
        "source_col": 1, "file_id": 1, "file_name": 1, "deleted_at": 1,
        "deleted_by": 1, "original.file_name": 1, "original.file_size": 1,
        "original.thumb_url": 1, "original.group_id": 1, "original.file_ref": 1,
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
        await propagate_file_fields(fid, set_fields={"group_id": str(owner["_id"])}, strict=True)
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
        if existing.get("instance_id") != token or fid in (existing.get("excluded") or []):
            await leave_ungrouped()
            return
        add = {"file_ids": fid}
        if not any(item.get("id") == fid for item in (existing.get("files") or []) if isinstance(item, dict)):
            add["files"] = {"id": fid, "name": str(original.get("file_name") or "")}
        result = await groups.update_one({"_id": gid, "instance_id": token, "excluded": {"$ne": fid}},
                                         {"$addToSet": add})
        if result.matched_count:
            await propagate_file_fields(fid, set_fields={"group_id": str(gid)}, unset_fields=["group_auto_excluded"], strict=True)
        else:
            await leave_ungrouped()
        return

    live = {fid}
    for member in snapshot.get("file_ids") or []:
        if str(member) == fid:
            continue
        if await groups.find_one({"file_ids": member}, {"_id": 1}):
            continue
        copies = [doc for col in source_file_collections().values()
                  if (doc := await col.find_one({"_id": member}, {"group_auto_excluded": 1}))]
        if copies and not any(doc.get("group_auto_excluded") for doc in copies):
            live.add(str(member))
    if len(live) < 2:
        await leave_ungrouped()
        return

    rebuilt = dict(snapshot)
    rebuilt["file_ids"] = [str(m) for m in (snapshot.get("file_ids") or []) if str(m) in live]
    rebuilt["files"] = [f for f in (snapshot.get("files") or [])
                        if isinstance(f, dict) and str(f.get("id")) in live]
    if not any(str(f.get("id")) == fid for f in rebuilt["files"]):
        rebuilt["files"].append({"id": fid, "name": str(original.get("file_name") or "")})
    if rebuilt.get("episode_order"):
        rebuilt["episode_order"] = [str(x) for x in rebuilt["episode_order"] if str(x) in live]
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
        await propagate_file_fields(member, set_fields={"group_id": str(gid)}, unset_fields=["group_auto_excluded"], strict=True)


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
    if not current or not (current.get("thumb_admin_set") is True or current.get("thumb_source") == "web"):
        return
    thumb = current.get("thumb_url")
    if not isinstance(thumb, str) or not thumb or thumb == "NO_THUMB":
        return
    for field in ("thumb_url", "thumb_revision", "thumb_source", "is_thumb_permanent", "thumb_admin_set"):
        if field in current:
            restored[field] = current[field]
        else:
            restored.pop(field, None)
    restored.update(thumb_source="web", is_thumb_permanent=True, thumb_admin_set=True)


def _restore_revision(doc):
    """Opaque fingerprint for detecting a live record changed after confirmation."""
    return hashlib.sha256(BSON.encode(doc)).hexdigest()


def _restore_conflict(source_col, current):
    return {"ok": False, "conflict": True, "collection": source_col,
            "current_name": str(current.get("file_name") or "Untitled file"),
            "revision": _restore_revision(current),
            "error": "This file already exists in the original collection."}


async def _replace_if_unchanged(col, current, replacement):
    # MongoDB checks the whole document and replaces it atomically. Never
    # overwrite a newer admin edit/index operation made after the confirmation.
    result = await col.replace_one(
        {"_id": current["_id"], "$expr": {"$eq": ["$$ROOT", {"$literal": current}]}},
        replacement)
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
            mirror["sources"] = list(dict.fromkeys((current.get("sources") or []) + [source_col]))
            if not await _replace_if_unchanged(mcol, current, mirror):
                raise RuntimeError("Master changed while restoring")
        else:
            result = await mcol.update_one({"_id": fid}, {"$addToSet": {"sources": source_col}})
            if not result.matched_count:
                raise RuntimeError("Master changed while restoring")
    else:
        await mcol.insert_one({**restored, "sources": [source_col]})


# A short-lived bin-entry claim prevents concurrent restore/purge decisions from
# both acting on the same saved version. The lease recovers after process death.
_RESTORE_LEASE_SECONDS = 1800


def _unclaimed_bin_filter(rid):
    return {"_id": rid, "$or": [{"restore_lock": {"$exists": False}},
                                {"restore_lock.expires": {"$lt": time.time()}}]}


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
            {"$set": {"restore_lock": {"token": claim, "expires": time.time() + _RESTORE_LEASE_SECONDS}}},
            return_document=ReturnDocument.AFTER)
        if not item:
            return {"ok": False, "changed": True,
                    "error": "This item is unavailable or another restore is in progress. Please refresh."}
        acquired = True
        return await _restore_claimed_item(item, claim, replace=replace, revision=revision)
    except Exception as e:
        logger.error("restore_recycle_file error: %s", e)
        return {"ok": False, "error": "Could not complete restore. Check the library and Recycle Bin before retrying."}
    finally:
        if acquired:
            try:
                await recycle_bin.update_one({"_id": rid, "restore_lock.token": claim}, {"$unset": {"restore_lock": ""}})
            except Exception:
                logger.warning("Could not release recycle restore claim; it will expire", exc_info=True)


async def _restore_journal_mirror(restored, source_col, progress):
    """Complete a replace without overwriting a mirror changed during a retry."""
    mcol = _master_col()
    if mcol is None or restored.get('master_hidden'):
        return
    before, after = progress.get('mirror_before'), progress.get('mirror_after')
    current = await mcol.find_one({'_id': restored['_id']})
    if current == after:
        return
    if current != before:
        raise RuntimeError('Master changed after the restore was confirmed')
    if before is None:
        await mcol.insert_one(after)
    elif not await _replace_if_unchanged(mcol, before, after):
        raise RuntimeError('Master changed while restoring')


def _restore_progress_matches(current, progress):
    if not current or current.get('_restore_pending') != progress.get('token'):
        return False
    actual = dict(current)
    actual.pop('_restore_pending', None)
    expected = dict(progress['restored'])
    # A fresh restore may have updated group metadata in an earlier attempt.
    # Preserve later group/visibility choices rather than mistaking them for
    # a different re-indexed record. All other fields must match exactly.
    if not progress.get('replacing'):
        for field in ('group_id', 'group_auto_excluded', 'master_hidden'):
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
        progress = item.get('restore_progress')
        continuing = bool(progress and _restore_progress_matches(current, progress))
        # A saved plan is safe to resume before the source write only if the
        # original confirmed record still matches. No new copy is overwritten.
        prepared = bool(progress and not current and not progress.get('replacing'))
        prepared_replace = bool(progress and progress.get('replacing') and current == progress.get('previous'))
        if not (continuing or prepared or prepared_replace):
            if current and (not replace or revision != _restore_revision(current)):
                return _restore_conflict(source_col, current)
            if replace and not current:
                return {"ok": False, "changed": True,
                        "error": "The existing file changed or was removed. Refresh and try again."}
            progress = None
        if not progress:
            restored = dict(original)
            restored.pop('_restore_pending', None)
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
            progress = {'token': uuid.uuid4().hex, 'restored': restored,
                        'replacing': bool(current), 'previous': current}
            if current and source_col != 'master' and _master_col() is not None and not restored.get('master_hidden'):
                before = await _master_col().find_one({'_id': fid})
                after = dict(restored)
                _preserve_admin_thumb(after, before)
                after['sources'] = list(dict.fromkeys(((before or {}).get('sources') or []) + [source_col]))
                progress.update(mirror_before=before, mirror_after=after)
            saved = await recycle_bin.update_one(
                {'_id': rid, 'restore_lock.token': claim, 'restore_lock.expires': {'$gt': time.time()}},
                {'$set': {'restore_progress': progress}})
            if not saved.matched_count:
                raise RuntimeError('Restore claim expired before preparing the write')
            continuing = False
        restored = dict(progress['restored'])
        if not continuing:
            marked = {**restored, '_restore_pending': progress['token']}
            if progress.get('replacing'):
                if not await _replace_if_unchanged(target, progress['previous'], marked):
                    return {"ok": False, "changed": True,
                            "error": "The existing file changed. Refresh and try again."}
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
            restored.pop('_restore_pending', None)

        claim_doc = await recycle_bin.find_one({'_id': rid, 'restore_lock.token': claim,
                                                'restore_lock.expires': {'$gt': time.time()}}, {'_id': 1})
        if not claim_doc:
            raise RuntimeError('Restore claim expired before finishing')
        if source_col == "master":
            await propagate_file_fields(fid, unset_fields=["master_hidden"],
                                        skip_collections=["master"], strict=True)
        elif progress.get('replacing'):
            await _restore_journal_mirror(restored, source_col, progress)
        else:
            await _restore_source_mirror(restored, source_col, replace=False)
        if not progress.get('replacing') and not (continuing and restored.get('group_auto_excluded')):
            await _restore_group_membership(item.get("group_snapshot"), original, fid)

        # Never finish an operation after the inserted record was independently
        # edited, removed or re-indexed during the restore.
        latest = await target.find_one({'_id': fid})
        if not _restore_progress_matches(latest, progress):
            if latest:
                return _restore_conflict(source_col, latest)
            return {"ok": False, "changed": True, "error": "The restored file changed or was removed. Check the collection."}
        removed = await recycle_bin.delete_one({'_id': rid, 'restore_lock.token': claim,
                                                'restore_lock.expires': {'$gt': time.time()}})
        if not removed.deleted_count:
            raise RuntimeError("Recycle Bin restore claim expired or was removed")
        try:
            await target.update_one({'_id': fid, '_restore_pending': progress['token']},
                                    {'$unset': {'_restore_pending': ''}})
        except Exception:
            logger.warning('Restored file marker cleanup failed; the file is still restored', exc_info=True)
        result = {"ok": True, "collection": source_col}
        if progress.get('replacing'):
            result["replaced"] = True
        return result
    except Exception as e:
        logger.error("restore_recycle_file error: %s", e)
        return {"ok": False, "error": "Could not complete restore. Check the library and Recycle Bin before retrying."}


async def purge_recycle_file(recycle_id, *, send_to_channel=True):
    try:
        rid = ObjectId(str(recycle_id))
    except Exception:
        return False
    try:
        item = await recycle_bin.find_one_and_delete(_unclaimed_bin_filter(rid))
        if not item:
            return False
        progress = item.get('restore_progress') or {}
        col = FILE_COLLECTIONS.get(item.get('source_col'))
        fid = (item.get('original') or {}).get('_id')
        if col is not None and fid is not None and progress.get('token'):
            try:
                await col.update_one({'_id': fid, '_restore_pending': progress['token']},
                                     {'$unset': {'_restore_pending': ''}})
            except Exception:
                logger.warning('Could not clear a purged restore marker', exc_info=True)
        if send_to_channel:
            # Use the deleted bin snapshot, not a possibly re-indexed active copy.
            try:
                await _send_permanent_delete_backup(item.get('original') or {})
            except Exception:
                logger.warning('Delete channel copy failed after permanent bin purge', exc_info=True)
        return True
    except Exception as e:
        logger.error(f"purge_recycle_file error: {e}")
        return False
