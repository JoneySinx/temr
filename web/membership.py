import asyncio
import logging
import time
import uuid
from functools import wraps

from pymongo import ReturnDocument

from database.group_search import invalidate_group_tag_cache
from database.store import FILE_COLLECTIONS, group_seq, groups
from web.grouping import auto_group_plan, series_title
from web.results import (
    _file_auto_keys,
    _group_title,
    _join_compatible,
    _live_group_files,
    _manual_map,
    _next_episode,
    _row_name,
    _stored_auto_keys,
)
from web.search_cache import _invalidate_search_caches

logger = logging.getLogger(__name__)


GROUP_RESCAN_SECS = 6 * 3600


async def _mark_files(ids, gid, expected_gid=None, suppress_auto=False, strict=False, only_unassigned=False):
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
            flt["$or"] = [{"group_id": str(expected_gid)}, {"group_id": {"$exists": False}}]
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


async def _persist_joins(joins, strict=False):
    async with _AUTO_GROUP_LOCK:
        return await _persist_joins_locked(joins, strict=strict)


async def _persist_joins_locked(joins, strict=False):
    accepted, blocked = set(), set()
    try:
        by = {}
        for gid, fid, name in joins:
            by.setdefault(str(gid), {})[fid] = name
        fresh, blocked = await _live_group_files({fid for candidates in by.values() for fid in candidates})
        targets = {g["_id"]: g async for g in groups.find({"_id": {"$in": list(by)}})}
        member_meta, _ = await _live_group_files(
            fid for group in targets.values() for fid in group.get("file_ids") or [])
        for gid, candidates in by.items():
            group = targets.get(gid)
            if not group:
                continue
            claimed = set()
            async for other in groups.find({"_id": {"$ne": gid}, "file_ids": {"$in": list(candidates)}}, {"file_ids": 1}):
                claimed.update(other.get("file_ids") or [])
            excluded = set(group.get("excluded") or [])
            blocked.update(fid for fid in candidates if fid in excluded)
            keys = _stored_auto_keys(group)
            items = {fid: row for fid, row in fresh.items() if fid in candidates and fid not in blocked
                     and fid not in excluded and fid not in claimed
                     and keys.intersection(_file_auto_keys(_row_name(row)))
                     and _join_compatible(group, row, member_meta)}
            if not items:
                continue
            ids = list(items)
            flt = {"_id": gid, "file_ids": group.get("file_ids", []), "excluded": {"$nin": ids}}
            for field in ("group_type", "auto_keys"):
                flt[field] = group[field] if field in group else {"$exists": False}
            added_keys = set().union(*(_file_auto_keys(_row_name(row)) for row in items.values()))
            update = {"$addToSet": {
                "file_ids": {"$each": ids},
                "files": {"$each": [{"id": fid, "name": _row_name(row)} for fid, row in items.items()]},
                "auto_keys": {"$each": sorted(added_keys)}}}
            if any(_next_episode(group, row, member_meta) for row in items.values()):
                flt.update(auto_created=True, manual_edit={"$ne": True}, updated_at=group.get("updated_at"))
                first = _row_name(member_meta[group["file_ids"][0]])
                update["$set"] = {"group_type": "series", "name": (series_title(first) or group["name"])[:200],
                                  "updated_at": int(time.time())}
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
        await groups.update_many({"_id": {"$in": list(gids)}}, {"$set": {"scanned_at": int(time.time())}})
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
        ids = list(dict.fromkeys(v["file_id"] for card in cards
                                 for v in card.get("variants", []) if v.get("file_id")))
        try:
            fresh, blocked = await _live_group_files(ids)
            blocked.update(fid for fid in ids if fid not in fresh)
            joins = []
            resolved = await _manual_map([fresh[fid] for fid in ids if fid in fresh], joins, blocked, strict=True)
            if joins:
                accepted, excluded = await _persist_joins_locked(joins, strict=scan)
                blocked.update(excluded)
                stats["added"] = len(accepted)
                await _confirm_joined_members(resolved, joins, accepted)

            for start in range(0, len(ids), 1000):
                async for group in groups.find({"file_ids": {"$in": ids[start:start + 1000]}}):
                    for fid in group.get("file_ids") or []:
                        if fid in fresh:
                            resolved[fid] = group

            remaining = [fresh[fid] for fid in ids if fid in fresh and fid not in resolved and fid not in blocked]
            for plan in auto_group_plan(remaining, blocked):
                entries = plan["items"]
                member_ids = [fid for fid, _ in entries]
                name = _row_name(entries[0][1])
                title = series_title(name) if plan["kind"] == "series" else _group_title(name)
                num = await _next_group_num()
                gid, now = str(num), int(time.time())
                keys = set().union(*(_file_auto_keys(_row_name(row)) for _, row in entries))
                group = {
                    "_id": gid, "num": num, "name": (title or name)[:200], "instance_id": uuid.uuid4().hex,
                    "file_ids": member_ids, "files": [{"id": fid, "name": _row_name(row)} for fid, row in entries],
                    "auto_keys": sorted(keys), "excluded": [], "auto_created": True,
                    "group_type": plan["kind"], "thumb_fid": "", "thumb_col": "", "thumb_url": "",
                    "scanned_at": now, "created_at": now, "updated_at": now,
                }
                if scan:
                    group["scan_created"] = True
                await groups.insert_one(group)
                await _mark_files(member_ids, gid, only_unassigned=True, strict=scan)
                resolved.update({fid: group for fid in member_ids})
                stats["created"] += 1
                logger.info(f"🗂️ Auto {plan['kind']} group #{gid} saved ({len(member_ids)} files)")
            if stats["created"] or stats["added"]:
                _invalidate_search_caches()
        except Exception as e:
            logger.warning(f"auto group persist failed: {e}")
            if scan:
                raise
    return resolved, blocked, fresh, stats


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
            {"_id": "seq"}, {"$inc": {"n": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
        return int(d["n"])
