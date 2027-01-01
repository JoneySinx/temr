import asyncio
import io
import logging
import random
import re
import secrets
import time
from dataclasses import dataclass, field
from types import SimpleNamespace

from pyrogram import Client, filters
from pyrogram.errors import BadRequest, FloodWait, MessageNotModified
from pymongo.errors import AutoReconnect, CursorNotFound
from temr.telegram.keyboards import ui_button, ui_keyboard
from temr.media.queue import background_send

from temr.database.ia_filterdb import (
    FILE_COLLECTIONS,
    META_SCHEMA_VERSION,
    RESOLUTION_FAILURE_FIELD,
    UNVERIFIED_RESOLUTION,
    resolution_status,
    RESOLUTION_PROBE_VERSION,
    RESOLUTION_POLICY_FIELD,
    LEGACY_POSTER,
    has_legacy_poster,
    apply_media_meta_update,
    groups,
    best_thumbnail_id,
    build_meta_migration_query,
    msg_media,
    propagate_file_fields,
    stored_thumbnail_fields,
)
from temr.config import ADMINS, BIN_CHANNEL, LOG_CHANNEL, MEDIA_STORAGE_CHANNEL
from temr.media.probe import (
    VIDEO_EXTS,
    probe_telegram_file,
    should_probe_media,
    video_thumbnail,
)
from temr.media import maintenance as library_maintenance
from temr.media.maintenance import (
    ERROR_FIELD,
    FAILED_QUERY,
    PROBE_ERROR_FIELD,
    RETRY_FIELD,
    REVIEWED_FIELD,
)
from temr.common import get_readable_time
from temr.web.search_api import _invalidate_search_caches, thumb_cache

logger = logging.getLogger(__name__)
DELETE_BATCH = 100
REPAIR_PAGE_SIZE = 500
REPAIR_PAGE_ATTEMPTS = 3
_REPAIR_PROJECTION = {
    "_id": 1,
    "file_ref": 1,
    "file_id": 1,
    "file_name": 1,
    "file_size": 1,
    "file_type": 1,
    "meta": 1,
    "thumb_url": 1,
    "thumb_source": 1,
    "thumb_admin_set": 1,
    "thumb_revision": 1,
    "is_thumb_permanent": 1,
    ERROR_FIELD: 1,
    PROBE_ERROR_FIELD: 1,
    RESOLUTION_FAILURE_FIELD: 1,
    RESOLUTION_POLICY_FIELD: 1,
    RETRY_FIELD: 1,
    "quality_override": 1,
    REVIEWED_FIELD: 1,
}
# A schema version only says metadata was stored, not that dimensions were
# successfully read from the file.
_VIDEO_FILENAME = re.compile(
    r"(?:\.|\s)(?:"
    + "|".join(sorted(re.escape(ext[1:]) for ext in VIDEO_EXTS))
    + r")\s*$",
    re.I,
)
_VIDEO_TYPES = ("video", "animation", "videonote", "video_note")
_VIDEO_FILTER = {
    "$or": [
        {"file_type": {"$in": list(_VIDEO_TYPES)}},
        {"meta.mime": {"$regex": r"^video/", "$options": "i"}},
        {"file_name": _VIDEO_FILENAME},
    ]
}
RESOLUTION_QUERY = {
    **UNVERIFIED_RESOLUTION,
    "$or": [{RESOLUTION_FAILURE_FIELD: True}, _VIDEO_FILTER],
}
# New Telegram previews still need a durable backup. Keep existing posters
# unless an explicit thumbnail error is being retried.
THUMB_QUERY = {
    "$nor": [
        {**LEGACY_POSTER, ERROR_FIELD + ".stage": {"$not": re.compile("^Thumbnail")}}
    ],
    "thumb_source": {"$ne": "web"},
    "thumb_admin_set": {"$ne": True},
    "is_thumb_permanent": {"$ne": True},
    "$or": [{"thumb_url": {"$ne": "NO_THUMB"}}, _VIDEO_FILTER],
}


@dataclass
class RepairRun:
    scope: str = "new"
    token: str = field(default_factory=lambda: secrets.token_hex(6))
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    status: object = None
    total: int = 0
    scanned: int = 0
    meta: int = 0
    probed: int = 0
    pending_resolution: int = 0
    already_verified: int = 0
    admin_verified: int = 0
    probe_failed: int = 0
    thumbs: int = 0
    no_thumb: int = 0
    kept: int = 0
    errors: int = 0
    cleanup_errors: int = 0
    group_errors: int = 0
    started: float = field(default_factory=time.monotonic)

    _current_id: object = field(default_factory=object)
    _counted: set = field(default_factory=set)
    thumbnail_error: dict = None

    def begin_file(self, fid):
        # Copies are processed consecutively. Share the outcome of an
        # expensive failed extraction while still claiming each copy.
        if self._current_id != fid:
            self._current_id = fid
            self._counted.clear()
            self.thumbnail_error = None
            self.scanned += 1

    def count(self, metric):
        if metric == "kept" and "thumbs" in self._counted:
            return
        if metric == "thumbs" and "kept" in self._counted:
            self.kept -= 1
            self._counted.remove("kept")
        if metric not in self._counted:
            setattr(self, metric, getattr(self, metric) + 1)
            self._counted.add(metric)

    @property
    def claim(self):
        return "running:" + self.token


_active_run = None
_menus = {}
_SCOPES = {"new": "New files only", "failed": "Retry failed files"}


def _scope_query(scope, token=None):
    if scope == "failed":
        # A failed probe is mirrored to other copies. Do not probe those again
        # this run unless they have independent unfinished work.
        if token:
            return {
                "$and": [
                    FAILED_QUERY,
                    {
                        "$or": [
                            {RETRY_FIELD: {"$exists": True}},
                            {PROBE_ERROR_FIELD + ".run": {"$ne": token}},
                        ]
                    },
                ]
            }
        return FAILED_QUERY
    if scope != "new":
        raise ValueError("Unknown repair scope")
    # Dismissing an unrelated error is not resolution verification.
    return {
        "$nor": [*FAILED_QUERY["$or"], LEGACY_POSTER],
        "$or": [
            RESOLUTION_QUERY,
            {
                REVIEWED_FIELD: {"$ne": True},
                "$or": [build_meta_migration_query(), THUMB_QUERY],
            },
        ],
    }


def _error(stage, reason):
    return {"stage": stage, "reason": reason, "at": int(time.time())}


def _is_video(doc):
    meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
    return (
        doc.get("file_type") in _VIDEO_TYPES
        or str(meta.get("mime") or "").lower().startswith("video/")
        or bool(_VIDEO_FILENAME.search(str(doc.get("file_name") or "")))
    )


def _needs_thumb(doc):
    if has_legacy_poster(doc) and not (doc.get(ERROR_FIELD) or {}).get(
        "stage", ""
    ).startswith("Thumbnail"):
        return False
    return (
        doc.get("thumb_source") != "web"
        and doc.get("thumb_admin_set") is not True
        and doc.get("is_thumb_permanent") is not True
        and (doc.get("thumb_url") != "NO_THUMB" or _is_video(doc))
    )


def _needs_meta(doc):
    meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
    mime = meta.get("mime")
    return "err" not in meta and (
        meta.get("v") != META_SCHEMA_VERSION
        or (
            doc.get("file_type") == "document"
            and isinstance(mime, str)
            and (mime.startswith("video/") or mime.startswith("audio/"))
        )
    )


def _needs_resolution(doc):
    return resolution_status(doc) in ("pending", "failed") and (
        doc.get(RESOLUTION_FAILURE_FIELD) is True or _is_video(doc)
    )


def _valid_dimensions(probed):
    try:
        w, h = int(probed.get("w") or 0), int(probed.get("h") or 0)
        return 16 <= w <= 7680 and 16 <= h <= 4320
    except (AttributeError, TypeError, ValueError, OverflowError):
        return False


def _buttons(run):
    return ui_keyboard(
        [[ui_button("🛑 Cancel repair", callback_data=f"repair_cancel:{run.token}")]]
    )


def _summary(run, heading):
    lines = [
        f"<b>{heading}</b>",
        f"⏱ {get_readable_time(time.monotonic() - run.started)}",
        "",
        f"<b>📚 {_SCOPES[run.scope]}</b>",
        f"Checked: <code>{run.scanned:,}</code>  ·  Initially pending: <code>{run.total:,}</code>",
        f"Resolution pending at start: <code>{run.pending_resolution:,}</code>",
        "",
        "<b>🛠 Repair results</b>",
        f"🎬 Metadata updated: <code>{run.meta:,}</code>",
        f"📐 Verified by repair now: <code>{run.probed:,}</code>",
        f"Previously verified by repair: <code>{run.already_verified:,}</code>",
        f"Quality set by admin: <code>{run.admin_verified:,}</code>",
        f"🖼 Thumbnails saved: <code>{run.thumbs:,}</code>",
        f"🔒 Existing posters kept: <code>{run.kept:,}</code>",
        f"📭 No thumbnail: <code>{run.no_thumb:,}</code>",
    ]
    if run.probe_failed or run.errors or run.cleanup_errors or run.group_errors:
        lines.extend(["", "<b>⚠️ Needs attention</b>"])
        if run.probe_failed:
            lines.append(
                f"🔄 Resolution probe failed (retry): <code>{run.probe_failed:,}</code>"
            )
        if run.errors:
            lines.append(f"❗ Errors: <code>{run.errors:,}</code>")
        if run.group_errors:
            lines.append(f"↳ Includes group covers: <code>{run.group_errors:,}</code>")
        if run.cleanup_errors:
            lines.append(f"🧹 Cleanup failures: <code>{run.cleanup_errors:,}</code>")
        if not heading.endswith("running") and (run.probe_failed or run.errors):
            lines.append(
                "\nReview Admin → Failed Files or choose Retry failed files in /repair_library."
            )
    return "\n".join(lines)


async def _show(run, text, running=True):
    try:
        await run.status.edit(text, reply_markup=_buttons(run) if running else None)
    except MessageNotModified:
        pass
    except Exception:
        logger.warning("Could not update repair progress", exc_info=True)


async def _pause(run, seconds):
    try:
        await asyncio.wait_for(run.stop.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass


async def _flush_messages(client, pending, run):
    while pending:
        batch = pending[:DELETE_BATCH]
        del pending[:DELETE_BATCH]
        try:
            await client.delete_messages(BIN_CHANNEL, batch)
        except FloodWait as exc:
            await asyncio.sleep(exc.value + 1)
            try:
                await client.delete_messages(BIN_CHANNEL, batch)
            except Exception:
                run.cleanup_errors += len(batch)
                logger.warning("Could not clean repair messages", exc_info=True)
        except Exception:
            run.cleanup_errors += len(batch)
            logger.warning("Could not clean repair messages", exc_info=True)


async def _update_thumb(collection, doc, value):
    observed_thumb = doc["thumb_url"] if "thumb_url" in doc else {"$exists": False}
    revision = secrets.token_hex(16)
    result = await collection.update_one(
        {"$and": [{"_id": doc["_id"], "thumb_url": observed_thumb}, THUMB_QUERY]},
        {"$set": {**value, "thumb_revision": revision}},
    )
    if result.modified_count:
        await _sync_thumb(collection, doc["_id"], value, revision)
    return result


async def _sync_thumb(collection, fid, value, revision):
    try:
        guard = THUMB_QUERY
        if value.get("thumb_url") == "NO_THUMB":
            # Never erase a preview on another copy with a negative result.
            guard = {**guard, "thumb_url": {"$in": [None, ""]}}
        await propagate_file_fields(
            fid,
            set_fields={**value, "thumb_revision": revision},
            guard=guard,
            skip_collections=[collection],
            strict=True,
        )
        await groups.update_many(
            {"thumb_fid": fid}, {"$set": {"thumb_revision": revision}}
        )
    finally:
        for cname in FILE_COLLECTIONS:
            thumb_cache.pop(f"{cname}:{fid}", None)
        _invalidate_search_caches()


async def _thumbnail_bytes(client, doc, media, fid, samples):
    # Prefer the freshly returned preview, then the one cached at indexing.
    old = str(doc.get("thumb_url") or "")
    cached = old[6:] if old.startswith("TG_ID:") else None
    for thumb_id in dict.fromkeys((best_thumbnail_id(media), cached)):
        if not thumb_id:
            continue
        try:
            buffer = await client.download_media(thumb_id, in_memory=True)
            if buffer:
                with buffer:
                    data = buffer.getvalue()
                    if data:
                        return data
        except FloodWait:
            raise
        except Exception as exc:
            logger.debug("Telegram preview unavailable (%s)", type(exc).__name__)
    if _is_video(doc) or should_probe_media(media, doc.get("file_name")):
        return await video_thumbnail(
            client,
            getattr(media, "file_id", None) or fid,
            getattr(media, "file_size", None) or doc.get("file_size"),
            samples,
        )
    return None


async def _repair_file(client, collection, doc, run, pending, *, web_input=None):
    need_meta, need_thumb = _needs_meta(doc), _needs_thumb(doc)
    need_resolution = _needs_resolution(doc)
    status = resolution_status(doc)
    if status == "admin":
        run.count("admin_verified")
    elif status == "repair" and "probed" not in run._counted:
        run.count("already_verified")
    if doc.get(REVIEWED_FIELD) and run.scope == "new":
        need_meta = need_thumb = False
    if (doc.get(PROBE_ERROR_FIELD) or {}).get("run") == run.token:
        # A mirrored probe failure must not restart a probe for an
        # independent thumbnail retry on this copy.
        need_meta = need_resolution = False
    if not need_thumb and doc.get("thumb_url") not in (None, "", "NO_THUMB"):
        run.count("kept")
    samples = {}
    if doc.get(RESOLUTION_FAILURE_FIELD) and status in ("admin", "repair"):
        await collection.update_one(
            {
                "_id": doc["_id"],
                RETRY_FIELD: run.claim,
                "$nor": [UNVERIFIED_RESOLUTION],
            },
            {"$unset": {RESOLUTION_FAILURE_FIELD: "", PROBE_ERROR_FIELD: ""}},
        )
    # Retry the failed write even if the thumbnail itself was already saved.
    if (doc.get(ERROR_FIELD) or {}).get("stage") == "Cover sync" and not need_thumb:
        try:
            value = {"thumb_url": doc.get("thumb_url")}
            if str(value["thumb_url"]).startswith("TG_ID:"):
                value["is_thumb_permanent"] = True
            await _sync_thumb(
                collection,
                doc["_id"],
                value,
                doc.get("thumb_revision") or secrets.token_hex(16),
            )
        except Exception as exc:
            run.count("group_errors")
            return _error(
                "Cover sync",
                f"Could not refresh related thumbnails ({type(exc).__name__}).",
            )
    if not need_meta and not need_resolution:
        if not need_thumb:
            return None
        if run.thumbnail_error:
            return run.thumbnail_error
    fid = doc.get("file_ref") or doc.get("file_id") or doc.get("_id")
    if not fid:
        return _error("Telegram", "No media reference is available.")
    for attempt in range(4):
        msg = None
        stage = "Telegram fetch"
        try:
            preview = None
            if web_input is None:
                msg = await client.send_cached_media(chat_id=BIN_CHANNEL, file_id=fid)
                media = msg_media(msg)
            else:
                # The web route owns cleanup of the borrowed BIN message.
                borrowed, preview = web_input
                if borrowed is not None:
                    media = msg_media(borrowed)
                else:
                    # Indexed preview: read video bytes using the original file
                    # reference. Never infer verified dimensions from the image.
                    meta = doc.get("meta") or {}
                    media = SimpleNamespace(
                        file_id=fid,
                        file_size=doc.get("file_size"),
                        file_name=doc.get("file_name"),
                        mime_type=meta.get("mime"),
                        width=meta.get("w"),
                        height=meta.get("h"),
                    )
            if not media:
                return _error(stage, "The cached Telegram message contains no media.")
            if need_meta or need_resolution:
                stage = "Metadata"
                probed, diagnostics = {}, {}
                name = str(
                    getattr(media, "file_name", None) or doc.get("file_name") or ""
                )
                probe_needed = need_resolution or (
                    status in ("pending", "failed") and should_probe_media(media, name)
                )
                if probe_needed:
                    try:
                        probed = (
                            await probe_telegram_file(
                                client,
                                getattr(media, "file_id", None) or fid,
                                file_size=getattr(media, "file_size", None)
                                or doc.get("file_size")
                                or 0,
                                file_name=name,
                                diagnostics=diagnostics,
                                samples=samples if need_thumb else None,
                            )
                            or {}
                        )
                    except FloodWait:
                        raise
                    except Exception as exc:
                        diagnostics["reason"] = (
                            f"Video probe stopped ({type(exc).__name__})."
                        )
                        logger.warning(
                            "Media probe failed for %s", doc.get("_id"), exc_info=True
                        )
                if probe_needed and not _valid_dimensions(probed):
                    # Do not overwrite dimensions, migrate v2, or mark this video
                    # as verified when probing failed. Keep it retryable.
                    reason = diagnostics.get("reason") or (
                        "Dimensions are outside the supported 16×16 to 7680×4320 range."
                        if probed.get("w") and probed.get("h")
                        else "No readable video dimensions were found in the sampled data."
                    )
                    failure = {
                        RESOLUTION_FAILURE_FIELD: True,
                        PROBE_ERROR_FIELD: {
                            **_error("Resolution", reason),
                            "run": run.token,
                        },
                    }
                    guard = UNVERIFIED_RESOLUTION
                    failed = await collection.update_one(
                        {"_id": doc["_id"], **guard}, {"$set": failure}
                    )
                    if failed.matched_count:
                        run.count("probe_failed")
                    await propagate_file_fields(
                        doc["_id"],
                        set_fields=failure,
                        guard=guard,
                        skip_collections=[collection],
                        strict=True,
                    )
                    logger.warning(
                        "Resolution unverified for file %s; retry repair",
                        doc.get("_id"),
                    )
                else:
                    marker = (
                        {"resolution_probe_v": RESOLUTION_PROBE_VERSION}
                        if probe_needed
                        else None
                    )
                    saved = await apply_media_meta_update(
                        collection,
                        doc["_id"],
                        media,
                        current_type=None
                        if web_input and web_input[0] is None
                        else doc.get("file_type") or "",
                        probed=probed or None,
                        extra_meta=marker,
                        clear_resolution_failure=probe_needed,
                        repair=True,
                    )
                    if saved is not None:
                        run.count("meta")
                        _invalidate_search_caches()
                        if probe_needed:
                            run.count("probed")
                # FloodWait retries for the thumbnail must not re-run this step.
                need_meta = need_resolution = False

            if run.stop.is_set():
                return _error(
                    "Interrupted", "Repair stopped before the remaining steps."
                )
            if need_thumb:
                if run.thumbnail_error:
                    return run.thumbnail_error
                stage = "Thumbnail"
                data = preview or await _thumbnail_bytes(
                    client, doc, media, fid, samples
                )
                if not data:
                    run.count("no_thumb")
                    if (
                        _is_video(doc)
                        or should_probe_media(media, doc.get("file_name"))
                        or getattr(media, "thumbs", None)
                        or str(doc.get("thumb_url")).startswith("TG_ID:")
                    ):
                        return _error(
                            stage,
                            "No readable Telegram preview or video frame. Retry or upload a poster.",
                        )
                    stage = "Cover sync"
                    await _update_thumb(collection, doc, {"thumb_url": "NO_THUMB"})
                else:
                    stage = "Thumbnail upload"
                    with io.BytesIO(data) as buffer:
                        buffer.name = "thumbnail.jpg"
                        uploaded = await background_send(
                            client.send_photo,
                            chat_id=MEDIA_STORAGE_CHANNEL,
                            photo=buffer,
                        )
                    fields = stored_thumbnail_fields(uploaded)
                    if not fields:
                        return _error(stage, "Thumbnail upload returned no file ID")
                    stage = "Cover sync"
                    result = await _update_thumb(collection, doc, fields)
                    if result.modified_count:
                        run.count("thumbs")
                    else:
                        return _error(
                            "Thumbnail",
                            "The file changed before the poster could be saved. Review and retry.",
                        )
                need_thumb = False
            return None
        except FloodWait as exc:
            if run.status is None or attempt == 3:
                return _error(
                    stage, f"Telegram rate limit. Wait {exc.value}s before retrying."
                )
            await _show(
                run, _summary(run, f"⏳ Telegram rate limit: waiting {exc.value + 10}s")
            )
            await _pause(run, exc.value + 10)
            if run.stop.is_set():
                return _error(
                    "Interrupted", "Repair cancelled during a Telegram rate limit."
                )
        except Exception as exc:
            if stage == "Cover sync":
                run.count("group_errors")
            logger.warning("Repair failed for file %s", doc.get("_id"), exc_info=True)
            reason = (
                "Telegram rejected the request"
                if isinstance(exc, BadRequest)
                else "Operation failed"
            )
            return _error(stage, f"{reason} ({type(exc).__name__}).")
        finally:
            if msg is not None:
                pending.append(msg.id)
                if len(pending) >= DELETE_BATCH:
                    await _flush_messages(client, pending, run)


async def _read_repair_page(
    collection, phase_query, run, *, last_id=None, has_last=False, cross_type=False
):
    """Read and close one bounded page before any slow Telegram processing."""
    if has_last:
        # A normal range uses the _id index, but MongoDB's query comparisons
        # are type-bracketed. The infrequent expression fallback crosses BSON
        # types so an imported non-string ID cannot hide later records.
        seek = (
            {"$expr": {"$gt": ["$_id", {"$literal": last_id}]}}
            if cross_type
            else {"_id": {"$gt": last_id}}
        )
        page_query = {"$and": [phase_query, seek]}
    else:
        page_query = phase_query
    for attempt in range(REPAIR_PAGE_ATTEMPTS):
        cursor = None
        try:
            projection = {
                "_id": 1,
                RESOLUTION_POLICY_FIELD: 1,
                "thumb_url": 1,
                RETRY_FIELD: 1,
                ERROR_FIELD: 1,
                "quality_override": 1,
                "meta.resolution_probe_v": 1,
                "meta.mime": 1,
                "file_type": 1,
                "file_name": 1,
                RESOLUTION_FAILURE_FIELD: 1,
            }
            cursor = (
                collection.find(page_query, projection)
                .sort("_id", 1)
                .limit(REPAIR_PAGE_SIZE)
            )
            return await cursor.to_list(length=REPAIR_PAGE_SIZE)
        except (CursorNotFound, AutoReconnect):
            if attempt + 1 == REPAIR_PAGE_ATTEMPTS:
                raise
            logger.warning(
                "Repair page read interrupted in %s; retrying",
                collection.name,
                exc_info=True,
            )
        finally:
            if cursor is not None:
                try:
                    await cursor.close()
                except Exception:
                    logger.warning("Could not close repair page cursor", exc_info=True)
        await _pause(run, min(2**attempt, 5))
        if run.stop.is_set():
            return []


async def _process_record(
    client, run, collection, fid, phase_query, pending, *, web_input=None
):
    # Read the pre-claim state so the running token cannot be mistaken for
    # an earlier failure. A crash still leaves the claim saved for retry.
    claimed = await collection.find_one_and_update(
        {"$and": [{"_id": fid}, phase_query]},
        {"$set": {RETRY_FIELD: run.claim}},
        projection=_REPAIR_PROJECTION,
    )
    if claimed is None:
        return False
    run.begin_file(fid)
    error = await _repair_file(
        client, collection, claimed, run, pending, web_input=web_input
    )
    # Probe failures have a separate flag shared with the file editor.
    # Other failures retain the retry marker until a successful retry.
    if error:
        run.count("errors")
        if error["stage"].startswith("Thumbnail"):
            run.thumbnail_error = error
        update = {"$set": {RETRY_FIELD: run.token, ERROR_FIELD: error}}
    else:
        update = {"$unset": {RETRY_FIELD: "", ERROR_FIELD: ""}}
    await collection.update_one({"_id": fid, RETRY_FIELD: run.claim}, update)
    return True


async def repair_web_preview(client, collection, fid, existing, message, preview):
    """Reuse an actual web fetch without a library scan or another BIN send."""
    if message is None and not existing.get("file_ref"):
        return False
    run = RepairRun()
    if not library_maintenance.try_begin_repair(run.claim):
        return False
    try:
        if any(
            await asyncio.gather(
                *(
                    col.find_one({"_id": fid, **FAILED_QUERY}, {"_id": 1})
                    for col in FILE_COLLECTIONS.values()
                    if col is not collection
                )
            )
        ):
            return False
        guard = {
            RESOLUTION_POLICY_FIELD: 1,
            "file_ref": existing.get("file_ref"),
            "thumb_url": existing.get("thumb_url"),
            REVIEWED_FIELD: {"$ne": True},
        }
        return await _process_record(
            client,
            run,
            collection,
            fid,
            {"$and": [_scope_query("new"), guard]},
            [],
            web_input=(message, preview),
        )
    finally:
        library_maintenance.end_repair()


async def retry_file(client, fid, copies):
    """Run the same repair steps for the reviewed copies, without a library scan."""
    run = RepairRun(scope="failed")
    if not library_maintenance.try_begin_repair(run.claim):
        return False
    pending = []
    try:
        for source, snapshot in copies.items():
            # A preceding source can fix a mirror. Recheck eligibility, and
            # never take over a different retry claim.
            marker = snapshot.get(RETRY_FIELD, {"$exists": False})
            query = {
                "$and": [_scope_query(run.scope, run.token), {RETRY_FIELD: marker}]
            }
            await _process_record(
                client, run, FILE_COLLECTIONS[source], fid, query, pending
            )
        return True
    finally:
        try:
            await _flush_messages(client, pending, run)
        finally:
            library_maintenance.end_repair()


async def _pending_files(phase_query, run):
    # Snapshot just the matching IDs and collection names, never the full
    # documents. Close each cursor before Telegram work. Claims recheck scope.
    files = {}
    pending_resolution = set()
    # Include failed IDs in the same paged scan to keep their other copies
    # out of New files. Retry alone may process the failed records.
    failed_ids = set()
    scan = {"$or": [phase_query, FAILED_QUERY]} if run.scope == "new" else phase_query
    for name, collection in FILE_COLLECTIONS.items():
        last_id, has_last = None, False
        while not run.stop.is_set():
            page = await _read_repair_page(
                collection, scan, run, last_id=last_id, has_last=has_last
            )
            if not page and has_last and not run.stop.is_set():
                page = await _read_repair_page(
                    collection,
                    scan,
                    run,
                    last_id=last_id,
                    has_last=True,
                    cross_type=True,
                )
            if not page:
                break
            for doc in page:
                last_id, has_last = doc["_id"], True
                if run.scope == "new" and library_maintenance.has_repair_failure(doc):
                    failed_ids.add(last_id)
                    continue
                files.setdefault(last_id, []).append(name)
                if _needs_resolution(doc):
                    pending_resolution.add(last_id)
    for fid in failed_ids:
        files.pop(fid, None)
        pending_resolution.discard(fid)
    run.pending_resolution = len(pending_resolution)
    return files


async def run_repair(client, run):
    phase_query = _scope_query(run.scope, run.token)
    pending = []
    interrupted = False
    try:
        files = await _pending_files(phase_query, run)
        run.total = len(files)
        await _show(run, _summary(run, "🔄 Library repair running"))
        for fid, sources in files.items():
            if run.stop.is_set():
                break
            before = run.scanned
            for name in sources:
                if run.stop.is_set():
                    break
                await _process_record(
                    client, run, FILE_COLLECTIONS[name], fid, phase_query, pending
                )
            if run.scanned == before:
                continue
            if run.scanned % 10 == 0:
                await _show(run, _summary(run, "🔄 Library repair running"))
            if not run.stop.is_set() and run.scanned < run.total:
                await _pause(run, random.uniform(8.0, 14.0))
    except asyncio.CancelledError:
        interrupted = True
        raise
    except Exception:
        interrupted = True
        run.errors += 1
        logger.exception("Library repair stopped unexpectedly")
    finally:
        await _flush_messages(client, pending, run)
        heading = (
            "🛑 Library repair cancelled"
            if run.stop.is_set()
            else "❌ Library repair interrupted"
            if interrupted
            else "⚠️ Library repair finished with errors"
            if run.errors or run.cleanup_errors or run.probe_failed
            else "✅ Library repair complete"
        )
        report = _summary(run, heading)
        await _show(run, report, running=False)
        if LOG_CHANNEL:
            try:
                await client.send_message(LOG_CHANNEL, report)
            except Exception:
                logger.warning("Could not send library repair log", exc_info=True)


@Client.on_message(filters.command("repair_library") & filters.user(ADMINS))
async def repair_library_cmd(client, message):
    if not message.from_user or message.from_user.id not in ADMINS:
        return
    if _active_run is not None:
        return await message.reply("⏳ A library repair is already running.")
    buttons = [
        [ui_button(title, callback_data="repair_scope:" + scope)]
        for scope, title in _SCOPES.items()
    ]
    buttons.append([ui_button("Cancel", callback_data="repair_scope:cancel")])
    menu = await message.reply(
        "<b>Library repair</b>\nChoose what to process.\n\n"
        "New files only — new files and missing thumbnails without previous failures.\n"
        "Retry failed files — previous errors and unfinished repairs.",
        reply_markup=ui_keyboard(buttons),
    )
    _menus[message.from_user.id] = (menu.chat.id, menu.id)


@Client.on_callback_query(filters.regex(r"^repair_scope:(new|failed|cancel)$"))
async def repair_scope(client, query):
    global _active_run
    if not query.from_user or query.from_user.id not in ADMINS:
        return await query.answer("Admin only.", show_alert=True)
    uid = query.from_user.id
    if not query.message or _menus.get(uid) != (
        query.message.chat.id,
        query.message.id,
    ):
        return await query.answer(
            "Please use your latest /repair_library menu.", show_alert=True
        )
    scope = query.data.split(":", 1)[1]
    if scope not in _SCOPES and scope != "cancel":
        return await query.answer("Invalid repair option.", show_alert=True)
    if scope == "cancel":
        _menus.pop(uid)
        await query.answer()
        return await query.message.edit("Library repair cancelled.")
    run = RepairRun(scope=scope, status=query.message)
    if not library_maintenance.try_begin_repair(run.claim):
        return await query.answer(
            "A library repair is already running.", show_alert=True
        )
    _menus.pop(uid)
    _active_run = run
    try:
        await query.answer("Starting repair…")
        await _show(run, "Starting " + _SCOPES[scope] + "…")
        await run_repair(client, run)
    finally:
        if _active_run is run:
            _active_run = None
        library_maintenance.end_repair()


@Client.on_callback_query(filters.regex(r"^repair_cancel:"))
async def repair_cancel(client, query):
    run = _active_run
    if not query.from_user or query.from_user.id not in ADMINS:
        return await query.answer("❌ Admin only.", show_alert=True)
    if (
        not run
        or not run.status
        or not query.message
        or query.data != f"repair_cancel:{run.token}"
        or query.message.chat.id != run.status.chat.id
        or query.message.id != run.status.id
    ):
        return await query.answer("This repair is no longer running.", show_alert=True)
    run.stop.set()
    await query.answer("🛑 Stopping after the current operation.")
