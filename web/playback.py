import asyncio
import logging
import time

from aiohttp import web
from lru import LRU

from database import recent
from database.files import get_files_by_ids
from database.group_search import GROUP_PROJECTION
from database.metadata import doc_resolution_text, unpack_new_file_id
from database.store import FILE_COLLECTIONS, groups
from database.users_chats_db import db
from info import BIN_CHANNEL
from shared_work import shared_read, shared_task
from stream_security import STREAM_TTL, sign_params, verify
from utils import get_duration_str, get_size, temp
from web.grouping import duration_seconds, episode_identity, group_type, order_series
from web.http import fast_json_response, private_json, read_object
from web.identity import require_admin
from web.media_urls import thumbnail_version
from web.results import (
    _display_group_name,
    _episode_cards,
    _quality_description,
    _quality_label,
    apply_group_quality_labels,
)
from web.utils.media_info import get_media_info, prime_media_info

logger = logging.getLogger(__name__)
routes = web.RouteTableDef()


SWITCH_ITEM_LIMIT = 300
SWITCH_EPISODE_LIMIT = 100
_SWITCH_FIELDS = {key: 1 for key in ("file_name", "file_size", "duration", "duration_seconds",
                                     "meta", "quality_override", "thumb_url", "thumb_revision")}


def _switch_item(fid, doc, label):
    size = get_size(doc.get("file_size")) if doc.get("file_size") else ""
    detected = doc_resolution_text(doc)
    override = str(doc.get("quality_override") or "")
    quality_key, height = _quality_label(override) if override else ("", 0)
    if not height:
        quality_key, _ = _quality_label(detected, str(doc.get("file_name") or ""))
    return {"file_id": fid, "name": str(doc.get("file_name") or "Untitled"),
            "label": str(label or ""), "quality_key": quality_key,
            "thumb_col": doc.get("source_col") or "master", "thumb_revision": thumbnail_version(doc),
            "duration": get_duration_str(duration_seconds(doc)), "size": size, "res": detected}


def _switch_quality(doc):
    label, height = _quality_description(doc.get("quality_override"), doc_resolution_text(doc),
                                         str(doc.get("file_name") or ""))
    return height if height > 0 else 10 ** 9, label


def _series_episodes(rows, member_docs, current_id):
    buckets, order = {}, []
    for row in rows:
        member = row["file_id"]
        doc = member_docs[member]
        detected = row.get("episode_detected_label") or episode_identity(str(doc.get("file_name") or ""))
        key = f"episode:{detected}" if detected else f"file:{member}"
        if key not in buckets:
            buckets[key] = {"key": key, "label": "", "custom": "", "items": []}
            order.append(key)
        bucket = buckets[key]
        if row.get("episode_custom_label") and not bucket["custom"]:
            bucket["custom"] = str(row["episode_custom_label"])
        if row.get("episode_label") and not bucket["label"]:
            bucket["label"] = str(row["episode_label"])
        height, quality = _switch_quality(doc)
        bucket["items"].append((height, str(doc.get("file_name") or "").lower(), member, quality))

    episodes = []
    for position, key in enumerate(order, 1):
        bucket = buckets[key]
        bucket["items"].sort(key=lambda entry: (entry[0], entry[1]))
        items = [_switch_item(member, member_docs[member], quality)
                 for _, _, member, quality in bucket["items"]]
        for item in items:
            item["current"] = item["file_id"] == current_id
        episodes.append({"key": key, "label": bucket["custom"] or bucket["label"] or f"#{position}",
                         "current": any(item["current"] for item in items), "items": items})

    current_episode = next((episode["key"] for episode in episodes if episode["current"]), "")
    total = len(episodes)
    if total > SWITCH_EPISODE_LIMIT:
        current = next((episode for episode in episodes if episode["key"] == current_episode), None)
        episodes = episodes[:SWITCH_EPISODE_LIMIT]
        if current and current["key"] not in {episode["key"] for episode in episodes}:
            episodes[-1] = current
    return episodes, current_episode, total


async def _switches_for(fid, *, admin=False):
    candidates = await groups.find({"file_ids": fid}, GROUP_PROJECTION).limit(2).to_list(length=2)
    if not candidates:
        return None
    group = next((g for g in candidates if group_type(g) == "series"), candidates[0])

    members = list(dict.fromkeys(str(member) for member in (group.get("file_ids") or []) if member))
    member_docs = {d["_id"]: d for d in await get_files_by_ids(
        members, include_copies=False, projection=_SWITCH_FIELDS)}
    apply_group_quality_labels(group, member_docs)
    live = [member for member in members if member in member_docs]
    if fid not in member_docs or len(live) < 2:
        return None

    gtype = group_type(group)
    group_info = {"id": str(group["_id"]), "num": str(group.get("num") or group["_id"]),
                  "name": _display_group_name(group, member_docs.values()), "type": gtype, "count": len(live)}

    if gtype == "series":
        if admin:
            group_info["episode_meta"] = _episode_cards(group)
        ordered = order_series([{"file_id": member, "name": str(member_docs[member].get("file_name") or "")}
                                for member in live], group)
        episodes, current_episode, total = _series_episodes(ordered, member_docs, fid)
        group_info.update({"episode_count": total, "truncated": total > SWITCH_EPISODE_LIMIT})
        return {"group": group_info, "episodes": episodes, "current_episode": current_episode}

    variants = []
    for member in live:
        member_doc = member_docs[member]
        height, quality = _switch_quality(member_doc)
        variants.append((height, str(member_doc.get("file_name") or "").lower(), member, quality))
    variants.sort(key=lambda row: (row[0], row[1]))
    items = [_switch_item(member, member_docs[member], quality) for _, _, member, quality in variants]

    truncated = len(items) > SWITCH_ITEM_LIMIT
    if truncated:
        items = items[:SWITCH_ITEM_LIMIT]
        if fid not in {item["file_id"] for item in items}:
            height, quality = _switch_quality(member_docs[fid])
            items[-1] = _switch_item(fid, member_docs[fid], quality)
    for item in items:
        item["current"] = item["file_id"] == fid
    group_info["truncated"] = truncated
    return {"group": group_info, "items": items}


@routes.get("/api/file/switches")
async def api_file_switches(req):
    role, _ = await require_admin(req)
    fid = str(req.query.get("file_id") or "").strip()
    if not fid or len(fid) > 200:
        return private_json({"error": "Enter a valid file."}, status=400)
    try:
        result = await _switches_for(fid, admin=role == "admin")
    except Exception:
        logger.warning("in-player switch lookup failed", exc_info=True)
        return private_json({"error": "Could not load other versions. Please try again."}, status=503)
    return private_json(result or {"group": None, "items": []})


@routes.post("/api/watch/switch")
async def api_watch_switch(req):
    data = await read_object(req, "Invalid request.")
    try:
        mid = int(data.get("mid"))
    except (TypeError, ValueError, OverflowError):
        return private_json({"error": "Invalid message id."}, status=400)
    e = data.get("e")
    s = data.get("s")
    target_fid = str(data.get("file_id") or "").strip()
    if not target_fid or len(target_fid) > 200:
        return private_json({"error": "Enter a valid file."}, status=400)
    if not verify(mid, e, s):
        return private_json({"error": "Watch link expired or invalid."}, status=403)
    try:
        info = await get_media_info(mid)
        raw_fid = getattr(info, "file_id", None) if info else None
        origin_fid = unpack_new_file_id(raw_fid) if raw_fid else None
        if not origin_fid:
            return private_json({"error": "Original file not found."}, status=404)
        switches = await _switches_for(origin_fid)
        if not switches:
            return private_json({"error": "No versions available for this file."}, status=404)
        allowed = {origin_fid}
        for item in switches.get("items") or []:
            if item.get("file_id"):
                allowed.add(item["file_id"])
        for ep in switches.get("episodes") or []:
            for item in ep.get("items") or []:
                if item.get("file_id"):
                    allowed.add(item["file_id"])
        if target_fid not in allowed:
            return private_json({"error": "Requested file is not part of this group."}, status=403)
        url = await _tunnel_stream(target_fid, "inline")
        return private_json({"url": url})
    except Exception:
        logger.warning("watch page switch failed", exc_info=True)
        return private_json({"error": "Could not switch version."}, status=503)


def stream_target_path(msg_id: int, mode: str) -> str:
    return f"/{'download' if mode in ('download', 'inline') else 'watch'}/{msg_id}"


async def _wait_for_telegram(timeout: float = 6.0):
    client = getattr(temp, "BOT", None)
    if client is not None:
        return client
    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        await asyncio.sleep(0.25)
        client = getattr(temp, "BOT", None)
        if client is not None:
            return client
    return None


_stream_jobs = {}
_stream_lookups = {}
_recent_inline = LRU(64)


async def _stream_reference(fid):
    # Playback needs no captions, thumbnails or cross-collection copy inventory.
    for name in ("master", "primary", "cloud", "archive"):
        collection = FILE_COLLECTIONS.get(name)
        if collection is None:
            continue
        try:
            row = await collection.find_one({"_id": fid}, {"file_ref": 1})
        except Exception:
            logger.warning("Stream reference lookup failed in %s", name, exc_info=True)
            continue
        if row:
            return row.get("file_ref") or fid
    return fid


async def _prepare_stream(client, fid, count_play):
    msg = await client.send_cached_media(chat_id=BIN_CHANNEL, file_id=fid)
    prime_media_info(msg, warm=True)
    cleanup = db.add_to_delete_queue(BIN_CHANNEL, msg.id, STREAM_TTL)
    if count_play:
        await asyncio.gather(cleanup, db.track_video_play())
    else:
        await cleanup
    return msg


class TelegramConnecting(RuntimeError):
    def __init__(self):
        super().__init__("Telegram client is still connecting. Please retry in a few seconds.")


async def _tunnel_stream(fid: str, mode: str, *, resolve: bool = True) -> str:
    client = await _wait_for_telegram()
    if client is None:
        raise TelegramConnecting()
    if not isinstance(fid, str) or not fid:
        raise ValueError("Invalid file identifier")
    if resolve:
        lookup_key = (recent._recent_generation, fid)
        fid = await shared_read(_stream_lookups, lookup_key, _stream_reference, fid)
    key = (client, BIN_CHANNEL, fid)
    # Reopening a normal inline stream must not extend its original expiry.
    reusable = resolve and mode == "inline"
    if reusable:
        cached = _recent_inline.get(key)
        if cached and cached[0] > time.monotonic():
            await db.track_video_play()
            return cached[1]
    count_play = mode in ("watch", "inline")
    task, owner = shared_task(_stream_jobs, key, _prepare_stream, client, fid, count_play)
    msg = await asyncio.shield(task)
    if count_play and not owner:
        await db.track_video_play()
    inline = "&inline=1" if mode == "inline" else ""
    url = f"{stream_target_path(msg.id, mode)}?{sign_params(msg.id, STREAM_TTL)}{inline}"
    if reusable:
        _recent_inline[key] = (time.monotonic() + min(120, STREAM_TTL // 2), url)
    return url


@routes.get("/setup_stream")
@routes.post("/setup_stream")
async def setup_stream(req):
    post = req.method == "POST"
    headers = {"Cache-Control": "no-store"}

    def error(message, status):
        if post:
            return fast_json_response({"error": message}, status=status, headers=headers)
        return web.Response(text=message, status=status, headers=headers)

    await require_admin(req)
    data = req.query
    if post and req.can_read_body:
        data = await read_object(req, "Invalid request.")
    fid, mode = data.get("file_id"), data.get("mode", "watch")
    if not isinstance(fid, str) or not fid.strip():
        return error("Enter a valid file.", 400)
    if mode not in ("watch", "inline", "download"):
        return error("Invalid playback mode.", 400)
    try:
        url = await _tunnel_stream(fid.strip(), mode)
    except TelegramConnecting as exc:
        headers["Retry-After"] = "5"
        return error(str(exc), 503)
    except Exception as exc:
        logger.warning("Could not prepare stream (%s)", type(exc).__name__)
        return error("Could not prepare stream. Please try again.", 500)
    if post:
        return fast_json_response({"url": url}, headers=headers)
    raise web.HTTPFound(url, headers=headers)
