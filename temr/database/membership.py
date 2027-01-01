"""Resolve candidates for rebuilding a deleted group without per-file reads."""

import asyncio


async def available_members(groups, sources, members, restored):
    live = {restored}
    candidates = list(dict.fromkeys(m for m in members if str(m) != restored))
    sources = tuple(sources)
    for start in range(0, len(candidates), 256):
        batch = candidates[start : start + 256]
        claimed = set()
        async for row in groups.find(
            {"file_ids": {"$in": batch}},
            {
                "file_ids": {"$setIntersection": ["$file_ids", {"$literal": batch}]},
                "_id": 0,
            },
        ):
            claimed.update(row["file_ids"])
        wanted = [m for m in batch if m not in claimed]
        if not wanted:
            continue

        async def copies(source):
            return await source.find(
                {"_id": {"$in": wanted}}, {"group_auto_excluded": 1}
            ).to_list(length=len(wanted))

        found, excluded = set(), set()
        for rows in await asyncio.gather(*(copies(source) for source in sources)):
            for row in rows:
                found.add(row["_id"])
                if row.get("group_auto_excluded"):
                    excluded.add(row["_id"])
        live.update(map(str, found - excluded))
    return live
