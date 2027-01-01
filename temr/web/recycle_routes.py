from temr.web.resources import read_template
import hashlib
import asyncio
import re
import time
import uuid
from temr.web.media_urls import file_thumbnail
from temr.media import maintenance as repair

from bson import BSON
from aiohttp import web

from temr.database import ia_filterdb as recycle_db

from temr.database.ia_filterdb import (
    get_recycle_original,
    list_recycle_files,
    purge_recycle_file,
    recycle_file_count,
    restore_recycle_file,
)
from temr.common import get_size, get_duration_str
from temr.web.grouping import duration_seconds
from temr.web.web_assets import (
    DIRECTORY_FILTER_CSS,
    DEFAULT_CATALOG_MODE,
    build_page,
    fast_json,
    get_auth,
)

recycle_routes = web.RouteTableDef()

_CSS = read_template("recycle.html")

_JS = read_template("recycle_routes-js.js")

_BIN_TOOLS = (
    '<div class="rb-toolbar"><input class="rb-search" id="rbSearch" type="search" '
    'placeholder="Search deleted file names…" autocomplete="off" aria-label="Search deleted files">'
    '<select class="rb-scope" id="rbViewFilter" aria-label="File filter"><option value="delete">Delete</option><option value="bin" selected>Recycle Bin</option><option value="short">Under 2 minutes</option></select></div>'
    '<p class="rb-sub" id="rbShortHelp" hidden>Active files with a stored duration below 2 minutes, including zero, are shown. Zero may mean the duration is unknown. Missing or invalid durations and exactly 2 minutes are excluded.</p>'
)

_BIN_ACTIONS = (
    '<div class="rb-bulk" id="rbBulk"><button class="rb-btn" type="button" id="rbSelectAll">Select all matching pages</button><span id="rbSelected">0 selected</span><button class="rb-btn" type="button" id="rbClearSelection" disabled>Clear</button><select class="rb-scope" id="rbCopyScope" aria-label="Choose deletion scope" hidden><option value="">Choose scope</option><option value="master">Hide from All only</option><option value="all">Move all source copies</option></select><button class="rb-btn primary" type="button" id="rbBulkMove" disabled hidden>Move selected to Recycle Bin</button><button class="rb-btn restore" type="button" id="rbBulkRestore" disabled>Restore selected</button><button class="rb-btn purge" type="button" id="rbBulkPurge" disabled>Delete selected forever</button></div>'
    '<div class="rb-conflict" id="rbConflict" role="dialog" aria-modal="true" aria-labelledby="rbConflictTitle" aria-describedby="rbConflictInfo" hidden>'
    '<div class="rb-conflict-card"><h2 id="rbConflictTitle">File already exists</h2>'
    '<p id="rbConflictInfo">A file with this ID already exists in <strong id="rbConflictCollection"></strong>: <strong id="rbConflictName"></strong>.</p>'
    "<p>Replace the existing record with the Recycle Bin version, or permanently delete only the Recycle Bin entry. Other collections are not deleted.</p>"
    '<p id="rbConflictError" class="rb-conflict-error" role="alert"></p><div class="rb-conflict-actions">'
    '<button type="button" class="rb-btn primary" id="rbConflictReplace">Replace existing file</button>'
    '<button type="button" class="rb-btn purge" id="rbConflictPurge">Permanently delete from Recycle Bin</button>'
    '<button type="button" class="rb-btn" id="rbConflictCancel">Cancel</button></div></div></div>'
)

_FAILED_TOOLS = (
    '<div class="rb-toolbar"><input class="rb-search" id="rbSearch" type="search" '
    'placeholder="Search failed files or captions…" autocomplete="off" aria-label="Search failed files"></div>'
)


def _page_body(*, failed=False):
    default_mode = DEFAULT_CATALOG_MODE
    mode_selected = " selected"
    title = "Failed Files" if failed else "Recycle Bin"
    intro = (
        "Check the error, edit the file or retry its repair. Deleted copies can be restored from the Recycle Bin."
        if failed
        else "Choose Delete to move active files here. Choose Recycle Bin to restore entries or delete them permanently."
    )
    page_class = "rb-page rb-failed" if failed else "rb-page"
    return (
        DIRECTORY_FILTER_CSS + _CSS + f'<main class="{page_class}">'
        '<header class="rb-head"><div><div class="rb-eyebrow">Admin workspace</div>'
        f'<h1 class="rb-title">{title}</h1><p class="rb-sub">{intro}</p></div>'
        '<div class="rb-headside"><span class="rb-count" id="rbCount">Loading…</span>'
        '<a class="rb-back back-pill-btn" href="/dashboard" onclick="return openBackNav(this,event)">← Back</a></div></header>'
        + (_FAILED_TOOLS if failed else _BIN_TOOLS)
        + '<div class="rb-filters">'
        '<div class="cdd-wrap" data-filter="col" id="rbColWrap">'
        '<button type="button" class="cdd-btn" id="rbColBtn" aria-label="Collection filter: All" aria-expanded="false" aria-controls="rbColMenu">'
        '<span id="rbColLabel">All</span></button><span class="cdd-arrow" aria-hidden="true">▼</span>'
        '<div class="cdd-menu" id="rbColMenu">'
        '<button type="button" class="cdd-item selected" data-val="all" data-label="All">All</button>'
        '<button type="button" class="cdd-item" data-val="primary" data-label="🟢 Primary">🟢 Primary</button>'
        '<button type="button" class="cdd-item" data-val="cloud" data-label="🔵 Cloud">🔵 Cloud</button>'
        '<button type="button" class="cdd-item" data-val="archive" data-label="🟠 Archive">🟠 Archive</button>'
        "</div></div>"
        '<div class="cdd-wrap" data-filter="mode" id="rbModeWrap">'
        '<button type="button" class="cdd-btn" id="rbModeBtn" aria-label="View mode filter: '
        + ("Text" if default_mode == "text" else "Poster")
        + '" aria-expanded="false" aria-controls="rbModeMenu">'
        '<span id="rbModeLabel"></span></button><span class="cdd-arrow" aria-hidden="true">▼</span>'
        '<div class="cdd-menu" id="rbModeMenu">'
        '<button type="button" class="cdd-item'
        + (mode_selected if default_mode == "poster" else "")
        + '" data-val="poster" data-label="🖼️ Poster">🖼️ Poster</button>'
        '<button type="button" class="cdd-item'
        + (mode_selected if default_mode == "text" else "")
        + '" data-val="text" data-label="📄 Text">📄 Text</button>'
        "</div></div></div>"
        + ("" if failed else _BIN_ACTIONS)
        + '<div class="rb-status" id="rbStatus" role="status" aria-live="polite"></div>'
        '<div class="delete-dialog" id="rbConfirm" role="dialog" aria-modal="true" aria-labelledby="rbConfirmTitle" aria-describedby="rbConfirmMessage" hidden>'
        '<div class="delete-dialog-card"><h2 id="rbConfirmTitle"></h2><p id="rbConfirmMessage"></p>'
        '<div class="delete-dialog-actions"><button type="button" id="rbConfirmCancel">Cancel</button>'
        '<button type="button" class="danger" id="rbConfirmGo">Delete forever</button></div></div></div>'
        '<button type="button" id="rbRetry" class="rb-btn" hidden>Retry loading files</button>'
        '<div class="rb-grid mode-' + default_mode + '" id="rbGrid"></div>'
        '<div class="rb-pager"><button type="button" class="rb-btn" id="rbPrev" disabled>Previous</button>'
        '<span class="rb-pageinfo" id="rbPage">Page 1</span>'
        '<button type="button" class="rb-btn" id="rbNext" disabled>Next</button></div>'
        "</main>" + _JS.replace("__DEFAULT_VIEW_MODE__", default_mode)
    )


@recycle_routes.get("/admin/failed-files")
async def failed_files_page(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.HTTPFound("/dashboard")
    return build_page(
        "Failed Files - YourX", _page_body(failed=True), "", "failed", role
    )


@recycle_routes.get("/admin/recycle")
async def recycle_page(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.HTTPFound("/dashboard")
    return build_page("Recycle Bin - YourX", _page_body(), "", "recycle", role)


# The preview captures the exact copies an admin confirmed. Tokens are short
# lived, process-local and consumed per file so a restart or replay fails closed.
_ACTIVE_PREVIEWS = {}
_ACTIVE_PREVIEW_TTL = 30 * 60
_ACTIVE_SELECTION_LIMIT = 5000
_ACTIVE_PREVIEW_BYTES = 8 * 1024 * 1024


def _active_query(req):
    collection = str(req.query.get("col", "all") or "all").lower()
    if collection not in ("all", "primary", "cloud", "archive"):
        raise ValueError("Invalid collection.")
    source = "master" if collection == "all" else collection
    col = recycle_db.FILE_COLLECTIONS.get(source)
    if col is None:
        raise ValueError("This collection is unavailable.")
    query = str(req.query.get("q", "") or "").strip()[:120]
    regex = re.compile(re.escape(query), re.IGNORECASE) if query else None
    flt = {"$or": [{"file_name": regex}, {"caption": regex}]} if regex else {}
    return source, col, flt


def _active_revision(doc):
    return hashlib.sha256(BSON.encode(doc)).hexdigest()


# Numeric seconds are the normal representation; accept common older string
# forms too. Explicit zero is included, but can mean the duration is unknown.
_SHORT_SECONDS = re.compile(r"^\s*\+?0*(?:[1-9]|[1-9][0-9]|1[01][0-9])\s*$")
_SHORT_CLOCK = re.compile(
    r"^(?!\s*0+\s*[:：]\s*0+\s*(?:[:：]\s*0+\s*)?$)\s*(?:0+\s*[:：]\s*)?0*[01]\s*[:：]\s*0*(?:[0-9]|[1-5][0-9])\s*$"
)
_ZERO_SECONDS = re.compile(r"^\s*\+?0+\s*$")
_ZERO_CLOCK = re.compile(r"^\s*0+\s*[:：]\s*0+\s*(?:[:：]\s*0+\s*)?$")


def _zero_duration_field(field):
    return {
        "$and": [
            {field: {"$not": {"$type": "array"}}},
            {
                "$or": [
                    {field: {"$type": "number", "$eq": 0}},
                    {field: _ZERO_SECONDS},
                    {field: _ZERO_CLOCK},
                ]
            },
        ]
    }


def _short_duration_field(field):
    return {
        "$or": [
            _zero_duration_field(field),
            {
                "$and": [
                    {field: {"$not": {"$type": "array"}}},
                    {
                        "$or": [
                            {field: {"$type": "number", "$gte": 1, "$lt": 120}},
                            {field: _SHORT_SECONDS},
                            {field: _SHORT_CLOCK},
                        ]
                    },
                ]
            },
        ]
    }


def _short_duration_query():
    # Match the catalogue's duration_seconds preference: only fall back to
    # duration when duration_seconds is missing, empty or zero.
    fallback = {
        "$and": [
            {"duration_seconds": {"$not": {"$type": "array"}}},
            {
                "$or": [
                    {"duration_seconds": {"$exists": False}},
                    {"duration_seconds": {"$in": [None, "", 0, "0"]}},
                ]
            },
        ]
    }
    preferred = {
        "$and": [
            {"duration_seconds": {"$nin": [None, "", 0, "0"]}},
            _short_duration_field("duration_seconds"),
        ]
    }
    # A stored zero in duration_seconds still counts when there is no fallback
    # duration. If a nonzero fallback is present it takes precedence instead.
    no_fallback_value = {
        "$and": [
            {"duration": {"$not": {"$type": "array"}}},
            {"duration": {"$in": [None, ""]}},
        ]
    }
    explicit_zero = {
        "$and": [fallback, _zero_duration_field("duration_seconds"), no_fallback_value]
    }
    return {
        "$or": [
            preferred,
            {"$and": [fallback, _short_duration_field("duration")]},
            explicit_zero,
        ]
    }


@recycle_routes.get("/api/recycle/active-list")
async def api_recycle_active_list(req):
    return await _active_list(req, view="active")


def _failure_sources(scope):
    if scope == "all":
        return list(recycle_db.FILE_COLLECTIONS)
    if (
        scope not in ("primary", "cloud", "archive")
        or scope not in recycle_db.FILE_COLLECTIONS
    ):
        raise ValueError("Invalid collection.")
    return [scope]


async def _failed_copies(sources, ids):
    async def read(source):
        query = {"_id": {"$in": ids}, **repair.visible_failures()}
        return (
            await recycle_db.FILE_COLLECTIONS[source]
            .find(query)
            .to_list(length=len(ids))
        )

    copies = {}
    for name, docs in zip(sources, await asyncio.gather(*(read(s) for s in sources))):
        for doc in docs:
            copies.setdefault(doc["_id"], {})[name] = doc
    return copies


def _failure_revision(copies):
    return _active_revision(
        {name: _active_revision(copies[name]) for name in sorted(copies)}
    )


async def _failure_page(scope, flt, offset, limit):
    # The same file can fail in several collections, or only in a source that
    # has no Master copy. Fetch full records only for this page of distinct IDs.
    sources = _failure_sources(scope)
    query = (
        {"$and": [repair.visible_failures(), flt]} if flt else repair.visible_failures()
    )
    ids = set()

    async def collect(source):
        async for row in recycle_db.FILE_COLLECTIONS[source].find(query, {"_id": 1}):
            if isinstance(row["_id"], str):
                ids.add(row["_id"])

    await asyncio.gather(*(collect(s) for s in sources))
    page = sorted(ids, reverse=True)[offset : offset + limit]
    if not page:
        return len(ids), []
    copies = await _failed_copies(sources, page)
    return len(ids), [copies[fid] for fid in page if fid in copies]


def _failure_details(copies):
    issues = {}
    for name, doc in copies.items():
        for detail in repair.failure_details(doc):
            key = (detail["stage"], detail["reason"], detail["at"])
            issues.setdefault(key, {**detail, "copies": []})["copies"].append(name)
    return list(issues.values())


@recycle_routes.get("/api/failed-files")
@recycle_routes.get("/api/recycle/failed")
@recycle_routes.get("/api/recycle/resolution-failed")
async def api_recycle_resolution_failed(req):
    return await _active_list(req, view="failed")


def _failed_delete_targets(copies):
    # Deleting a source updates the derived Master record. Only move Master
    # directly when it is the sole failed copy under review.
    return {name: doc for name, doc in copies.items() if name != "master"} or copies


async def _retry_failure(fid, sources, copies):
    from temr.common import temp

    try:
        from temr.telegram.plugins.temp.repair_library_TEMP import retry_file
    except ImportError:
        return web.json_response(
            {"error": "The repair worker is unavailable."}, status=503
        )
    if not getattr(temp, "BOT", None) or not getattr(temp, "BOT_READY", False):
        return web.json_response(
            {"error": "Telegram is offline. Retry when the bot is connected."},
            status=503,
        )
    if not await retry_file(temp.BOT, fid, copies):
        return web.json_response(
            {"error": "A repair is already running. Try again when it finishes."},
            status=409,
        )
    remaining = await _failed_copies(sources, [fid])
    return web.json_response({"success": True, "resolved": fid not in remaining})


@recycle_routes.post("/api/failed-files/{action:resolve|retry|delete}")
@recycle_routes.post("/api/recycle/resolve-failure")
async def api_failure_action(req):
    role, owner = await get_auth(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403
        )
    action = req.match_info.get("action", "resolve")
    try:
        data = await req.json()
        if not isinstance(data, dict):
            raise ValueError()
    except (TypeError, ValueError):
        return web.json_response({"error": "Invalid request."}, status=400)
    fid, revision = data.get("id"), data.get("revision")
    stale = {
        "error": "The failure changed. Review the refreshed file before trying again."
    }
    try:
        sources = _failure_sources(data.get("col"))
        if (
            not isinstance(fid, str)
            or not fid
            or len(fid) > 512
            or not isinstance(revision, str)
        ):
            raise ValueError("Invalid file or revision.")
        copies = (await _failed_copies(sources, [fid])).get(fid)
        if not copies or _failure_revision(copies) != revision:
            return web.json_response(stale, status=409)
        if action == "retry":
            return await _retry_failure(fid, sources, copies)
        if action == "delete":
            return await _move_active_copies(fid, owner, _failed_delete_targets(copies))
        if any(doc.get(repair.RESOLUTION_FAILURE_FIELD) for doc in copies.values()):
            return web.json_response(
                {"error": "Set Quality in Edit file or retry the resolution check."},
                status=409,
            )
        fields = (
            repair.RETRY_FIELD,
            repair.ERROR_FIELD,
            repair.RESOLUTION_FAILURE_FIELD,
            repair.PROBE_ERROR_FIELD,
        )
        for source, doc in copies.items():
            # Match the failure that was reviewed. A concurrent claim or a new
            # diagnosis must survive even if the file ID is unchanged.
            guard = {
                k: {"$eq": doc[k]} if k in doc else {"$exists": False} for k in fields
            }
            result = await recycle_db.FILE_COLLECTIONS[source].update_one(
                {"_id": fid, **guard},
                {
                    "$unset": dict.fromkeys(fields, ""),
                    "$set": {repair.REVIEWED_FIELD: True},
                },
            )
            if not result.matched_count:
                return web.json_response(stale, status=409)
        return web.json_response({"success": True})
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception:
        return web.json_response(
            {
                "error": "Operation interrupted. Review the refreshed list and Recycle Bin."
            },
            status=503,
        )


@recycle_routes.get("/api/recycle/short-duration")
async def api_recycle_short_duration(req):
    return await _active_list(req, view="short")


async def _active_list(req, *, view):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    try:
        source, col, flt = _active_query(req)
        offset = max(0, int(req.query.get("offset", 0)))
        limit = max(1, min(int(req.query.get("limit", 24)), 100))
        if view == "failed":
            total, rows = await _failure_page(
                req.query.get("col", "all").lower(), flt, offset, limit
            )
        else:
            if view == "short":
                flt = (
                    {"$and": [flt, _short_duration_query()]}
                    if flt
                    else _short_duration_query()
                )
            cursor = col.find(flt).sort("_id", -1).skip(offset).limit(limit)
            total, docs = await asyncio.gather(
                col.count_documents(flt), cursor.to_list(length=limit)
            )
            rows = [{source: doc} for doc in docs]
        items = []
        for copies in rows:
            source = "master" if "master" in copies else next(iter(copies))
            doc = copies[source]
            fid = doc.get("_id")
            if not isinstance(fid, str):
                continue  # Only string media IDs are supported by the delete API.
            try:
                size = get_size(doc.get("file_size") or 0)
            except (TypeError, ValueError):
                size = ""
            item = {
                "id": fid,
                "file_name": str(doc.get("file_name") or "Untitled file"),
                "collection": source,
                "file_size": size,
                "revision": _failure_revision(copies)
                if view == "failed"
                else _active_revision(doc),
                "group_id": str(doc.get("group_id") or ""),
                "thumb": file_thumbnail(doc, source),
            }
            if view == "failed":
                item["failures"] = _failure_details(copies)
                item["delete_sources"] = list(_failed_delete_targets(copies))
            if view in ("failed", "short"):
                item["caption"] = str(doc.get("caption") or "")
            if view == "short":
                seconds = duration_seconds(doc)
                item["duration_seconds"] = seconds
                item["duration"] = (
                    get_duration_str(seconds) if seconds else "0:00 (unknown)"
                )
            items.append(item)
        return web.json_response(
            {"total": total, "items": items},
            dumps=fast_json,
            headers={"Cache-Control": "no-store"},
        )
    except (TypeError, ValueError) as exc:
        return web.json_response(
            {"error": str(exc) or "Invalid page."}, status=400, dumps=fast_json
        )
    except Exception:
        return web.json_response(
            {"error": "Could not load active files."}, status=503, dumps=fast_json
        )


@recycle_routes.get("/api/recycle/active-select-all")
async def api_recycle_active_select_all(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    try:
        _, col, flt = _active_query(req)
        items, size = [], 0
        async for doc in col.find(flt).limit(_ACTIVE_SELECTION_LIMIT + 1):
            if len(items) >= _ACTIVE_SELECTION_LIMIT:
                return web.json_response(
                    {
                        "error": "More than 5,000 files match. Narrow the search before selecting all."
                    },
                    status=400,
                    dumps=fast_json,
                )
            if not isinstance(doc.get("_id"), str):
                return web.json_response(
                    {"error": "Some records have unsupported IDs; narrow the search."},
                    status=400,
                    dumps=fast_json,
                )
            raw = BSON.encode(doc)
            size += len(raw)
            if size > _ACTIVE_PREVIEW_BYTES:
                return web.json_response(
                    {"error": "Selection is too large. Narrow the search."},
                    status=400,
                    dumps=fast_json,
                )
            items.append(
                {"id": doc["_id"], "revision": hashlib.sha256(raw).hexdigest()}
            )
        return web.json_response(
            {"items": items}, dumps=fast_json, headers={"Cache-Control": "no-store"}
        )
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400, dumps=fast_json)
    except Exception:
        return web.json_response(
            {"error": "Could not select active files. Nothing was changed."},
            status=503,
            dumps=fast_json,
        )


@recycle_routes.post("/api/recycle/active-preview")
async def api_recycle_active_preview(req):
    role, owner = await get_auth(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    try:
        data = await req.json()
        items, view, scope = data.get("items"), data.get("view"), data.get("scope")
        if (
            not isinstance(items, list)
            or not 0 < len(items) <= _ACTIVE_SELECTION_LIMIT
            or view not in ("all", "primary", "cloud", "archive")
            or scope not in (("all", "master") if view == "all" else (view,))
        ):
            raise ValueError("Invalid selection or scope.")
        versions = {}
        for item in items:
            fid, rev = item.get("id"), item.get("revision")
            if (
                not isinstance(fid, str)
                or not fid
                or len(fid) > 512
                or fid in versions
                or not isinstance(rev, str)
                or not re.fullmatch(r"[0-9a-f]{64}", rev)
            ):
                raise ValueError("Invalid selected file.")
            versions[fid] = rev
        view_col = recycle_db.FILE_COLLECTIONS.get("master" if view == "all" else view)
        if view_col is None:
            raise ValueError("Collection is unavailable.")
        current, snapshot_bytes = {}, 0
        async for doc in view_col.find({"_id": {"$in": list(versions)}}):
            snapshot_bytes += len(BSON.encode(doc))
            if snapshot_bytes > _ACTIVE_PREVIEW_BYTES:
                raise ValueError("Selection is too large.")
            current[doc["_id"]] = doc
        if len(current) != len(versions) or any(
            _active_revision(current[fid]) != rev for fid, rev in versions.items()
        ):
            return web.json_response(
                {
                    "error": "Some selected files changed. Refresh and select them again; nothing was deleted."
                },
                status=409,
                dumps=fast_json,
            )
        targets = {fid: {} for fid in versions}
        if scope == "master" or view != "all":
            for fid, doc in current.items():
                targets[fid][scope] = doc
        else:
            for name in ("primary", "cloud", "archive"):
                col = recycle_db.FILE_COLLECTIONS.get(name)
                if col is None:
                    raise ValueError("A source collection is unavailable.")
                async for doc in col.find({"_id": {"$in": list(versions)}}):
                    snapshot_bytes += len(BSON.encode(doc))
                    if snapshot_bytes > _ACTIVE_PREVIEW_BYTES:
                        raise ValueError("Selection is too large.")
                    targets[doc["_id"]][name] = doc
            if scope == "all":
                for fid, copies in targets.items():
                    if not copies:
                        copies["master"] = current[
                            fid
                        ]  # orphan: preserve it in the bin
        if any(not copies for copies in targets.values()):
            return web.json_response(
                {
                    "error": "Some selected files are no longer available. Refresh and select again."
                },
                status=409,
                dumps=fast_json,
            )
        now = time.monotonic()
        for token, preview in list(_ACTIVE_PREVIEWS.items()):
            if preview["expires"] <= now or preview["owner"] == owner:
                _ACTIVE_PREVIEWS.pop(token, None)
        if len(_ACTIVE_PREVIEWS) >= 20:
            return web.json_response(
                {"error": "Too many active previews. Try again later."},
                status=503,
                dumps=fast_json,
            )
        token = uuid.uuid4().hex
        _ACTIVE_PREVIEWS[token] = {
            "owner": owner,
            "expires": now + _ACTIVE_PREVIEW_TTL,
            "targets": targets,
            "scope": scope,
        }
        return web.json_response(
            {
                "success": True,
                "token": token,
                "files": len(targets),
                "copies": sum(map(len, targets.values())),
            },
            dumps=fast_json,
        )
    except (ValueError, TypeError, AttributeError):
        return web.json_response(
            {
                "error": "Invalid or oversized selection. Select fewer files and try again."
            },
            status=400,
            dumps=fast_json,
        )
    except Exception:
        return web.json_response(
            {"error": "Could not prepare preview. Nothing was deleted."},
            status=503,
            dumps=fast_json,
        )


async def _move_active_copies(fid, owner, copies, *, require_all=False):
    """Recycle only reviewed records and reconcile groups and caches for both pages."""
    from temr.web import search_api

    failed, moved = 0, 0
    for name, snapshot in copies.items():
        if name == "master":
            ok = await recycle_db.hide_from_master(
                fid, deleted_by=owner, expected_doc=snapshot
            )
        else:
            ok = await recycle_db.delete_single_file(
                fid, name, deleted_by=owner, expected_doc=snapshot
            )
        if ok:
            moved += 1
        else:
            failed += 1
        try:
            if name == "master" and ok:
                await search_api.cleanup_bot_delete_results([("master", fid)])
            elif name != "master" and (
                ok
                or not await recycle_db.FILE_COLLECTIONS[name].find_one(
                    {"_id": fid}, {"_id": 1}
                )
            ):
                # The record may have been deleted even if subsequent mirror
                # cleanup failed; still reconcile its group metadata.
                await search_api._cleanup_deleted_copy(fid, name)
        except Exception:
            failed += 1
    if require_all:
        for col in recycle_db.source_file_collections().values():
            if await col.find_one({"_id": fid}, {"_id": 1}):
                failed += 1  # A changed, failed or newly added source remains.
                break
    bases = {f"{name}:{fid}" for name in recycle_db.FILE_COLLECTIONS}
    prefixes = tuple(base + ":" for base in bases)
    for key in list(search_api.thumb_cache.keys()):
        if key in bases or key.startswith(prefixes):
            search_api.thumb_cache.pop(key, None)
    search_api._invalidate_search_caches()
    if failed:
        return web.json_response(
            {
                "error": "Some copies or group cleanup could not be completed. Check the library and bin before retrying.",
                "moved": moved,
            },
            status=409,
            dumps=fast_json,
        )
    return web.json_response({"success": True, "moved": moved}, dumps=fast_json)


@recycle_routes.post("/api/recycle/active-execute")
async def api_recycle_active_execute(req):
    role, owner = await get_auth(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    try:
        data = await req.json()
        token, fid = data.get("token"), data.get("id")
        preview = _ACTIVE_PREVIEWS.get(token) if isinstance(token, str) else None
        if (
            not preview
            or preview["owner"] != owner
            or preview["expires"] <= time.monotonic()
            or fid not in preview["targets"]
        ):
            return web.json_response(
                {
                    "error": "Preview expired or file already processed. Refresh before retrying.",
                    "code": "preview_expired",
                },
                status=409,
                dumps=fast_json,
            )
        copies = preview["targets"].pop(
            fid
        )  # claim before the first await; never execute twice
        if not preview["targets"]:
            _ACTIVE_PREVIEWS.pop(token, None)
        return await _move_active_copies(
            fid, owner, copies, require_all=preview["scope"] == "all"
        )
    except Exception:
        return web.json_response(
            {
                "error": "Operation interrupted. Check the library and Recycle Bin before retrying."
            },
            status=500,
            dumps=fast_json,
        )


@recycle_routes.get("/api/recycle/list")
async def api_recycle_list(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    try:
        offset = max(0, int(req.query.get("offset", 0)))
        limit = max(1, min(int(req.query.get("limit", 24)), 100))
    except (TypeError, ValueError):
        return web.json_response(
            {"error": "Invalid page."}, status=400, dumps=fast_json
        )
    q = str(req.query.get("q", "") or "").strip()[:120]
    collection = str(req.query.get("col", "all") or "all").lower()
    if collection not in ("all", "primary", "cloud", "archive"):
        collection = "all"
    try:
        total, docs = await list_recycle_files(q, offset, limit, collection)
    except Exception:
        return web.json_response(
            {"error": "Could not load the Recycle Bin. Please try again."},
            status=503,
            dumps=fast_json,
            headers={"Cache-Control": "no-store"},
        )
    items = []
    for doc in docs:
        original = doc.get("original") or {}
        raw_size = original.get("file_size") or 0
        try:
            size = get_size(raw_size) if raw_size else ""
        except (TypeError, ValueError):
            size = ""
        items.append(
            {
                "id": str(doc.get("_id", "")),
                "file_id": str(doc.get("file_id", "")),
                "file_name": str(
                    original.get("file_name") or doc.get("file_name") or "Deleted file"
                ),
                "file_size": size,
                "collection": str(doc.get("source_col") or ""),
                "deleted_at": int(doc.get("deleted_at") or 0),
                "deleted_by": doc.get("deleted_by"),
                "group_id": str(original.get("group_id") or ""),
                "thumb": str(original.get("thumb_url") or ""),
                "playable": bool(str(original.get("file_ref") or "").strip()),
            }
        )
    return web.json_response(
        {"total": total, "offset": offset, "limit": limit, "items": items},
        dumps=fast_json,
        headers={"Cache-Control": "no-store"},
    )


@recycle_routes.get("/api/recycle/select-all")
async def api_recycle_select_all(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    q = str(req.query.get("q", "") or "").strip()[:120]
    collection = str(req.query.get("col", "all") or "all").lower()
    if collection not in ("all", "primary", "cloud", "archive"):
        return web.json_response(
            {"error": "Invalid collection."}, status=400, dumps=fast_json
        )
    flt = {}
    if q:
        flt["file_name"] = re.compile(re.escape(q), re.IGNORECASE)
    if collection != "all":
        flt["source_col"] = collection
    try:
        docs = (
            await recycle_db.recycle_bin.find(flt, {"_id": 1})
            .limit(5001)
            .to_list(length=5001)
        )
    except Exception:
        return web.json_response(
            {"error": "Could not select entries. No entries were changed."},
            status=503,
            dumps=fast_json,
        )
    if len(docs) > 5000:
        return web.json_response(
            {
                "error": "More than 5,000 entries match. Narrow the search before selecting all."
            },
            status=400,
            dumps=fast_json,
        )
    return web.json_response(
        {"ids": [str(doc["_id"]) for doc in docs]},
        dumps=fast_json,
        headers={"Cache-Control": "no-store"},
    )


async def _admin_payload(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return None, web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    try:
        data = await req.json()
    except Exception:
        return None, web.json_response(
            {"error": "Invalid request."}, status=400, dumps=fast_json
        )
    if not isinstance(data, dict):
        return None, web.json_response(
            {"error": "Invalid request."}, status=400, dumps=fast_json
        )
    return data, None


async def _preview_stream(ref):
    from temr.web.search_api import (
        TelegramConnecting,
        _tunnel_stream,
        logger as search_logger,
    )

    if not isinstance(ref, str) or not ref.strip():
        return web.json_response(
            {"error": "This record has no Telegram media reference to play."},
            status=400,
            dumps=fast_json,
        )
    try:
        # Both previews have already selected the exact record. Looking it up
        # again in Master could open a different copy and delays playback.
        url = await _tunnel_stream(ref.strip(), "inline", resolve=False)
    except TelegramConnecting as exc:
        return web.json_response(
            {"error": str(exc)},
            status=503,
            dumps=fast_json,
            headers={"Retry-After": "5"},
        )
    except Exception as exc:
        search_logger.warning("Media preview failed (%s)", type(exc).__name__)
        return web.json_response(
            {"error": "Telegram could not open this media. It may have expired."},
            status=502,
            dumps=fast_json,
        )
    return web.json_response(
        {"url": url}, dumps=fast_json, headers={"Cache-Control": "no-store"}
    )


@recycle_routes.post("/api/recycle/active-stream")
async def api_recycle_active_stream(req):
    data, error = await _admin_payload(req)
    if error is not None:
        return error
    fid, source = data.get("id"), data.get("collection")
    if (
        not isinstance(fid, str)
        or not fid.strip()
        or len(fid) > 512
        or source not in ("master", "primary", "cloud", "archive")
    ):
        return web.json_response(
            {"error": "Invalid file or collection."}, status=400, dumps=fast_json
        )
    col = recycle_db.FILE_COLLECTIONS.get(source)
    if col is None:
        return web.json_response(
            {"error": "This collection is unavailable."}, status=503, dumps=fast_json
        )
    try:
        doc = await col.find_one({"_id": fid}, {"file_ref": 1, "file_id": 1})
    except Exception:
        return web.json_response(
            {"error": "Could not load the active file."}, status=503, dumps=fast_json
        )
    if doc is None:
        return web.json_response(
            {"error": "This active file is no longer in the selected collection."},
            status=404,
            dumps=fast_json,
        )
    return await _preview_stream(doc.get("file_ref") or doc.get("file_id") or fid)


@recycle_routes.post("/api/recycle/stream")
async def api_recycle_stream(req):
    data, error = await _admin_payload(req)
    if error is not None:
        return error
    original = await get_recycle_original(str(data.get("id") or ""))
    if not isinstance(original, dict) or not original:
        return web.json_response(
            {"error": "This item is no longer in the Recycle Bin."},
            status=404,
            dumps=fast_json,
        )
    return await _preview_stream(original.get("file_ref"))


@recycle_routes.post("/api/recycle/restore")
async def api_recycle_restore(req):
    data, error = await _admin_payload(req)
    if error is not None:
        return error
    replace = data.get("replace", False)
    revision = data.get("revision")
    if not isinstance(replace, bool) or (
        replace and (not isinstance(revision, str) or len(revision) != 64)
    ):
        return web.json_response(
            {"error": "Invalid replacement confirmation."}, status=400, dumps=fast_json
        )
    original = await get_recycle_original(str(data.get("id") or ""))
    result = await restore_recycle_file(
        str(data.get("id") or ""), replace=replace, revision=revision
    )
    # A failed operation can still have written part of a restore. Don't leave
    # cached search results or thumbnails showing the pre-restore record.
    try:
        from temr.web.search_api import (
            _invalidate_search_caches,
            thumb_cache,
            FILE_COLLECTIONS,
        )

        _invalidate_search_caches()
        fid = (original or {}).get("_id")
        if fid is not None:
            prefixes = [f"{name}:{fid}" for name in FILE_COLLECTIONS]
            for key in thumb_cache.keys():
                if any(
                    key == prefix or key.startswith(prefix + ":") for prefix in prefixes
                ):
                    thumb_cache.pop(key, None)
    except Exception:
        pass
    if not result.get("ok"):
        if result.get("conflict"):
            return web.json_response(
                {
                    key: result[key]
                    for key in (
                        "error",
                        "conflict",
                        "collection",
                        "current_name",
                        "revision",
                    )
                },
                status=409,
                dumps=fast_json,
            )
        status = 409 if result.get("changed") else 400
        return web.json_response(
            {"error": result.get("error") or "Could not restore."},
            status=status,
            dumps=fast_json,
        )
    return web.json_response(
        {
            "success": True,
            "replaced": bool(result.get("replaced")),
            "collection": result.get("collection") or "",
        },
        dumps=fast_json,
    )


@recycle_routes.post("/api/recycle/purge")
async def api_recycle_purge(req):
    data, error = await _admin_payload(req)
    if error is not None:
        return error
    bulk = data.get("bulk", False)
    if not isinstance(bulk, bool):
        return web.json_response(
            {"error": "Invalid deletion mode."}, status=400, dumps=fast_json
        )
    if not await purge_recycle_file(
        str(data.get("id") or ""), send_to_channel=not bulk
    ):
        return web.json_response(
            {
                "error": "This item is unavailable or another restore is in progress. Please refresh."
            },
            status=409,
            dumps=fast_json,
        )
    return web.json_response({"success": True}, dumps=fast_json)


@recycle_routes.get("/api/recycle/count")
async def api_recycle_count(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.json_response(
            {"error": "Core Admin Authorization Required!"}, status=403, dumps=fast_json
        )
    try:
        count = await recycle_file_count()
    except Exception:
        return web.json_response(
            {"error": "Could not count Recycle Bin entries. Please try again."},
            status=503,
            dumps=fast_json,
            headers={"Cache-Control": "no-store"},
        )
    return web.json_response(
        {"count": count}, dumps=fast_json, headers={"Cache-Control": "no-store"}
    )
