import asyncio
import logging
import re
import unicodedata
import weakref
from difflib import SequenceMatcher

from pymongo.errors import OperationFailure

from database.group_search import group_tag_gids, is_group_id_query
from database.queries import (
    _apply_group_filter,
    _build_regex,
    _tag_docs,
    build_query_filter,
    text_index_unavailable,
)
from database.store import (
    COLLECTIONS,
    FILE_COLLECTIONS,
    FILE_PROJECTION,
    FILE_PROJECTION_SCORED,
    _master_col,
    _master_cols_for_groups,
    archive,
    cloud,
    primary,
)

logger = logging.getLogger(__name__)


async def _search(col, raw_query, regex, offset, limit, lang=None, bypass_count=False,
                  exclude_grouped=False, grouped_only=False, cached_total=None, *,
                  plans=None, base=None, count_skipped=False):
    """Run one source of a bot, dashboard, profile or Mini App search.

    Keep the chosen text/regex ordering per source for all batches of a page.
    Only a missing text index or a genuinely empty text search needs a fallback.
    """
    plans = {} if plans is None else plans
    source = col.name.lower()
    if "_tags" not in plans:
        plans["_tags"] = await group_tag_gids(raw_query, regex) if raw_query else []
    tags = plans["_tags"]
    by_number = is_group_id_query(raw_query)

    def plan(query, scored):
        if by_number or tags:
            clause = {"group_id": {"$in": tags}}
            query = clause if by_number or not query else {"$or": [query, clause]}
            scored = False
        if query:
            query = _apply_group_filter(query, exclude_grouped, grouped_only)
        return query, scored

    async def read(query, scored):
        if not query:
            return []
        fields = FILE_PROJECTION_SCORED if scored else FILE_PROJECTION
        order = [("score", {"$meta": "textScore"}), ("_id", -1)] if scored else [("_id", -1)]
        return await col.find(query, fields).sort(order).skip(offset).limit(limit).to_list(length=limit)

    async def has_text(query):
        return bool(await col.find(query, {"_id": 1}).limit(1).to_list(length=1))

    if source in plans:
        query, scored = plans[source]
        docs = await read(query, scored)
    else:
        initial, text = base if base is not None else build_query_filter(raw_query, regex, lang)
        query, scored = plan(initial, text)
        try:
            # A tag hit can mask an empty text result. Keep filename matches
            # alongside the independently matched groups in that case.
            fallback = text and not by_number and bool(tags) and not await has_text(initial)
            if not fallback:
                docs = await read(query, scored)
                fallback = scored and not docs and (not offset or not await has_text(query))
        except (OperationFailure, NotImplementedError) as exc:
            if not text or by_number or not text_index_unavailable(exc):
                raise
            fallback = True
            cached_total = None
        if fallback:
            query, scored = plan(*build_query_filter("", regex, lang))
            docs = await read(query, scored)
        plans[source] = query, scored

    count = 0
    if docs and not bypass_count:
        if cached_total is not None:
            count = cached_total
        elif len(docs) < limit:
            count = offset + len(docs)
        else:
            count = await col.count_documents(query)
    elif not docs and offset and count_skipped and query:
        count = await col.count_documents(query)
    return _tag_docs(docs, source), count


async def ordered_search_page(sources, term, regex, offset, limit, *, plans=None, base=None,
                              lang=None, exclude_grouped=False, grouped_only=False):
    """Read one extra result to detect the end without counting every source."""
    plans = {} if plans is None else plans
    rows = []
    skip = offset
    for index, col in enumerate(sources):
        take = limit + 1 - len(rows)
        docs, skipped = await _search(
            col, term, regex, skip, take, lang, True, exclude_grouped, grouped_only,
            plans=plans, base=base, count_skipped=index + 1 < len(sources))
        rows.extend(docs)
        if len(rows) > limit:
            return rows[:limit], offset + limit
        skip = 0 if docs else max(0, skip - skipped)
    return rows, ""


async def get_search_results(query, max_results, offset=0, lang=None, collection_type="primary",
                             bypass_count=False, cached_counts=None, counts_out=None,
                             exclude_grouped=False, grouped_only=False):
    if collection_type == "all" and _master_col() is not None:
        collection_type = "master"
    term = str(query or "").strip()
    if not term:
        return [], "", 0, collection_type
    regex = _build_regex(term)
    offset = max(0, offset)
    combined = collection_type == "all"
    sources = (primary, cloud, archive) if combined else (FILE_COLLECTIONS.get(collection_type, primary),)
    actual = "All" if collection_type == "master" else collection_type.capitalize()
    options = dict(lang=lang, exclude_grouped=exclude_grouped, grouped_only=grouped_only)
    if bypass_count:
        rows, nxt = await ordered_search_page(sources, term, regex, offset, max_results, **options)
        total = offset + len(rows) + bool(nxt)
        if combined:
            found = {row["source_col"].capitalize() for row in rows}
            actual = "All" if len(found) > 1 else next(iter(found), "None")
        return rows, nxt, total, actual

    counts = dict(cached_counts or {})
    if not combined:
        rows, total = await _search(sources[0], term, regex, offset, max_results,
                                    cached_total=counts.get(collection_type), **options)
        counts = {collection_type: total}
    else:
        # Legacy databases with no Master still page across three collections.
        # Keep the initial reads for page one and reuse counts on subsequent pages.
        plans = {"_tags": await group_tag_gids(term, regex)}
        initial = {}
        if not all(col.name.lower() in counts for col in sources):
            pages = await asyncio.gather(*(
                _search(col, term, regex, 0, max_results, plans=plans, **options) for col in sources))
            counts = {}
            for col, (page, count) in zip(sources, pages):
                initial[col.name] = page
                counts[col.name.lower()] = count
        found = [c.name for c in sources if counts[c.name.lower()]]
        actual = "All" if len(found) > 1 else (found[0] if found else "None")
        total = sum(counts[c.name.lower()] for c in sources)
        rows, skip = [], offset
        for col in sources:
            count = counts[col.name.lower()]
            if skip >= count:
                skip -= count
                continue
            take = max_results - len(rows)
            if not skip and col.name in initial:
                docs = initial[col.name][:take]
            else:
                docs, _ = await _search(col, term, regex, skip, take, plans=plans,
                                        bypass_count=True, **options)
            rows.extend(docs)
            if len(rows) >= max_results:
                break
            skip = 0
    if counts_out is not None:
        counts_out.update(counts)
    nxt = offset + max_results
    return rows, (nxt if nxt < total else ""), total, actual


_SPELL_CANDIDATES_PER_COLLECTION = 50
_SPELL_MAX_VERIFICATIONS = 12
_SPELL_MAX_TIME_MS = 1200
_SPELL_LOOKUP_GATES = weakref.WeakKeyDictionary()


def _spell_words(text, max_words):
    text = unicodedata.normalize("NFKC", text[:512]).casefold()
    chars = (c if c.isalnum() or unicodedata.category(c).startswith("M") else " " for c in text)
    return [word[:40] for word in "".join(chars).split()[:max_words]]


def _spell_score(words, title):
    title_words = _spell_words(title, 32)
    if not title_words:
        return 0.0
    scores = []
    for word in words:
        best = max(SequenceMatcher(None, word, token, autojunk=False).ratio()
                   for token in title_words)
        if best < 0.65:
            return 0.0
        scores.append(best)
    score = sum(scores) / len(scores)
    return score if score >= 0.72 else 0.0


def _spell_fragments(words):
    fragments = []
    for word in sorted((w for w in words if len(w) >= 4), key=len, reverse=True)[:3]:
        for start in (0, (len(word) - 3) // 2, len(word) - 3):
            fragment = word[start:start + 3]
            if fragment not in fragments:
                fragments.append(fragment)
    return fragments


async def get_db_spell_suggestions(query, limit=5, collection_type="all"):
    if collection_type == "all" and _master_col() is not None:
        collection_type = "master"
    loop = asyncio.get_running_loop()
    gate = _SPELL_LOOKUP_GATES.get(loop)
    if gate is None:
        gate = _SPELL_LOOKUP_GATES[loop] = asyncio.Semaphore(2)
    if gate.locked():
        return []
    async with gate:
        try:
            return await asyncio.wait_for(_find_db_spell_suggestions(query, limit, collection_type), timeout=8)
        except asyncio.TimeoutError:
            logger.warning("Spell suggestion lookup timed out")
            return []


async def _find_db_spell_suggestions(query, limit, collection_type):
    q = str(query or "").strip()
    words = _spell_words(q, 8)
    if not words or len(q) > 120 or limit <= 0:
        return []
    limit = min(limit, 5)
    cols = [primary, cloud, archive] if collection_type == "all" else [COLLECTIONS.get(collection_type, primary)]
    text_query = " ".join(words)
    fragments = _spell_fragments(words)

    async def candidates_from(col, use_text):
        try:
            if use_text:
                cursor = col.find({"$text": {"$search": text_query}},
                                  {"file_name": 1, "score": {"$meta": "textScore"}})
                cursor = cursor.sort([("score", {"$meta": "textScore"})])
            else:
                cursor = col.find({"$or": [{"file_name": re.compile(re.escape(part), re.IGNORECASE)}
                                            for part in fragments]}, {"file_name": 1})
            return await cursor.limit(_SPELL_CANDIDATES_PER_COLLECTION).max_time_ms(_SPELL_MAX_TIME_MS).to_list(
                length=_SPELL_CANDIDATES_PER_COLLECTION)
        except Exception as exc:
            logger.warning("Spell candidate lookup failed in %s: %s", col.name, exc)
            return []

    tasks = [candidates_from(col, True) for col in cols]
    if fragments:
        tasks.extend(candidates_from(col, False) for col in cols)
    rows = await asyncio.gather(*tasks)
    ranked, seen = [], set()
    examined = 0
    for row in rows:
        for doc in row:
            examined += 1
            if examined % 5 == 0:
                await asyncio.sleep(0)
            name = doc.get("file_name")
            if not isinstance(name, str):
                continue
            title = re.sub(r'\s+', ' ', name).strip()
            key = title.casefold()
            if not title or key in seen or key == q.casefold():
                continue
            seen.add(key)
            score = _spell_score(words, title)
            if score:
                ranked.append((score, title))
    ranked.sort(key=lambda item: (-item[0], item[1].casefold()))

    async def searchable(title):
        try:
            files, _, _, _ = await get_search_results(title, 1, 0, collection_type=collection_type, bypass_count=True)
            return bool(files)
        except Exception as exc:
            logger.warning("Spell suggestion verification failed: %s", exc)
            return False

    verified = []
    candidates = [title for _, title in ranked[:_SPELL_MAX_VERIFICATIONS]]
    for offset in range(0, len(candidates), 3):
        batch = candidates[offset:offset + 3]
        checks = await asyncio.gather(*(searchable(title) for title in batch))
        verified.extend(title for title, ok in zip(batch, checks) if ok)
        if len(verified) >= limit:
            break
    return verified[:limit]


_MONGO_ENGLISH_STOP_WORDS = frozenset("""
a about above after again against all am an and any are as at be because been
before being below between both but by cannot could did do does doing down during
each few for from further had has have having he her here hers herself him
himself his how i if in into is it its itself me more most my myself no nor not
of off on once only or other ought our ours ourselves out over own same she
should so some such than that the their theirs them themselves then there these
they this those through to too under until up very was we were what when where
which while who whom why with would you your yours yourself yourselves
""".split())


async def find_phrase_files(phrase, limit=100):
    words = str(phrase or "").split()[:12]
    if not words:
        return []
    indexed = [word for word in words if word.casefold() not in _MONGO_ENGLISH_STOP_WORDS]
    pattern = "^" + "".join("(?=.*" + re.escape(word) + ")" for word in words)
    q = {"file_name": re.compile(pattern, re.I)}
    if indexed:
        longest = max(indexed, key=len).replace('"', " ")
        q["$text"] = {"$search": f'"{longest}"'}

    async def one(col):
        try:
            docs = await col.find(q, FILE_PROJECTION).limit(limit).to_list(length=limit)
            _tag_docs(docs, col.name.lower())
            return docs
        except Exception as exc:
            logger.warning(f"find_phrase_files error ({col.name}): {exc}")
            return None

    results = await asyncio.gather(*(
        one(col) for col in (_master_cols_for_groups())
    ))
    if any(part is None for part in results):
        raise RuntimeError("Could not search all file collections for group siblings")
    return [doc for part in results for doc in part]
