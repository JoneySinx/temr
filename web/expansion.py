import asyncio
import logging
import time
from collections import defaultdict

from database import recent
from database.files import get_files_by_ids
from database.group_search import get_groups_by_ids, search_groups
from database.search import find_phrase_files, get_search_results
from database.store import FILE_COLLECTIONS, FILE_PROJECTION, groups
from utils import get_duration_str
from web import search_cache
from web.grouping import (
    AUTO_SERIES_MAX,
    duration_seconds,
    episode_identity,
    group_type,
    quality_title_key,
    series_key,
)
from web.membership import (
    GROUP_RESCAN_SECS,
    _auto_persist,
    _confirm_joined_members,
    _mark_scanned,
    _persist_joins,
)
from web.results import (
    _build_results_list,
    _live_group_files,
    _manual_map,
    _row_name,
    group_results,
)
from web.search_cache import _GH_CACHE, _GH_TTL, _SIB_CACHE, _SIB_TTL
from web.ui import DEFAULT_MEDIA_MODE

logger = logging.getLogger(__name__)


async def _siblings(key):
    now = time.time()
    cache_key = (recent._recent_generation, key)
    cached = _SIB_CACHE.get(cache_key)
    if cached and cached[0] > now:
        return cached[1]
    epoch = search_cache.epoch
    try:
        docs = await asyncio.wait_for(find_phrase_files(key, AUTO_SERIES_MAX + 1), timeout=4)
    except Exception as e:
        logger.warning(f"siblings lookup failed for '{key}': {e}")
        return None
    docs = [doc for doc in docs if quality_title_key(doc.get("file_name")) == key
            or (episode_identity(doc.get("file_name")) and series_key(doc.get("file_name")) == key)]
    if epoch == search_cache.epoch:
        _SIB_CACHE[cache_key] = (now + _SIB_TTL, docs)
    return docs


async def _expand_groups(results_list, manual, mode, joins=None, siblings=True, blocked=None):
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
            if group and ((group.get("scanned_at") or 0) + GROUP_RESCAN_SECS > now
                          or not group.get("auto_keys")):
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
                owners = await _manual_map(list(candidates.values()), possible_joins, blocked)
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
            done = [gid for gid, wanted in key_groups.items()
                    if wanted and all(key in sib_of and sib_of[key] is not None for key in wanted)]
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
        async for g in groups.find({"file_ids": {"$in": ids}},
                                   {"file_ids": 1, "num": 1, "group_type": 1}):
            if len(set(g.get("file_ids") or [])) < 2:
                continue
            for fid in g.get("file_ids") or []:
                if fid in wanted:
                    owners[fid] = g
        out = []
        for r in results_list:
            g = owners.get(r.get("file_id"))
            gid = str(g["_id"]) if g else ""
            out.append(dict(r, gid=gid, group_num=(g.get("num") or gid) if g else "",
                            group_type=group_type(g) if g else ""))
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
        updated = [dict(row, name=_row_name(fresh[row["file_id"]]),
                        duration_seconds=duration_seconds(fresh[row["file_id"]]),
                        duration=get_duration_str(duration_seconds(fresh[row["file_id"]])))
                   if row.get("file_id") in fresh else row for row in rows]
        return updated, set(fresh)
    except Exception as exc:
        logger.warning(f"group metadata lookup failed: {exc}")
        return rows, set()


async def _finalize(results_list, want_group, mode=DEFAULT_MEDIA_MODE, siblings=True):
    if not want_group:
        return await _annotate_raw_groups(results_list)
    anchors = {row.get("file_id") for row in results_list if row.get("file_id")}
    joins = []
    blocked = {row.get("file_id") for row in results_list if row.get("group_auto_excluded")}
    results_list, checked = await _refresh_group_rows(results_list, blocked, anchors)
    manual = await _manual_map(results_list, joins, blocked)
    results_list = await _expand_groups(results_list, manual, mode, joins, siblings, blocked)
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
            results_list = [dict(row, name=_row_name(fresh[row["file_id"]]),
                                 duration_seconds=duration_seconds(fresh[row["file_id"]]),
                                 duration=get_duration_str(duration_seconds(fresh[row["file_id"]])))
                            if row.get("file_id") in fresh else row for row in results_list]
        results_list = await _expand_groups(results_list, manual, mode, siblings=False, blocked=blocked)
        out = group_results(results_list, manual, blocked)
    return [row for row in out if (any(v.get("file_id") in anchors for v in row.get("variants", []))
                                   if row.get("group") else row.get("file_id") in anchors)]


async def _group_hits(q):
    key = (recent._recent_generation, q.lower())
    c = _GH_CACHE.get(key)
    now = time.time()
    if c and c[0] > now:
        return c[1]
    epoch = search_cache.epoch
    gs = await search_groups(q)
    if gs is None:
        return None
    gs = list(gs)
    try:
        have = {g["_id"] for g in gs}
        docs, _, _, _ = await get_search_results(q, 600, offset=0, collection_type="all",
                                                 bypass_count=True, grouped_only=True)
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
    if epoch == search_cache.epoch:
        _GH_CACHE[key] = (now + _GH_TTL, gs)
    return gs


async def _group_cards(page_groups, mode, *, master_only=False):
    ids = list(dict.fromkeys(m for g in page_groups for m in g.get("file_ids", []) if m))
    master = FILE_COLLECTIONS.get("master")
    if master_only and master is not None:
        docs = []
        for start in range(0, len(ids), 1000):
            batch = ids[start:start + 1000]
            docs.extend(await master.find({"_id": {"$in": batch}},
                        {**FILE_PROJECTION, "sources": 1}).to_list(length=len(batch)))
        # Legacy rows may lack source labels. Fetch IDs only, never file metadata.
        legacy = [d["_id"] for d in docs if not d.get("sources")]
        labels = defaultdict(list)
        if legacy:
            async def find_labels(name, col):
                async for hit in col.find({"_id": {"$in": legacy}}, {"_id": 1}):
                    labels[hit["_id"]].append(name)
            await asyncio.gather(*(find_labels(n, c) for n, c in FILE_COLLECTIONS.items() if n != "master"),
                                 return_exceptions=True)
        for d in docs:
            d.update(source_col="master", copies=sorted(d.get("sources") or labels[d["_id"]]))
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
