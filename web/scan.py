import asyncio
import logging
import time
from collections import defaultdict

from aiohttp import web
from pymongo import UpdateMany

from database.store import FILE_COLLECTIONS, groups
from web.grouping import (
    AUTO_QUALITY_MAX,
    AUTO_SERIES_MAX,
    auto_group_plan,
    duration_seconds,
    episode_identity,
    group_type,
    quality_title_key,
    series_key,
)
from web.http import fast_json_response
from web.identity import require_admin
from web.membership import (
    _AUTO_GROUP_LOCK,
    _auto_persist,
    _mark_scanned,
    _persist_joins,
)
from web.results import _file_auto_keys, _join_compatible, _row_name, _stored_auto_keys
from web.search_cache import _invalidate_search_caches

logger = logging.getLogger(__name__)
routes = web.RouteTableDef()


SCAN_STATE = {"running": False}
_SCAN_TASK = None


def start_group_scan():
    global _SCAN_TASK
    if SCAN_STATE.get("running"):
        return None
    SCAN_STATE.update(running=True, phase="starting", scanned=0, total=0, created=0,
                      added=0, skipped_big=0, skipped_keys=[], fixed_marks=0, existing_groups=0,
                      multi_buckets=0, error="", started=time.time(), finished=0)
    try:
        task = asyncio.create_task(_scan_all_groups())
    except BaseException:
        SCAN_STATE.update(running=False, phase="error", error="Could not start group scan", finished=time.time())
        raise
    _SCAN_TASK = task

    def completed(done):
        global _SCAN_TASK
        if _SCAN_TASK is done:
            _SCAN_TASK = None
            if SCAN_STATE.get("running"):
                SCAN_STATE.update(running=False, phase="cancelled", error="Scan stopped", finished=time.time())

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
    st.update(running=True, phase="Loading saved groups", scanned=0, total=0, created=0,
              added=0, skipped_big=0, skipped_keys=[], fixed_marks=0, existing_groups=0,
              multi_buckets=0, error="", started=time.time(), finished=0)
    try:
        existing = [group async for group in groups.find({})]
        st["existing_groups"] = len(existing)
        owner = {fid: str(group["_id"]) for group in existing for fid in (group.get("file_ids") or [])}
        master_scan = "master" in FILE_COLLECTIONS
        scan_cols = {"master": FILE_COLLECTIONS["master"]} if master_scan else FILE_COLLECTIONS
        for col in scan_cols.values():
            try:
                st["total"] += await col.estimated_document_count()
            except Exception:
                pass

        st["phase"] = "Scanning files"
        canonical, runtimes, locations = {}, defaultdict(set), defaultdict(list)
        excluded_ids, fix_set, fix_unset = set(), defaultdict(list), defaultdict(list)
        projection = {"file_name": 1, "duration": 1, "duration_seconds": 1,
                      "group_id": 1, "group_auto_excluded": 1}
        for cname, col in scan_cols.items():
            async for doc in col.find({}, projection).batch_size(2000):
                st["scanned"] += 1
                if st["scanned"] % 2000 == 0:
                    await asyncio.sleep(0)
                fid = doc["_id"]
                canonical.setdefault(fid, {"_id": fid, "file_name": str(doc.get("file_name") or "")})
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
                    await groups.update_one({"_id": group["_id"], "file_ids": group.get("file_ids", [])},
                                            {"$addToSet": {"auto_keys": {"$each": keys}}})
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
            matches.sort(key=lambda group: (group_type(group) != "series", str(group["_id"])))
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

        available = [row for fid, row in canonical.items() if fid not in owner and fid not in excluded_ids]
        plans = auto_group_plan(available, excluded_ids)
        st["multi_buckets"] = len(plans)
        series_ids = {fid for plan in plans if plan["kind"] == "series" for fid, _ in plan["items"]}
        series_counts, quality_counts = defaultdict(list), defaultdict(list)
        for row in available:
            name, fid = _row_name(row), row["_id"]
            if episode_identity(name) and series_key(name):
                series_counts[series_key(name)].append(row)
            if fid not in series_ids and quality_title_key(name) and duration_seconds(row):
                quality_counts[(quality_title_key(name), duration_seconds(row), episode_identity(name))].append(row)
        for key, rows in series_counts.items():
            if len(rows) > AUTO_SERIES_MAX and len({episode_identity(_row_name(row)) for row in rows}) >= 2:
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
                async for group in groups.find({"_id": {"$in": gids[start:start + 1000]}}, {"file_ids": 1}):
                    live_members[str(group["_id"])] = set(group.get("file_ids") or [])
            per_col = defaultdict(list)
            for (cname, gid), ids in fix_set.items():
                current = live_members.get(gid, set())
                ids = list({fid for fid in ids if fid in current})
                for start in range(0, len(ids), 1000):
                    per_col[cname].append(UpdateMany(
                        {"_id": {"$in": ids[start:start + 1000]}, "group_auto_excluded": {"$ne": True}},
                        {"$set": {"group_id": gid}}))
            for cname, ops in per_col.items():
                for start in range(0, len(ops), 500):
                    await FILE_COLLECTIONS[cname].bulk_write(ops[start:start + 500], ordered=False)
                    await asyncio.sleep(0)

            stale_ids = {fid for ids in fix_unset.values() for fid in ids}
            still_owned = set()
            stale_list = list(stale_ids)
            for start in range(0, len(stale_list), 1000):
                async for group in groups.find({"file_ids": {"$in": stale_list[start:start + 1000]}}, {"file_ids": 1}):
                    still_owned.update(fid for fid in (group.get("file_ids") or []) if fid in stale_ids)
            for (cname, observed), ids in fix_unset.items():
                ids = [fid for fid in ids if fid not in still_owned]
                ops = [UpdateMany({"_id": {"$in": ids[start:start + 1000]}, "group_id": observed},
                                  {"$unset": {"group_id": ""}})
                       for start in range(0, len(ids), 1000)]
                for start in range(0, len(ops), 500):
                    await FILE_COLLECTIONS[cname].bulk_write(ops[start:start + 500], ordered=False)
            st["fixed_marks"] = sum(len(set(ids)) for ids in fix_set.values()) + sum(len(ids) for ids in fix_unset.values())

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
        logger.info(f"🗂️ Group scan done: scanned={st.get('scanned')}/{st.get('total')} "
                    f"existing_groups={st.get('existing_groups')} buckets={st.get('multi_buckets')} "
                    f"created={st.get('created')} added={st.get('added')} fixed_marks={st.get('fixed_marks')} "
                    f"skipped_big={st.get('skipped_big')} err={st.get('error')}")
        if st.get("skipped_keys"):
            logger.info("🗂️ Skipped large buckets: " + " | ".join(st["skipped_keys"]))

@routes.post("/api/group/scan_all")
async def api_group_scan_all(req):
    await require_admin(req)
    if not start_group_scan():
        return fast_json_response({"started": False, "running": True})
    return fast_json_response({"started": True})


@routes.get("/api/group/scan_status")
async def api_group_scan_status(req):
    await require_admin(req)
    return fast_json_response({k: v for k, v in SCAN_STATE.items()})
