import hashlib
import hmac
import logging
import re
import time
import uuid

from aiohttp import web

from database import files
from database.files import get_files_by_ids
from database.metadata import doc_resolution_text
from database.queries import _build_regex
from database.store import FILE_COLLECTIONS, actors, groups
from web.file_routes import _group_cleanup
from web.grouping import (
    AUTO_SERIES_MAX,
    GROUP_TYPES,
    ambiguous_episode,
    assign_episode_labels,
    episode_assignments,
    episode_identity,
    episode_sort_key,
    group_type,
    order_series,
)
from web.http import api_error, fast_json, fast_json_response, private_json, read_object
from web.identity import require_admin
from web.media_urls import file_thumbnail, group_cover
from web.membership import (
    _AUTO_GROUP_LOCK,
    _mark_files,
    _next_group_num,
    _serialize_group_writes,
)
from web.results import (
    _display_group_name,
    _episode_meta,
    _episode_updates,
    _file_auto_keys,
    _quality_description,
    _quality_labels,
    _quality_updates,
    _with_episode_meta,
)
from web.search_cache import _invalidate_search_caches, thumb_cache

logger = logging.getLogger(__name__)
routes = web.RouteTableDef()


@routes.get("/api/group/list")
async def api_group_list(req):
    await require_admin(req)
    q = req.query.get("q", "").strip().lstrip("#").strip()
    exact = await groups.find_one({"_id": q}) if q.isdigit() else None
    if not q:
        flt = {}
    elif q.isdigit():
        flt = {"_id": {"$ne": q}, "name": {"$regex": re.escape(q), "$options": "i"}}
    else:
        flt = {"name": {"$regex": re.escape(q), "$options": "i"}}

    def summary(g):
        return {"id": str(g["_id"]), "num": g.get("num", ""), "name": _display_group_name(g),
                "group_type": group_type(g), "count": len(g.get("file_ids", []))}

    out = [summary(exact)] if exact else []
    async for g in groups.find(flt).sort("updated_at", -1).limit(25 - len(out)):
        out.append(summary(g))
    return fast_json_response({"groups": out})


def _group_preview_signature(group):
    def pairs(key, value_key):
        return [[str(item.get("id") or ""), str(item.get(value_key) or "")]
                for item in (group.get(key) or []) if isinstance(item, dict)]

    visible = {
        "id": str(group["_id"]), "num": str(group.get("num") or group["_id"]),
        "name": str(group.get("name") or ""), "type": group_type(group),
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
    return fast_json_response({"error": "Target group changed. Please review it again.", "code": "target_changed"}, status=409)


def _check_group_preview(data, group):
    if "expected_target" not in data:
        return None
    expected = data["expected_target"]
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        return api_error("Invalid target preview. Please look up the group again.")
    if not hmac.compare_digest(expected, _group_preview_signature(group)):
        return _target_changed_response()
    return None


def _preview_write_filter(group, require_preview):
    flt = {"_id": group["_id"]}
    if require_preview:
        for key in ("num", "name", "group_type", "instance_id", "file_ids", "files", "episode_order", "episode_labels", "quality_labels", "episode_meta",
                    "thumb_url", "thumb_fid", "thumb_col", "thumb_revision", "created_at"):
            flt[key] = {"$eq": group[key]} if key in group else {"$exists": False}
    return flt


async def _episode_rows(group):
    names = {entry["id"]: entry.get("name") for entry in group.get("files") or []
             if isinstance(entry, dict) and entry.get("id")}
    ids = group.get("file_ids") or []
    missing = [fid for fid in ids if not names.get(fid)]
    if missing:
        names.update({d["_id"]: d.get("file_name") for d in await get_files_by_ids(missing)})
    return order_series([{"file_id": fid, "name": names.get(fid)} for fid in ids], group)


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


@routes.get("/api/group/preview")
async def api_group_preview(req):
    await require_admin(req)
    gid = req.query.get("id", "").strip()
    if gid.startswith("#"):
        gid = gid[1:].strip()
    if not re.fullmatch(r"[0-9]{1,64}", gid):
        return private_json({"error": "Enter a valid group number."}, status=400)
    try:
        g = await groups.find_one({"_id": gid})
        if not g:
            return private_json({"error": f"Group #{gid} was not found."}, status=404)

        members = list(g.get("file_ids") or [])
        member_set = set(members)
        ordered = ([fid for fid in (g.get("episode_order") or []) if fid in member_set]
                   if group_type(g) == "series" else [])
        ordered = list(dict.fromkeys(ordered + members))
        sample = ordered[:5]
        docs = await files.lookup_file_documents(sample, FILE_COLLECTIONS, {
            "file_name": 1, "meta": 1, "quality_override": 1, "thumb_url": 1, "thumb_revision": 1})

        labels = {item.get("id"): str(item.get("label") or "") for item in (g.get("episode_labels") or [])
                  if isinstance(item, dict) and item.get("id")}
        quality_labels = _quality_labels(g)
        preview_members = []
        for fid in sample:
            doc = docs.get(fid, {})
            source = doc.get("source_col", "")
            name = str(doc.get("file_name") or "")
            label = labels.get(fid, "") if group_type(g) == "series" else quality_labels.get(fid) or _quality_description(doc.get("quality_override"), doc_resolution_text(doc), name)[0]
            preview_members.append({"name": name or "File unavailable", "label": label,
                                    "source": source, "available": bool(doc)})

        cover, cover_label = "", ""
        custom = str(g.get("thumb_url") or "").startswith("TG_ID:")
        if custom or (g.get("thumb_fid") in member_set and g.get("thumb_col") in FILE_COLLECTIONS):
            cover = group_cover(g, custom=custom)
            cover_label = "Group cover"
        else:
            for fid in sample:
                if fid in docs:
                    cover = file_thumbnail(docs[fid])
                    cover_label = "Sample file"
                    break
        result = {"id": gid, "num": g.get("num") or gid, "name": _display_group_name(g),
                  "group_type": group_type(g), "count": len(members), "files": preview_members,
                  "more": max(0, len(members) - len(sample)), "cover": cover, "cover_label": cover_label,
                  "signature": _group_preview_signature(g)}
        if group_type(g) == "series":
            result["episodes"] = await _episode_choices(g)
        return private_json({"group": result})
    except Exception as exc:
        logger.warning(f"group preview failed: {exc}")
        return private_json({"error": "Could not load group information. Please try again."}, status=503)


def _clean_group_tags(data):
    a = c = None
    if "actors" in data:
        raw_list = data.get("actors")
        if not isinstance(raw_list, list):
            raise ValueError("Actors list must be a list of names.")
        a = list(dict.fromkeys(str(x).strip()[:120] for x in raw_list if str(x or "").strip()))[:50]
    if "caption" in data:
        c = str(data.get("caption") or "").strip()[:500]
    return a, c


async def _check_episode_add(target, items, episode):
    if not target or group_type(target) != "series" or not isinstance(episode, dict) or len(items) != 1:
        return "Select one file and a saved series."
    fid, name = items[0]
    members = target.get("file_ids") or []
    if fid not in members and len(members) >= AUTO_SERIES_MAX:
        return "Series is full."
    key = episode.get("key")
    exists = any(option["key"] == key for option in await _episode_choices(target))
    if episode.get("create") is True:
        if not isinstance(key, str) or not re.fullmatch(r"(?:S[0-9]{2})?E(?:[0-9]{2}|[1-9][0-9]{2})", key) or key.endswith("E00"):
            return "Enter a valid episode number (1–999)."
        if exists:
            return "Episode already exists. Select it from the list."
    elif not exists:
        return "Episode changed. Refresh the series."
    if ambiguous_episode(name):
        return "A multi-episode file cannot be assigned to a single episode."
    if fid in members and (episode_assignments(target).get(fid) or episode_identity(name)) == key:
        return "File is already in this episode."
    return None


def _group_cover_fields(data, members):
    fields = {}
    if "thumb_file_id" in data:
        fid = str(data.get("thumb_file_id") or "").strip()
        col = str(data.get("thumb_col") or "").strip().lower()
        if fid and (col not in FILE_COLLECTIONS or fid not in members):
            raise ValueError("Thumbnail must be a file in this group and in a file collection.")
        fields.update(thumb_fid=fid, thumb_col=col if fid else "")
    if data.get("clear_custom"):
        fields["thumb_url"] = ""
    if fields:
        fields["thumb_revision"] = uuid.uuid4().hex
    return fields


@routes.post("/api/group/save")
@_serialize_group_writes
async def api_group_save(req):
    await require_admin(req)
    data = await read_object(req)
    try:
        supplied = data.get("items", [])
        if not isinstance(supplied, list) or any(not isinstance(x, dict) for x in supplied):
            return api_error("Invalid file selection.")
        file_ids = list(dict.fromkeys(str(x.get("id") or "").strip() for x in supplied if x.get("id")))
        gid = str(data.get("group_id") or "").strip()
        name = str(data.get("name") or "").strip()[:200]
        requested_type = data.get("group_type", "quality")
        if not isinstance(requested_type, str) or requested_type not in GROUP_TYPES:
            return api_error("Choose quality or series.")
        if not file_ids:
            return api_error("Select a file.")

        target = await groups.find_one({"_id": gid}) if gid else None
        if gid and not target:
            return api_error("Group not found.", 404)
        if target:
            preview_error = _check_group_preview(data, target)
            if preview_error is not None:
                return preview_error
        if not gid and not name:
            return api_error("Enter a group name.")
        if not gid and len(file_ids) < 2:
            return api_error("A group needs at least 2 distinct files.")
        try:
            clean_actors, clean_caption = _clean_group_tags(data)
        except ValueError as exc:
            return api_error(str(exc))
        docs = await get_files_by_ids(file_ids)
        by_id = {d["_id"]: d for d in docs}
        if any(fid not in by_id for fid in file_ids):
            return api_error("Some selected files no longer exist. Refresh and try again.")
        items = [(fid, str(by_id[fid].get("file_name") or "")) for fid in file_ids]
        episode = data.get("episode")
        if "episode" in data:
            problem = await _check_episode_add(target, items, episode)
            if problem:
                return api_error(problem, 409)
        auto_keys = sorted(set().union(*(_file_auto_keys(name) for _, name in items)))
        try:
            cover = _group_cover_fields(data, set(file_ids).union((target or {}).get("file_ids") or []))
            episode_data = _episode_updates(data, file_ids) if not target else {}
            if not target:
                episode_data.update(_quality_updates(data, file_ids))
        except ValueError as exc:
            return api_error(str(exc))
        now = int(time.time())

        if target:
            saved_type = group_type(target)
            num, name = target.get("num") or gid, target.get("name", "")
            fresh = [(i, n) for i, n in items if i not in (target.get("file_ids") or [])]
            add = {"file_ids": {"$each": file_ids}}
            if fresh:
                add["files"] = {"$each": [{"id": i, "name": n} for i, n in fresh]}
            if auto_keys:
                add["auto_keys"] = {"$each": auto_keys}
            changes = {"updated_at": now, "scanned_at": 0, "manual_edit": True, **cover}
            if episode and episode.get("create") and target.get("episode_order"):
                # Insert a missing episode without reordering the admin's other entries.
                rank = episode_sort_key(episode["key"])

                ordered = [r for r in await _episode_rows(target) if r["file_id"] != file_ids[0]]
                pos = next((i for i, r in enumerate(ordered) if r["episode_detected_label"]
                            and episode_sort_key(r["episode_detected_label"]) > rank), len(ordered))
                changes["episode_order"] = [r["file_id"] for r in ordered]
                changes["episode_order"].insert(pos, file_ids[0])
            if episode and not fresh:
                fid, filename = items[0]
                files = [entry for entry in target.get("files") or [] if entry.get("id") != fid]
                files.append({"id": fid, "name": filename, "episode_key": episode["key"]})
                result = await groups.update_one(_preview_write_filter(target, True), {
                    "$set": {**changes, "files": files},
                    "$pull": {"episode_labels": {"id": fid}}})
                if not result.matched_count:
                    return _target_changed_response()
                _invalidate_search_caches()
                return fast_json_response({"success": True, "group_id": gid, "num": num,
                                          "group_name": name, "group_type": saved_type})
            if episode:
                add["files"]["$each"][0]["episode_key"] = episode["key"]
            result = await groups.update_one(_preview_write_filter(target, bool(episode) or "expected_target" in data), {"$addToSet": add,
                "$set": changes,
                "$pull": {"excluded": {"$in": file_ids}}})
            if not result.matched_count:
                return _target_changed_response()
        else:
            num = await _next_group_num()
            gid = str(num)
            saved_type = requested_type
            members = [{"id": i, "name": n} for i, n in items]
            if saved_type == "series" and episode_data.get("episode_labels"):
                members = assign_episode_labels({"file_ids": file_ids, "files": members}, episode_data["episode_labels"])
            await groups.insert_one({
                "_id": gid, "num": num, "name": name, "instance_id": uuid.uuid4().hex, "file_ids": file_ids,
                "actors": clean_actors or [], "caption": clean_caption or "",
                "files": members,
                "auto_keys": auto_keys, "excluded": [], "group_type": saved_type, **episode_data,
                "thumb_fid": "", "thumb_col": "", "thumb_url": "", "scanned_at": 0,
                "created_at": now, "updated_at": now, "manual_edit": True, **cover})

        if cover:
            thumb_cache.pop(f"g:{gid}", None)
        other = {"_id": {"$ne": gid}, "file_ids": {"$in": file_ids}}
        affected = [str(group["_id"]) async for group in groups.find(other, {"_id": 1})]
        await groups.update_many(other, {
            "$pull": {"file_ids": {"$in": file_ids}, "files": {"id": {"$in": file_ids}},
                      "episode_order": {"$in": file_ids}, "episode_labels": {"id": {"$in": file_ids}}, "quality_labels": {"id": {"$in": file_ids}}},
            "$addToSet": {"excluded": {"$each": file_ids}}, "$set": {"updated_at": now}})
        await groups.update_many({"_id": {"$ne": gid}, "thumb_fid": {"$in": file_ids}},
                                 {"$set": {"thumb_fid": "", "thumb_col": ""}})
        try:
            await _mark_files(file_ids, gid, strict=True)
        finally:
            if affected:
                await _group_cleanup(dissolve_ids=affected, strict=True)
            else:
                _invalidate_search_caches()
        return fast_json_response({"success": True, "group_id": gid, "num": num,
                                  "group_name": name, "group_type": saved_type})
    except Exception as e:
        logger.error(f"group save error: {e}")
        return api_error(str(e), 500)


@routes.post("/api/group/update")
@_serialize_group_writes
async def api_group_update(req):
    await require_admin(req)
    data = await read_object(req)
    try:
        gid = str(data.get("group_id") or "").strip()
        g = await groups.find_one({"_id": gid})
        if not g:
            return api_error("Group not found.", 404)
        if "rename_episode" in data:
            change = data["rename_episode"]
            if group_type(g) != "series" or not isinstance(change, dict) or not change.get("key"):
                return api_error("Select a series episode.")
            ids = [r["file_id"] for r in await _episode_rows(g)
                   if r["episode_detected_label"] == change["key"]]
            if not ids:
                return _target_changed_response()
            labels = [entry for entry in g.get("episode_labels") or [] if entry["id"] not in ids]
            labels.extend({"id": fid, "label": change.get("label")} for fid in ids)
            try:
                fields = _episode_updates({"episode_labels": labels}, g["file_ids"])
                fields.update(_quality_updates(change, ids, g))
            except ValueError as exc:
                return api_error(str(exc))
            fields["files"] = assign_episode_labels(
                g, fields["episode_labels"], pin=dict.fromkeys(ids, change["key"]))
            meta = _episode_meta(g, change["key"])
            try:
                actors_list, caption = _clean_group_tags(change)
            except ValueError as exc:
                return api_error(str(exc))
            if actors_list is not None:
                meta["actors"] = actors_list
            if caption is not None:
                meta["caption"] = caption
            if "thumb_file_id" in change:
                cover = change["thumb_file_id"]
                if cover != "" and cover not in ids:
                    return api_error("Choose a file from this episode.")
                meta.update(thumb_fid=cover, thumb_url="", thumb_revision=uuid.uuid4().hex)
            fields.update(updated_at=int(time.time()), manual_edit=True, episode_meta=_with_episode_meta(g, meta))
            result = await groups.update_one(_preview_write_filter(g, True), {"$set": fields})
            if not result.matched_count:
                return _target_changed_response()
            _invalidate_search_caches()
            return fast_json_response({"success": True})
        upd = {"updated_at": int(time.time())}
        try:
            upd.update(_group_cover_fields(data, g.get("file_ids") or []))
        except ValueError as exc:
            return api_error(str(exc))
        if "group_type" in data:
            kind = data["group_type"]
            if not isinstance(kind, str) or kind not in GROUP_TYPES:
                return api_error("Choose quality or series.")
            upd["group_type"] = kind
            if kind != group_type(g):
                upd["scanned_at"] = 0
        try:
            upd.update(_episode_updates(data, g.get("file_ids") or []))
            upd.update(_quality_updates(data, g.get("file_ids") or [], g))
            if upd.get("group_type", group_type(g)) == "series" and "episode_labels" in upd:
                upd["files"] = assign_episode_labels(g, upd["episode_labels"])
        except ValueError as exc:
            return api_error(str(exc))
        if "name" in data:
            nm = str(data.get("name") or "").strip()[:200]
            if not nm:
                return api_error("Group name cannot be empty.")
            upd["name"] = nm
        if "actors" in data or "caption" in data:
            try:
                clean_actors, clean_caption = _clean_group_tags(data)
            except ValueError as exc:
                return api_error(str(exc))
            if clean_actors is not None:
                upd["actors"] = clean_actors
            if clean_caption is not None:
                upd["caption"] = clean_caption
        if data.get("clear_custom"):
            thumb_cache.pop(f"g:{gid}", None)
        upd["manual_edit"] = True
        result = await groups.update_one(_preview_write_filter(g, "files" in upd), {"$set": upd})
        if not result.matched_count:
            return _target_changed_response()
        await _group_cleanup()
        return fast_json_response({"success": True})
    except Exception as e:
        logger.error(f"group update error: {e}")
        return api_error(str(e), 500)


@routes.get("/api/actor_suggest")
async def api_actor_suggest(req):
    await require_admin(req)
    q = str(req.rel_url.query.get("q") or "").strip()
    if not q:
        return fast_json_response({"items": []})
    try:
        regex = _build_regex(q)
        if not regex:
            return fast_json_response({"items": []})
        cur = actors.find({"$or": [{"name": regex}, {"tags": regex}]}, {"name": 1}).limit(8)
        docs = await cur.to_list(length=8)
        items = [{"name": str(d.get("name") or "")} for d in docs if d.get("name")]
        return fast_json_response({"items": items})
    except Exception as e:
        logger.error(f"actor_suggest error: {e}")
        return fast_json_response({"items": []})


@routes.post("/api/group/remove_file")
@_serialize_group_writes
async def api_group_remove_file(req):
    await require_admin(req)
    data = await read_object(req)
    try:
        gid = str(data.get("group_id") or "").strip()
        fid = str(data.get("file_id") or "").strip()
        if not gid or not fid:
            return api_error("Missing inputs!")
        g = await groups.find_one({"_id": gid})
        if not g:
            return api_error("Group not found.", 404)
        if fid not in (g.get("file_ids") or []):
            return api_error("File is not in this group.")
        upd = {"$pull": {"file_ids": fid, "files": {"id": fid},
                         "episode_order": fid, "episode_labels": {"id": fid}, "quality_labels": {"id": fid}},
               "$addToSet": {"excluded": fid},
               "$set": {"updated_at": int(time.time())}}
        if g.get("thumb_fid") == fid:
            upd["$set"].update({"thumb_fid": "", "thumb_col": ""})
        await _mark_files([fid], "", expected_gid=gid, suppress_auto=True, strict=True)
        result = await groups.update_one({"_id": gid, "file_ids": fid}, upd)
        if not result.matched_count:
            _invalidate_search_caches()
            return _target_changed_response()
        await _group_cleanup(dissolve_ids=[gid], strict=True)
        return fast_json_response({"success": True, "group_deleted": not bool(await groups.find_one({"_id": gid}, {"_id": 1}))})
    except Exception as e:
        logger.error(f"group remove error: {e}")
        return api_error(str(e), 500)


@routes.post("/api/group/delete")
async def api_group_delete(req):
    await require_admin(req)
    data = await read_object(req)
    try:
        gid = str(data.get("group_id") or "").strip()
        async with _AUTO_GROUP_LOCK:
            old = await groups.find_one({"_id": gid}, {"file_ids": 1})
            if not old:
                return api_error("Group not found.", 404)
            await _mark_files(old.get("file_ids", []), "", expected_gid=gid, suppress_auto=True, strict=True)
            await groups.delete_one({"_id": gid})
        thumb_cache.pop(f"g:{gid}", None)
        await _group_cleanup()
        return fast_json_response({"success": True})
    except Exception as e:
        return api_error(str(e), 500)


@routes.post("/api/group/merge")
@_serialize_group_writes
async def api_group_merge(req):
    await require_admin(req)
    data = await read_object(req)
    try:
        src_id = str(data.get("source") or "").strip()
        tgt_id = str(data.get("target") or "").strip().lstrip("#")
        if not src_id or not tgt_id:
            return api_error("Enter a group number.")
        if src_id == tgt_id:
            return api_error("A group cannot be merged with itself.")
        src = await groups.find_one({"_id": src_id})
        tgt = await groups.find_one({"_id": tgt_id})
        if not src:
            return api_error("Source group not found.", 404)
        if not tgt:
            return fast_json_response({"error": f"Group #{tgt_id} not found."}, status=404)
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
                    if (isinstance(fid, str) and fid in members and isinstance(label, str)
                            and 0 < len(label.strip()) <= 32):
                        labels.setdefault(fid, label.strip())
            updates["quality_labels"] = [{"id": k, "label": v} for k, v in labels.items()]
        if group_type(tgt) == "series":
            if tgt.get("episode_order") or src.get("episode_order"):
                def complete_order(group):
                    saved = group.get("episode_order") or []
                    seen = set(saved)
                    return saved + [i for i in group.get("file_ids") or [] if i not in seen]
                updates["episode_order"] = list(dict.fromkeys(complete_order(tgt) + complete_order(src)))
            labels = {x.get("id"): x for x in (tgt.get("episode_labels") or []) if isinstance(x, dict)}
            for item in src.get("episode_labels") or []:
                if isinstance(item, dict) and item.get("id") not in labels:
                    labels[item.get("id")] = item
            if labels:
                updates["episode_labels"] = list(labels.values())
        result = await groups.update_one(_preview_write_filter(tgt, "expected_target" in data),
                                         {"$addToSet": add, "$set": updates})
        if not result.matched_count:
            return _target_changed_response()
        await groups.update_one({"_id": tgt_id}, {"$pull": {"excluded": {"$in": src.get("file_ids", [])}}})
        await groups.delete_one({"_id": src_id})
        try:
            await _mark_files(src.get("file_ids", []), tgt_id, strict=True)
        finally:
            thumb_cache.pop(f"g:{src_id}", None)
            await _group_cleanup()
        return fast_json_response({"success": True, "num": tgt.get("num", ""), "group_name": tgt.get("name", ""),
                                  "group_type": group_type(tgt)})
    except Exception as e:
        logger.error(f"group merge error: {e}")
        return api_error(str(e), 500)
