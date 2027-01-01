import asyncio
import logging
import re
import time

from lru import LRU
from pymongo.errors import OperationFailure

from database.queries import _build_regex, _strict_text_query, text_index_unavailable
from database.store import actors, groups
from shared_work import shared_read

logger = logging.getLogger(__name__)


# file_ids is the authoritative ordered list; files stores searchable ID/name snapshots.
GROUP_PROJECTION = {"name": 1, "num": 1, "file_ids": 1, "files": 1, "auto_created": 1, "auto_keys": 1, "excluded": 1,
                    "group_type": 1, "episode_order": 1, "episode_labels": 1, "quality_labels": 1, "episode_meta": 1,
                    "actors": 1, "caption": 1,
                    "thumb_fid": 1, "thumb_col": 1, "thumb_url": 1, "thumb_revision": 1, "updated_at": 1,
                    "scanned_at": 1}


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
    result = await shared_read(_group_tag_reads, key, _lookup_group_tags, raw, regex, limit)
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
            query = {"$or": [{"num": {"$in": list(numbers)}},
                             {"_id": {"$in": list(numbers.values())}}]}
            by_num, by_id = {}, set()
            async for row in groups.find(query, {"num": 1}):
                gid = str(row["_id"])
                by_id.add(gid)
                if row.get("num") in numbers:
                    by_num[row["num"]] = gid
            matches = (by_num.get(n, gid if gid in by_id else None) for n, gid in numbers.items())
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
                acur = actors.find({"$or": [{"name": regex}, {"tags": regex}]}, {"name": 1})
                names = [a.get("name") for a in await acur.limit(200).to_list(length=200) if a.get("name")]
                if names:
                    ecur = groups.find({"$or": [{"actors": {"$in": names}}, {"episode_meta.actors": {"$in": names}}]}, {"_id": 1})
                    return await ecur.limit(limit).to_list(length=limit)
            except Exception as exc:
                logger.debug(f"group_tag_gids actor expansion failed: {exc}")
            return []

        # Independent direct-tag and actor lookups can run together. Preserve
        # direct matches first and keep actor lookup failures non-fatal.
        direct, expanded = await asyncio.gather(direct_tags(), actor_tags(), return_exceptions=True)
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
            return await groups.find({"_id": {"$in": ids}},
                                     GROUP_PROJECTION).limit(limit).to_list(length=limit)
        except Exception as e:
            logger.warning(f"search_groups id lookup failed: {e}")
            return None
    try:
        regex = _build_regex(raw)
        strict = _strict_text_query(raw)
        docs = []
        if strict:
            try:
                cur = groups.find({"$text": {"$search": strict}}, {**GROUP_PROJECTION, "score": {"$meta": "textScore"}})
                cur = cur.sort([("score", {"$meta": "textScore"})]).limit(limit)
                docs = await cur.to_list(length=limit)
            except (OperationFailure, NotImplementedError) as exc:
                if not text_index_unavailable(exc):
                    raise
        if not docs and regex:
            docs = await groups.find(group_match_filter(regex), GROUP_PROJECTION).limit(limit).to_list(length=limit)
        try:
            tag_ids = await group_tag_gids(raw, regex)
            if tag_ids:
                extra = await groups.find({"_id": {"$in": tag_ids}},
                                          GROUP_PROJECTION).limit(limit).to_list(length=limit)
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
        docs = await groups.find({"_id": {"$in": ids}}, GROUP_PROJECTION).to_list(length=len(ids))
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
            group = await groups.find_one({"_id": gid, "file_ids": fid}, GROUP_PROJECTION)
            if group:
                return group
        return await groups.find_one({"file_ids": fid}, GROUP_PROJECTION)
    except Exception as e:
        logger.warning(f"get_group_for_file error: {e}")
        return None
