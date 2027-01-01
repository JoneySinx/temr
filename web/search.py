import asyncio
import logging
import time

from aiohttp import web
from pymongo.errors import OperationFailure

from database import group_search, queries, recent
from database.files import build_actor_search_filter
from database.group_search import (
    GROUP_PROJECTION,
    get_groups_by_ids,
    group_tag_gids,
    is_group_id_query,
)
from database.queries import _build_regex, _strict_text_query, build_query_filter
from database.recent import get_recent_files
from database.search import get_search_results, ordered_search_page
from database.store import FILE_COLLECTIONS, GROUP_LIBRARY_ORDER, groups
from info import MAX_WEB_RESULTS
from shared_work import shared_read
from web import search_cache
from web.cursor import (
    _GROUP_CURSOR_PREFIX,
    _GROUP_CURSOR_STORED_PREFIX,
    _card_cursor_token,
    _cursor_context,
    _decode_group_cursor,
    _encode_group_cursor,
    _GroupCursorLimitError,
    _GroupCursorStorageError,
)
from web.expansion import _finalize, _group_cards, _group_hits
from web.grouping import group_type
from web.http import api_error, fast_json_response
from web.identity import require_admin
from web.results import _build_results_list, _row_in_collection
from web.search_cache import (
    _MASTER_SEARCH_TTL,
    _PREFETCH_NEXT_PAGE,
    PREFETCH_CACHE,
    TRENDING_CACHE,
    TRENDING_CACHE_TTL,
    _invalidate_search_caches,
    _master_pages,
    _master_pending,
    _prefetch_pending,
)
from web.thumbnails import _warm_thumbnail
from web.ui import DEFAULT_MEDIA_MODE

logger = logging.getLogger(__name__)
routes = web.RouteTableDef()


async def bg_prefetch_worker(tg_id, q, col, mode, prefetch_offset, lim):
    cache_key = (recent._recent_generation, tg_id, q, col, mode, prefetch_offset, lim)
    epoch = search_cache.epoch
    pending = (epoch, cache_key)
    if cache_key in PREFETCH_CACHE or pending in _prefetch_pending or len(_prefetch_pending) >= 40:
        return
    _prefetch_pending.add(pending)
    try:
        docs, next_off = await _shared_file_page(q, col, prefetch_offset, lim)

        if docs and epoch == search_cache.epoch and cache_key[0] == recent._recent_generation:
            PREFETCH_CACHE[cache_key] = (docs, next_off)

            if mode != "none":
                for doc in docs:
                    if (doc.get("thumb_url") or "").startswith("TG_ID:"):
                        _warm_thumbnail(doc, epoch)

    except Exception as e:
        logger.error(f"❌ Prefetch worker execution failed: {e}")
    finally:
        _prefetch_pending.discard(pending)


async def _fetch_page(q, col, off, lim):
    if not q:
        return await get_recent_files(lim, offset=off, collection_type=col, cache_first=True)
    docs, nxt, _, _ = await get_search_results(q, lim, offset=off, collection_type=col, bypass_count=True)
    return docs, nxt


_file_reads = {}


async def _shared_file_page(q, col, off, lim):
    # Auth, presentation and user-specific prefetch state stay with the caller.
    key = (search_cache.epoch, recent._recent_generation, q.lower(), col, off, lim)
    return await shared_read(_file_reads, key, _fetch_page, q, col, off, lim)


async def _cursor_search_page(context, col, offset, lim, mode, gf, initial_groups, raw_fetch):
    value = str(offset or "0")
    if value.startswith((_GROUP_CURSOR_PREFIX, _GROUP_CURSOR_STORED_PREFIX)):
        state = await _decode_group_cursor(value, context)
    else:
        try:
            legacy_offset = max(0, int(value))
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid group pagination offset.") from exc
        found = await initial_groups()
        found = found or []
        if gf in ("quality", "series"):
            found = [group for group in found if group_type(group) == gf]
        group_ids = list(dict.fromkeys(str(group["_id"]) for group in found if group.get("_id")))
        gp = min(legacy_offset, len(group_ids))
        state = {"v": 1, "ctx": context, "groups": group_ids, "gp": gp,
                 "fp": max(0, legacy_offset - len(group_ids)),
                 "seen": ["g:" + gid for gid in group_ids[:gp]]}

    seen = set(state["seen"])
    cards = []
    positions = {}

    def save_seen():
        state["seen"] = sorted(seen)

    def eligible(card):
        if col != "all":
            if card.get("group"):
                if not any(_row_in_collection(v, col) for v in card.get("variants", [])):
                    return False
            elif not _row_in_collection(card, col):
                return False
        if gf == "group":
            return bool(card.get("group"))
        if gf in ("quality", "series"):
            return bool(card.get("group")) and card.get("group_type") == gf
        return True

    while state["gp"] < len(state["groups"]) and len(cards) < lim:
        wanted = state["groups"][state["gp"]:state["gp"] + max(1, lim - len(cards))]
        page_groups = await get_groups_by_ids(wanted)
        state["gp"] += len(wanted)
        for card in await _group_cards(page_groups, mode):
            token = _card_cursor_token(card)
            if token not in seen and eligible(card):
                positions[token] = len(cards)
                cards.append(card)
                seen.add(token)
    if state["gp"] < len(state["groups"]):
        save_seen()
        return cards, await _encode_group_cursor(state)

    more = False
    for _ in range(4 if gf == "all" else 12):
        pos = state["fp"]
        docs, nxt = await raw_fetch(pos, max(lim * 2, 16))
        if not docs:
            more = False
            break
        by_id = {}
        for index, doc in enumerate(docs):
            by_id.setdefault(doc.get("_id"), index)
        results = await _finalize(_build_results_list(docs, mode), True, mode)
        for card in results:
            ids = [variant.get("file_id") for variant in card.get("variants", [])] if card.get("group") else [card.get("file_id")]
            anchor = min((by_id[fid] for fid in ids if fid in by_id), default=None)
            if anchor is None or not eligible(card):
                continue
            token = _card_cursor_token(card)
            if token in seen:
                if card.get("group") and token in positions:
                    cards[positions[token]] = card
                continue
            if len(cards) >= lim:
                state["fp"] = pos + anchor
                save_seen()
                return cards, await _encode_group_cursor(state)
            positions[token] = len(cards)
            cards.append(card)
            seen.add(token)
        state["fp"] = pos + len(docs)
        more = bool(nxt)
        if not more:
            break
    if more:
        save_seen()
        return cards, await _encode_group_cursor(state)
    return cards, ""


async def _grouped_cursor_page(q, col, offset, lim, mode, gf):
    context = _cursor_context(q, col, gf)

    async def initial_groups():
        return await _group_hits(q) if q and col in ("all", "master") else []

    async def raw_fetch(pos, count):
        return await _shared_file_page(q, col, pos, count)

    return await _cursor_search_page(context, col, offset, lim, mode, gf, initial_groups, raw_fetch)


def _group_filter(value, enabled):
    if not enabled:
        return "all"
    if value == "ungroup":
        return "single"
    return value if value in ("single", "group", "quality", "series") else "all"


async def actor_search_page(actor_id, search_query, final_tags, col, offset, limit, mode, gf, want_group=True):
    col = col if col in ('all', 'primary', 'cloud', 'archive') else 'all'
    gf = _group_filter(gf, want_group)
    regex, reg_flt, all_terms = build_actor_search_filter(search_query, final_tags)
    if not reg_flt:
        return [], ''

    async def raw_fetch(pos, count):
        return await _ordered_file_page("", col, pos, count, actor_filter=reg_flt)

    if not want_group or gf == 'single':
        docs, nxt = await raw_fetch(max(0, int(offset)), limit)
        return await _finalize(_build_results_list(docs, mode), False), nxt

    context = _cursor_context(f"actor:{actor_id}:{'|'.join(t.lower() for t in all_terms)}", col, gf)

    async def initial_groups():
        return await groups.find(
            group_search.group_match_filter(regex), GROUP_PROJECTION,
        ).sort(GROUP_LIBRARY_ORDER).limit(600).to_list(length=600)

    return await _cursor_search_page(context, col, offset, limit, mode, gf, initial_groups, raw_fetch)


async def _ordered_file_page(q, col, offset, limit, plans=None, *, actor_filter=None):
    names = (col,)
    if col == 'all':
        names = ('master',) if FILE_COLLECTIONS.get('master') is not None else ('primary', 'cloud', 'archive')
    sources = {name: FILE_COLLECTIONS[name] for name in names if FILE_COLLECTIONS.get(name) is not None}
    if not q and actor_filter is None:
        return await get_recent_files(limit, offset, col, cache_first=True, ordered_sources=sources)
    regex = _build_regex(q) if q else None
    base = (actor_filter, False) if actor_filter is not None else build_query_filter(q, regex)
    return await ordered_search_page(tuple(sources.values()), q, regex, offset, limit, plans=plans, base=base)


async def _group_records_query(q, first=None, limit=0):
    async def matches(plan):
        if first is None:
            return await groups.find(plan[0], {"_id": 1}).limit(1).to_list(length=1)
        docs, more = await _group_records_page(q, 0, limit, plan)
        if docs:
            first.append((docs, more))
        return docs

    query, projection, sorting = {}, GROUP_PROJECTION, GROUP_LIBRARY_ORDER
    if q:
        if is_group_id_query(q):
            return {'_id': {'$in': await group_tag_gids(q)}}, projection, sorting
        regex = _build_regex(q)
        tag_ids = await group_tag_gids(q, regex)
        clauses = []
        if regex:
            clauses.append(group_search.group_match_filter(regex))
        if tag_ids:
            clauses.append({'_id': {'$in': tag_ids}})
        if clauses:
            union = clauses[0] if len(clauses) == 1 else {'$or': clauses}
            if await matches((union, projection, sorting)):
                return union, projection, sorting
        strict = _strict_text_query(q)
        text_query = {'$text': {'$search': strict}} if strict else None
        if text_query:
            try:
                plan = (text_query, {**GROUP_PROJECTION, 'score': {'$meta': 'textScore'}},
                        [('score', {'$meta': 'textScore'}), ('_id', -1)])
                if await matches(plan):
                    return plan
            except (OperationFailure, NotImplementedError) as exc:
                if not queries.text_index_unavailable(exc):
                    raise
        return None, projection, sorting
    return query, projection, sorting


async def _group_records_page(q, offset, limit, plan=None):
    query, projection, sorting = plan if plan is not None else await _group_records_query(q)
    if query is None:
        return [], False
    cursor = groups.find(query, projection).sort(sorting).skip(offset).limit(limit + 1)
    docs = await cursor.to_list(length=limit + 1)
    return docs[:limit], len(docs) > limit


async def _saved_member_ids(ids, q='', plan=None, master_only=False):
    if not ids:
        return set()
    query, _, _ = plan if plan is not None else await _group_records_query(q)
    if query is None:
        return set()
    membership = {'file_ids': {'$in': ids}}
    match = {'$and': [query, membership]} if query else membership
    candidates = [g async for g in groups.find(match, {'file_ids': 1})
                  if len(set(g.get('file_ids') or [])) >= 2]
    all_members = list(dict.fromkeys(m for g in candidates for m in (g.get('file_ids') or [])))
    # This pass only checks membership, so avoid fetching captions, thumbnails
    # and a second set of copy-presence queries for every member.
    live = set()
    collections = (FILE_COLLECTIONS["master"],) if master_only else FILE_COLLECTIONS.values()
    for start in range(0, len(all_members), 1000):
        missing = set(all_members[start:start + 1000])
        for collection in collections:
            if not missing:
                break
            found = {row['_id'] async for row in collection.find(
                {'_id': {'$in': list(missing)}}, {'_id': 1})}
            live.update(found)
            missing.difference_update(found)
    return {m for g in candidates if len(set(g.get('file_ids') or []) & live) >= 2
            for m in (g.get('file_ids') or [])}


async def _collection_results_page(q, col, offset, limit, mode, groups_only):
    context = _cursor_context(q, col, 'records_group' if groups_only else 'records_all')
    value = str(offset or '0')
    if value.startswith((_GROUP_CURSOR_PREFIX, _GROUP_CURSOR_STORED_PREFIX)):
        state = await _decode_group_cursor(value, context)
        if state.get('phase') not in ('groups', 'files') or not isinstance(state.get('gg'), int) or not 0 <= state['gg'] <= 100000000:
            raise ValueError('Invalid collection cursor')
    else:
        try:
            legacy_offset = max(0, int(value))
        except (ValueError, TypeError) as exc:
            raise ValueError('Invalid collection offset') from exc
        state = {'v': 1, 'ctx': context, 'groups': [], 'gp': 0, 'fp': 0,
                 'seen': [], 'gg': legacy_offset, 'phase': 'groups'}
    cards = []
    group_plan = None
    master_only = col in ("all", "master") and FILE_COLLECTIONS.get("master") is not None
    complete_groups = master_only and state["phase"] == "groups" and not state["gg"]
    file_plans = {}
    initial_files = None
    first = []

    async def get_group_plan():
        nonlocal group_plan
        if group_plan is None:
            capture_first = state["phase"] == "groups" and not state["gg"]
            group_plan = await _group_records_query(q, first if capture_first else None, limit)
        return group_plan

    if state['phase'] == 'groups':
        for _ in range(12):
            wanted = max(limit - len(cards), 1)
            plan = await get_group_plan()
            records, more = first.pop() if first else await _group_records_page(q, state['gg'], wanted, plan)
            if records:
                # Only overlap reads when even one card per group cannot fill the page.
                render = _group_cards(records, mode, master_only=master_only)
                if master_only and q and not groups_only and not more and len(records) < wanted:
                    rendered, initial_files = await asyncio.gather(
                        render, _ordered_file_page(q, col, state['fp'], limit, file_plans))
                else:
                    rendered = await render
                cards.extend(card for card in rendered if card.get('group') and
                             (col == 'all' or any(_row_in_collection(v, col) for v in card.get('variants', []))))
                state['gg'] += len(records)
            if not more:
                state['phase'] = 'files'
                break
            if len(cards) >= limit:
                break
        if state['phase'] == 'groups':
            return cards, await _encode_group_cursor(state)
        if groups_only:
            return cards, ''
    # Even if the last group filled the page, only offer Next if there is
    # a standalone result. Grow batches when many files are already grouped.
    members = {v["file_id"] for card in cards for v in card["variants"]} if complete_groups else None
    take = max(1, limit)
    for _ in range(12):
        if initial_files is not None:
            docs, nxt = initial_files
            initial_files = None
        else:
            docs, nxt = await _ordered_file_page(q, col, state['fp'], take, file_plans)
        if not docs:
            return cards, ''
        grouped_ids = members if members is not None else await _saved_member_ids(
            [doc['_id'] for doc in docs], q, await get_group_plan(), master_only)
        for index, doc in enumerate(docs):
            if doc['_id'] in grouped_ids:
                continue
            if len(cards) >= limit:
                state['fp'] += index
                return cards, await _encode_group_cursor(state)
            row = _build_results_list([doc], mode)[0]
            row.update(gid='', group_num='')
            cards.append(row)
        state['fp'] += len(docs)
        if not nxt:
            return cards, ''
        take = min(take * 2, max(limit, 96))
    return cards, await _encode_group_cursor(state)


async def _catalog_page(q, col, off, limit, mode, groups_only):
    args = (q, col, off, limit, mode, groups_only)
    cacheable = bool(q) and off == "0" and FILE_COLLECTIONS.get("master") is not None
    # Cache only shared catalog data, never the user's role or the HTTP response.
    key = (search_cache.epoch, recent._recent_generation, id(groups), q.lower(), *args[1:])
    cached = _master_pages.get(key) if cacheable else None
    if cached and cached[0] > time.monotonic():
        return cached[1]

    async def build():
        page = await _collection_results_page(*args)
        # The home feed only shares in-flight work. Recent data has its own cache.
        if (cacheable and key[:2] == (search_cache.epoch, recent._recent_generation)
                and sum(len(c.get("variants", ())) for c in page[0]) <= 300):
            _master_pages[key] = (time.monotonic() + _MASTER_SEARCH_TTL, page)
        return page

    return await shared_read(_master_pending, key, build)


def _card_fields(row):
    # Do not mutate cards shared by concurrent searches or cached for legacy clients.
    if row.get("group"):
        return dict(row, variants=[_card_fields(item) for item in row["variants"]])
    card = row.copy()
    for field in ("stream_id", "watch", "download", "poster"):
        card.pop(field, None)
    return card


def search_response(req, rows, nxt, role, **metadata):
    """All built-in clients request only the fields they display."""
    fields = req.query.get("fields")
    if fields == "cards":
        rows = [_card_fields(row) for row in rows]
    elif fields == "picker" and not any(row.get("group") for row in rows):
        keys = ("file_id", "name", "size", "source", "res", "duration", "tg_thumb")
        rows = [{key: row[key] for key in keys} for row in rows]
    return fast_json_response({"results": rows, "next_offset": nxt,
                               "is_admin": role == "admin", **metadata})


async def grouped_response(req, page, role, *, query=None):
    """Actor and library searches share cursor errors and card projections."""
    try:
        cards, nxt = await page
    except ValueError:
        return api_error("Invalid or expired pagination cursor. Start the search again.")
    except _GroupCursorLimitError:
        return api_error("Too many results to continue. Please narrow your search.")
    except _GroupCursorStorageError:
        return api_error("Pagination is temporarily unavailable. Please try again.", 503)
    except Exception:
        logger.warning("Group search failed", exc_info=True)
        return api_error("Search is temporarily unavailable.", 503)
    metadata = {} if query is None else {"total": len(cards) + bool(nxt), "is_recent": not query}
    return search_response(req, cards, nxt, role, **metadata)


@routes.get("/api/search")
async def api_search(req):
    role, tg_id = await require_admin(req)
    if role == "admin" and req.query.get("fresh") == "1":
        _invalidate_search_caches()

    q = req.query.get("q", "").strip()
    off = req.query.get("offset", "0")
    col = req.query.get("col", "all").lower()
    if col not in ("all", "master", "primary", "cloud", "archive"):
        return api_error("Invalid collection.")
    mode = "none" if req.query.get("mode", DEFAULT_MEDIA_MODE).lower() == "none" else "tg"
    want_group = req.query.get("group", "") == "1" and col in ("all", "master")
    gf = _group_filter(req.query.get("gf", "all").lower(), want_group)

    if want_group and gf == 'single':
        try:
            file_offset = max(0, int(off))
            key = ("files", search_cache.epoch, recent._recent_generation,
                   q.lower(), col, file_offset, MAX_WEB_RESULTS)
            # UnGroup matches files directly, except explicit group numbers.
            plans = {} if is_group_id_query(q) else {"_tags": []}
            docs, nxt = await shared_read(_file_reads, key, _ordered_file_page,
                                          q, col, file_offset, MAX_WEB_RESULTS, plans)
            return search_response(req, _build_results_list(docs, mode), nxt, role,
                                   total=file_offset + len(docs) + bool(nxt), is_recent=not q)
        except ValueError:
            return api_error('Invalid file offset. Start the search again.')
        except Exception as exc:
            logger.warning(f'ungrouped file search failed: {exc}')
            return api_error('File search is temporarily unavailable.', 503)

    if want_group:
        page = (_catalog_page(q, col, off, MAX_WEB_RESULTS, mode, gf == 'group')
                if gf in ('all', 'group') else _grouped_cursor_page(q, col, off, MAX_WEB_RESULTS, mode, gf))
        return await grouped_response(req, page, role, query=q)

    try:
        off = max(0, int(off))
    except Exception:
        off = 0

    try:
        rows, nxt = await _raw_results(tg_id, q, col, mode, off, MAX_WEB_RESULTS,
                                       annotate=req.query.get("fields") != "picker")
    except Exception:
        logger.warning("File search failed", exc_info=True)
        return api_error("File search is temporarily unavailable.", 503)
    return search_response(req, rows, nxt, role, total=off + len(rows) + bool(nxt), is_recent=not q)


async def _raw_results(tg_id, q, col, mode, off, lim, *, annotate=True):
    """Keep prefetches per user and share only role-independent card data."""
    epoch, generation = search_cache.epoch, recent._recent_generation
    trend_key = (generation, col, mode, q.lower(), lim)
    cached = TRENDING_CACHE.get(trend_key) if q and not off else None
    if not q:
        docs, nxt = await _shared_file_page(q, col, off, lim)
        rows = _build_results_list(docs, mode)
    elif cached and cached["expiry"] > time.monotonic():
        rows, nxt = cached["results"], cached["next_offset"]
    else:
        key = (generation, tg_id, q, col, mode, off, lim)
        page = PREFETCH_CACHE.pop(key, None)
        docs, nxt = page if page is not None else await _shared_file_page(q, col, off, lim)
        rows = _build_results_list(docs, mode)
        if (not off and rows and epoch == search_cache.epoch
                and generation == recent._recent_generation):
            TRENDING_CACHE[trend_key] = {
                "results": rows, "next_offset": nxt, "expiry": time.monotonic() + TRENDING_CACHE_TTL,
            }
    if q and _PREFETCH_NEXT_PAGE and nxt:
        asyncio.create_task(bg_prefetch_worker(tg_id, q, col, mode, nxt, lim))
    if not annotate:
        return rows, nxt
    annotation_key = (epoch, generation, "groups", q.lower(), col, mode, off, lim)
    return await shared_read(_file_reads, annotation_key, _finalize, rows, False), nxt
