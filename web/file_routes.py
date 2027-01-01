import logging
import time
import uuid
from collections import defaultdict

from aiohttp import web
from pymongo.errors import DuplicateKeyError

from database import metadata
from database.deletion import (
    delete_single_file,
    hide_from_master,
    permanently_delete_source_file,
)
from database.files import propagate_file_edit
from database.metadata import doc_resolution_text, reconcile_manual_resolution
from database.store import COLLECTIONS, FILE_COLLECTIONS, groups
from web.http import api_error, fast_json_response, read_object
from web.identity import require_admin
from web.membership import _AUTO_GROUP_LOCK, _mark_files, _serialize_group_writes
from web.results import _file_auto_keys, _quality_label
from web.search_cache import _invalidate_search_caches, thumb_cache

logger = logging.getLogger(__name__)
routes = web.RouteTableDef()


def _invalidate_file_caches(fid):
    for source in FILE_COLLECTIONS:
        thumb_cache.pop(f"{source}:{fid}", None)
    _invalidate_search_caches()


@routes.post("/api/delete")
async def api_delete(req):
    _, tg_id = await require_admin(req)
    data = await read_object(req)
    try:
        fid = data.get("file_id")
        scope = str(data.get("scope") or data.get("collection") or "primary").lower()
        if not isinstance(fid, str) or not fid:
            return api_error("Missing file_id!")
        cleanup_col = None
        permanent = data.get("permanent", False)
        if not isinstance(permanent, bool):
            return api_error("Invalid delete mode.")
        if permanent and (not data.get("scope") or scope not in ("primary", "cloud", "archive")):
            return api_error("Choose one source collection for permanent delete.")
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
                    logger.error(f"file hidden from Master but group cleanup failed: {e}")
                    return api_error("File was hidden from All catalog, but group metadata could not be updated. Please check the group.", 500)
        elif scope in COLLECTIONS:
            success = await delete_single_file(fid, scope, deleted_by=tg_id)
            if scope in FILE_COLLECTIONS:
                cleanup_col = scope
        else:
            return api_error("Invalid target collection!")
        if not success:
            # A multi-copy operation may already have recycled some copies.
            # Refresh the views and make the partial outcome explicit.
            _invalidate_file_caches(fid)
            msg = ("Permanent delete could not be completed. The selected copy may already be deleted; check the library before retrying. Existing Recycle Bin entries were not deleted."
                   if permanent else "Could not delete every copy. Some copies may already be in the Recycle Bin; check the library and Recycle Bin before retrying."
                   if scope == "all" else "Could not move this file to the Recycle Bin. Check the library and Recycle Bin before retrying.")
            return api_error(msg, 409)
        try:
            if cleanup_col:
                await _cleanup_deleted_copy(fid, cleanup_col)
            elif scope not in FILE_COLLECTIONS:
                await _group_cleanup()
        except Exception as e:
            logger.error(f"file deleted but group cleanup failed: {e}")
            return api_error("File was deleted, but group metadata could not be updated. Please check the group.", 500)
        finally:
            _invalidate_file_caches(fid)
        return fast_json_response({"success": success})
    except Exception as e:
        return api_error(str(e), 500)


@routes.get("/api/file_copies")
async def api_file_copies(req):
    await require_admin(req)
    fid = str(req.query.get("file_id") or "")
    if not fid:
        return api_error("Missing file_id")
    copies = []
    for name, col in FILE_COLLECTIONS.items():
        try:
            if await col.find_one({"_id": fid}, {"_id": 1}):
                copies.append(name)
        except Exception:
            continue
    return fast_json_response({"copies": copies})


@routes.get("/api/file/editor")
async def api_file_editor(req):
    await require_admin(req)
    fid = req.query.get("file_id", "").strip()
    col = req.query.get("collection", "").lower()
    if not fid or col not in FILE_COLLECTIONS:
        return api_error("Invalid file or collection.")
    try:
        doc = await FILE_COLLECTIONS[col].find_one({"_id": fid})
        if not doc:
            return api_error("File not found. Refresh and try again.", 404)
        owner = await groups.find_one({"file_ids": fid}, {"_id": 1, "num": 1})
        detected = doc_resolution_text(doc) or _quality_label("", doc.get("file_name", ""))[0]
        return fast_json_response({"group_id": str(owner["_id"]) if owner else "",
                                  "quality_override": str(doc.get("quality_override") or ""),
                                  "resolution_status": await metadata.editor_verification_status(doc, col),
                                  "detected_quality": detected},
                                 headers={"Cache-Control": "no-store"})
    except Exception as e:
        logger.warning(f"file editor lookup failed: {e}")
        return api_error("Could not load file details. Please retry.", 500)


@routes.post("/api/edit_name")
@_serialize_group_writes
async def api_edit_name(req):
    await require_admin(req)
    data = await read_object(req)
    try:
        fid = data.get("file_id")
        col = data.get("collection", "primary").lower()

        new_name = data.get("new_name", "").strip()
        add_caption = data.get("add_caption", "").strip()
        target_col = data.get("target_collection", col).lower()
        quality = data.get("quality_override") if "quality_override" in data else None
        if quality is not None and (not isinstance(quality, str) or len(quality.strip()) > 40 or any(ord(c) < 32 for c in quality)):
            return api_error("Quality must be a single line of at most 40 characters.")

        if not fid or col not in FILE_COLLECTIONS or target_col not in FILE_COLLECTIONS:
            return api_error("Missing structural inputs!")

        if "master" in (col, target_col) and col != target_col:
            return fast_json_response(
                {"error": "All catalog is auto-managed — move between Primary, Cloud and Archive only."},
                status=400)

        doc = await COLLECTIONS[col].find_one({"_id": fid})
        if not doc:
            return api_error("File not found in database!", 404)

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
                return api_error("A copy already exists in the destination collection. No files were changed; choose another collection.", 409)
            except Exception:
                logger.exception("Destination insert failed or timed out during collection move")
                return api_error("Move could not be confirmed. Check both collections before retrying; the original was not deleted.", 500)
            try:
                removed = await COLLECTIONS[col].delete_one(
                    {"_id": fid, "$expr": {"$eq": ["$$ROOT", {"$literal": doc}]}})
            except Exception:
                logger.exception("Source removal failed or timed out during collection move")
                return api_error("The destination copy was created, but source removal could not be confirmed. Check both collections before retrying.", 500)
            if not removed.deleted_count:
                return api_error("The source changed during the move. The destination copy was kept; check both collections before retrying.", 409)
            master = FILE_COLLECTIONS.get('master')
            if master is not None:
                try:
                    await master.update_one({'_id': fid}, {'$addToSet': {'sources': target_col}})
                    await master.update_one({'_id': fid}, {'$pull': {'sources': col}})
                except Exception:
                    logger.exception('Master source metadata update failed after collection move')
                    return api_error("The file moved, but the All catalog could not be updated. Check the library before retrying.", 500)
        else:
            update = {"$set": update_fields}
            if clear_quality:
                update["$unset"] = {"quality_override": ""}
            await COLLECTIONS[col].update_one({"_id": fid}, update)

        await propagate_file_edit(
            fid,
            name=new_name or None,
            caption=add_caption,
            quality=(quality.strip() if (quality is not None and quality.strip()) else None),
            clear_quality=clear_quality,
        )

        if new_name:
            await groups.update_many({"files.id": fid}, {
                "$set": {"files.$.name": new_name, "scanned_at": 0, "updated_at": int(time.time())},
                "$addToSet": {"auto_keys": {"$each": sorted(_file_auto_keys(new_name))}}})
        if col != target_col:
            await groups.update_many({"thumb_fid": fid, "thumb_col": col}, {"$set": {
                "thumb_col": target_col, "thumb_revision": uuid.uuid4().hex, "updated_at": int(time.time())}})
            thumb_cache.pop(f"{col}:{fid}", None)
            thumb_cache.pop(f"{target_col}:{fid}", None)

        try:
            if quality is not None:
                await reconcile_manual_resolution(fid, clear_quality=clear_quality)
        except Exception:
            logger.exception("File edit saved, but manual resolution status could not be synchronized")
            return fast_json_response({"partial": True, "error": "File changes were saved, but failed-list status could not be synchronized. Please retry."}, status=500)
        return fast_json_response({"success": True})
    except Exception as e:
        logger.error(f"Edit/Transfer Error: {e}")
        return api_error(str(e), 500)
    finally:
        _invalidate_search_caches()


async def _group_cleanup(pull_ids=None, strict=False, dissolve_ids=()):
    try:
        affected = set(dissolve_ids)
        if pull_ids:
            async for group in groups.find({"file_ids": {"$in": pull_ids}}, {"_id": 1}):
                affected.add(str(group["_id"]))
            await groups.update_many({"file_ids": {"$in": pull_ids}}, {"$pull": {
                "file_ids": {"$in": pull_ids}, "files": {"id": {"$in": pull_ids}},
                "episode_order": {"$in": pull_ids}, "episode_labels": {"id": {"$in": pull_ids}}, "quality_labels": {"id": {"$in": pull_ids}}}})
            await groups.update_many({"thumb_fid": {"$in": pull_ids}},
                                     {"$set": {"thumb_fid": "", "thumb_col": ""}})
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
        if name in ('primary', 'cloud', 'archive', 'master') and fid:
            by_id[fid].add(name)
    async with _AUTO_GROUP_LOCK:
        ids = list(by_id)
        for start in range(0, len(ids), 200):
            batch = ids[start:start + 200]
            remaining = {}
            for name, col in FILE_COLLECTIONS.items():
                if name == 'master':
                    continue
                async for doc in col.find({'_id': {'$in': batch}}, {'file_name': 1}):
                    remaining.setdefault(doc['_id'], (name, doc))
                    # A partial or uncertain delete may leave this exact copy
                    # live; it must not be treated as a removed thumbnail source.
                    by_id[doc['_id']].discard(name)
            batch = [fid for fid in batch if by_id[fid]]
            pull = [fid for fid in batch if 'master' in by_id[fid] or fid not in remaining]
            for fid in batch:
                if fid not in remaining or 'master' in by_id[fid]:
                    continue
                source, doc = remaining[fid]
                await groups.update_many({'files.id': fid}, {'$set': {
                    'files.$.name': str(doc.get('file_name') or ''), 'updated_at': int(time.time())}})
                await groups.update_many({'thumb_fid': fid, 'thumb_col': {'$in': list(by_id[fid])}},
                                         {'$set': {'thumb_col': source, 'updated_at': int(time.time())}})
            await _group_cleanup(pull_ids=pull, strict=True)
            for fid in batch:
                for col in FILE_COLLECTIONS:
                    thumb_cache.pop(f'{col}:{fid}', None)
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
        await groups.update_many({"files.id": fid}, {"$set": {
            "files.$.name": str(remaining.get("file_name") or ""), "updated_at": now}})
        await groups.update_many({"thumb_fid": fid, "thumb_col": deleted_col},
                                 {"$set": {"thumb_col": source, "updated_at": now}})
        await _group_cleanup(strict=True)
