import asyncio
import time
from copy import deepcopy
from functools import wraps
from heapq import merge
from itertools import islice

from lru import LRU

from database.queries import _tag_docs
from database.store import (
    COLLECTIONS,
    FILE_PROJECTION,
    RECENT_ORDER,
    _master_col,
    archive,
    cloud,
    primary,
)

_recent_pages = LRU(16)
_recent_positions = LRU(256)
_recent_generation = 0


def invalidate_recent():
    global _recent_generation
    _recent_generation += 1
    _recent_pages.clear()
    _recent_positions.clear()


def _changes_library(operation):
    @wraps(operation)
    async def wrapped(*args, **kwargs):
        try:
            return await operation(*args, **kwargs)
        finally:
            invalidate_recent()
    return wrapped


def _after_recent(position):
    if position is None:
        return {}
    when, fid = position
    return {"$or": [{"added_on": {"$lt": when}},
                    {"added_on": when, "_id": {"$lt": fid}},
                    {"added_on": None}]}


async def get_recent_files(max_results, offset=0, collection_type="all", *,
                           cache_first=False, ordered_sources=None):
    """Merge the Mini App timeline or preserve the dashboard's source order."""
    if ordered_sources is not None:
        named = ordered_sources
    elif collection_type == "all" and _master_col() is None:
        named = {"primary": primary, "cloud": cloud, "archive": archive}
    else:
        name = "master" if collection_type == "all" else collection_type
        named = {name: COLLECTIONS.get(name, primary)}
    sources = tuple(named.values())
    timeline = len(named) > 1 and ordered_sources is None
    proj = {**FILE_PROJECTION, "added_on": 1}
    # Numeric offsets remain valid for old clients and arbitrary jumps.
    # A sequential request resumes each source after its last emitted document.
    generation = _recent_generation
    key = (timeline, max_results, tuple((name, id(col)) for name, col in named.items()))
    now = time.monotonic()
    if cache_first and not offset and key in _recent_pages:
        expiry, snapshot = _recent_pages[key]
        if expiry > now:
            return deepcopy(snapshot)
    positions = {}
    skip = offset
    if offset and (key, offset) in _recent_positions:
        expiry, saved = _recent_positions[key, offset]
        if expiry > now:
            positions = saved.copy()
            skip = 0

    if timeline:
        take = skip + max_results + 1
        # Deep numeric offsets need only ordering keys for skipped records.
        compact = skip >= 4 * max_results
        fields = {"_id": 1, "added_on": 1} if compact else proj

        async def read(col):
            cursor = col.find(_after_recent(positions.get(col.name.lower())), fields).sort(RECENT_ORDER).limit(take)
            return _tag_docs(await cursor.to_list(length=take), col.name.lower())

        batches = await asyncio.gather(*(read(col) for col in sources))
        ordered = merge(*batches, key=lambda d: (d.get("added_on") or 0, str(d["_id"])), reverse=True)
        docs = list(islice(ordered, skip, take))
        if compact:
            async def load_page(col):
                name = col.name.lower()
                ids = [d["_id"] for d in docs[:max_results] if d["source_col"] == name]
                if not ids:
                    return {}
                rows = await col.find({"_id": {"$in": ids}}, proj).to_list(length=len(ids))
                return {(name, d["_id"]): d for d in _tag_docs(rows, name)}

            pages = await asyncio.gather(*(load_page(col) for col in sources))
            lookup = {key: row for page in pages for key, row in page.items()}
            keys = [(d["source_col"], d["_id"]) for d in docs[:max_results]]
            page = [lookup[key] for key in keys if key in lookup]
        else:
            page = docs[:max_results]
    else:
        docs = []
        # For ordered sources only the last consumed source can have more rows.
        resume = next(iter(positions), None)
        for name, col in named.items():
            if resume and name != resume:
                continue
            resume = None
            take = max_results + 1 - len(docs)
            query = _after_recent(positions.get(name))
            cursor = col.find(query, proj).sort(RECENT_ORDER).skip(skip).limit(take)
            rows = await cursor.to_list(length=take)
            if not rows and skip:
                skip = max(0, skip - await col.count_documents(query))
                continue
            docs.extend(_tag_docs(rows, name))
            skip = 0
            if len(docs) > max_results:
                break
        page = docs[:max_results]

    nxt = offset + max_results if len(docs) > max_results else ""
    if generation == _recent_generation:
        if cache_first and not offset:
            _recent_pages[key] = (now + 3, deepcopy((page, nxt)))
        if nxt and (not skip or not timeline) and all(
                isinstance(d.get("added_on"), (float, int)) for d in page):
            if not timeline:
                positions = {}
            for doc in (page if timeline else page[-1:]):
                positions[doc["source_col"]] = (doc["added_on"], doc["_id"])
            _recent_positions[key, nxt] = (now + 60, positions)
    return page, nxt
