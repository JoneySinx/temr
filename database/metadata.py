import asyncio
import base64
import logging
import re
from struct import pack

from pyrogram.file_id import FileId

from database.files import propagate_file_fields
from database.store import FILE_COLLECTIONS, SAVED_THUMBNAIL
from library_maintenance import (
    ERROR_FIELD,
    FAILED_QUERY,
    PROBE_ERROR_FIELD,
    RESOLUTION_FAILURE_FIELD,
    RETRY_FIELD,
    has_repair_failure,
)

logger = logging.getLogger(__name__)


META_SCHEMA_VERSION = 2

def build_media_meta(media, probed=None):
    w = int(getattr(media, "width", 0) or 0)
    h = int(getattr(media, "height", 0) or 0)
    if probed:
        try:
            pw, ph = int(probed.get("w") or 0), int(probed.get("h") or 0)
        except (TypeError, ValueError):
            pw = ph = 0
        if pw > 0 and ph > 0:
            w, h = pw, ph
    return {
        "v": META_SCHEMA_VERSION,
        "w": w,
        "h": h,
        "mime": str(getattr(media, "mime_type", None) or ""),
    }

def msg_media(msg):
    return getattr(msg, msg.media.value, None) if getattr(msg, "media", None) else None

_DOC_MIME_TYPE_MAP = (
    ("video/", "video"),
    ("audio/", "audio"),
)

def media_true_type(media):
    obj_type = type(media).__name__.lower()
    if obj_type != "document":
        return obj_type
    mime = (getattr(media, "mime_type", None) or "").lower()
    for prefix, real in _DOC_MIME_TYPE_MAP:
        if mime.startswith(prefix):
            return real
    return obj_type

# v1 was also written by indexing. Only a successful library repair writes v2.
RESOLUTION_PROBE_VERSION = 2
RESOLUTION_MANUAL_FIELD = "_resolution_manual_complete"
# quality_override is only written by the admin file editor. It also covers
# existing admin edits made before a poster was required to clear a failure.
ADMIN_QUALITY = re.compile(r"\S")
NO_ADMIN_QUALITY = {"quality_override": {"$not": ADMIN_QUALITY}}
# The former _resolution_policy is present on some existing files. Only
# first inserts after this rollout carry the new marker, including mirrors.
RESOLUTION_POLICY_FIELD = "_library_repair_v"


LEGACY_POSTER = {RESOLUTION_POLICY_FIELD: {"$exists": False}, "thumb_url": SAVED_THUMBNAIL}
# A saved poster never waives a failed or interrupted repair.
ACCEPTED_LEGACY_FILE = {**LEGACY_POSTER, "$nor": FAILED_QUERY["$or"]}
UNVERIFIED_RESOLUTION = {
    **NO_ADMIN_QUALITY, "meta.resolution_probe_v": {"$ne": RESOLUTION_PROBE_VERSION},
    "$nor": [ACCEPTED_LEGACY_FILE],
}


def has_legacy_poster(doc):
    thumb = doc.get("thumb_url")
    return RESOLUTION_POLICY_FIELD not in doc and isinstance(thumb, str) and bool(SAVED_THUMBNAIL.match(thumb))


def resolution_status(doc):
    quality = doc.get("quality_override")
    if isinstance(quality, str) and quality.strip():
        return "admin"
    meta = doc.get("meta")
    if isinstance(meta, dict) and meta.get("resolution_probe_v") == RESOLUTION_PROBE_VERSION:
        return "repair"
    if has_repair_failure(doc):
        return "failed"
    return "legacy" if has_legacy_poster(doc) else "pending"


async def editor_verification_status(doc, source):
    """A stored poster on one mirror must not conceal a failed source."""
    if has_repair_failure(doc):
        return "failed"
    status = resolution_status(doc)
    if status == "legacy":
        projection = {"thumb_url": 1, RETRY_FIELD: 1, RESOLUTION_FAILURE_FIELD: 1, ERROR_FIELD: 1}
        mirrors = await asyncio.gather(*(
            col.find_one({"_id": doc["_id"]}, projection)
            for name, col in FILE_COLLECTIONS.items() if name != source))
        if any(has_repair_failure(copy) for copy in mirrors if copy):
            return "failed"
        if any(not SAVED_THUMBNAIL.match(str(copy.get("thumb_url") or "")) for copy in mirrors if copy):
            return "pending"
    return status


async def reconcile_manual_resolution(file_id, *, clear_quality=False):
    """A saved admin quality is independent of the file's thumbnail."""
    for col in FILE_COLLECTIONS.values():
        if clear_quality:
            # Removing an override exposes the last repair result, if any.
            # An unverified file returns to pending without inventing a failure.
            await col.update_one({"_id": file_id, **NO_ADMIN_QUALITY},
                                 {"$unset": {RESOLUTION_MANUAL_FIELD: ""}})
            continue
        manual = {"_id": file_id, "quality_override": ADMIN_QUALITY}
        # Preserve unrelated failures and live claims. Older repairs sometimes
        # left a retry token solely for a resolution failure.
        await col.update_one(
            {**manual, RESOLUTION_FAILURE_FIELD: True, ERROR_FIELD: {"$exists": False},
             RETRY_FIELD: {"$exists": True, "$not": re.compile("^running:")}},
            {"$unset": {RETRY_FIELD: ""}})
        await col.update_one(
            manual, {"$unset": {RESOLUTION_FAILURE_FIELD: "", PROBE_ERROR_FIELD: "",
                                RESOLUTION_MANUAL_FIELD: ""}})


def build_meta_migration_query():
    return {
        "$and": [
            {"meta.err": {"$exists": False}},
            {"$or": [
                {"meta.v": {"$ne": META_SCHEMA_VERSION}},
                {"$and": [
                    {"file_type": "document"},
                    {"meta.mime": {"$regex": r"^(video|audio)/"}},
                ]},
            ]},
        ],
    }

async def apply_media_meta_update(col, file_id, media, current_type=None, probed=None, *, extra_meta=None,
                                  clear_resolution_failure=False, repair=False):
    meta = build_media_meta(media, probed)
    set_payload = {f"meta.{k}": v for k, v in meta.items()}
    if extra_meta:
        set_payload.update({f"meta.{k}": v for k, v in extra_meta.items()})

    probed_dur = 0
    if probed:
        try:
            probed_dur = int(probed.get("duration") or 0)
        except (TypeError, ValueError):
            probed_dur = 0
    if probed_dur > 0:
        set_payload["duration"] = probed_dur
    else:
        duration = getattr(media, "duration", None)
        if duration:
            set_payload["duration"] = int(duration)

    if current_type is not None:
        true_type = media_true_type(media)
        if true_type != current_type:
            set_payload["file_type"] = true_type

    unset_fields = ["meta.err"]
    if clear_resolution_failure:
        unset_fields.extend([RESOLUTION_FAILURE_FIELD, PROBE_ERROR_FIELD, RESOLUTION_MANUAL_FIELD])
    if repair and not clear_resolution_failure:
        # A metadata-only refresh must not replace already checked dimensions
        # with Telegram attributes on this record or its mirrors.
        set_payload.pop("meta.w", None)
        set_payload.pop("meta.h", None)
    guard = NO_ADMIN_QUALITY if repair and clear_resolution_failure else {}
    result = await col.update_one(
        {"_id": file_id, **guard},
        {"$set": set_payload, "$unset": {key: "" for key in unset_fields}},
    )
    if repair and not result.matched_count:
        return None
    await propagate_file_fields(file_id, set_fields=set_payload, guard=guard,
                                unset_fields=unset_fields, skip_collections=[col], strict=repair)
    return meta


def stored_thumbnail_fields(message):
    """Only storage-channel photos qualify as permanent, not index previews."""
    photo = getattr(message, "photo", None)
    sizes = getattr(photo, "sizes", None)
    photo_id = getattr(photo, "file_id", None) or (getattr(sizes[-1], "file_id", None) if sizes else None)
    if photo_id:
        return {"thumb_url": f"TG_ID:{photo_id}", "is_thumb_permanent": True}
    return None


def best_thumbnail_id(media):
    choices = (t for t in getattr(media, "thumbs", None) or ()
               if isinstance(getattr(t, "file_id", None), str)
               and len(t.file_id.strip()) > 20 and "NO_THUMB" not in t.file_id)
    best = max(choices, default=None, key=lambda t: (getattr(t, "width", 0) or 0)
               * (getattr(t, "height", 0) or 0))
    return best.file_id.strip() if best else None


_FILENAME_RES_RE = re.compile(r"(?<![A-Za-z0-9])(\d{3,4})[x×](\d{3,4})(?![A-Za-z0-9])", re.IGNORECASE)
_FILENAME_QUALITY_RE = re.compile(r"(?<![A-Za-z0-9])((?:240|360|480|540|576|720|1080|1440|2160|4320)\s*p|[48]k|uhd)(?![A-Za-z0-9])", re.IGNORECASE)
_RES_MIN_W, _RES_MAX_W = 320, 7680
_RES_MIN_H, _RES_MAX_H = 200, 4320

def get_resolution_text(width, height, file_name=""):
    try:
        w = int(width or 0)
        h = int(height or 0)
    except (TypeError, ValueError, OverflowError):
        w = h = 0

    if w > 0 and h > 0:
        return f"{w}×{h}"

    if file_name:
        m = _FILENAME_RES_RE.search(str(file_name))
        if m:
            fw, fh = int(m.group(1)), int(m.group(2))
            if _RES_MIN_W <= fw <= _RES_MAX_W and _RES_MIN_H <= fh <= _RES_MAX_H:
                return f"{fw}×{fh}"
        m = _FILENAME_QUALITY_RE.search(str(file_name))
        if m:
            value = re.sub(r"\s+", "", m.group(1)).lower()
            return value.upper() if value.endswith("k") or value == "uhd" else value
    return ""

def doc_resolution_text(doc):
    meta = doc.get("meta") or {}
    return get_resolution_text(meta.get("w", 0), meta.get("h", 0), doc.get("file_name", ""))


def encode_file_id(s: bytes) -> str:
    r, n = b"", 0
    for i in s + bytes([22]) + bytes([4]):
        if i == 0: n += 1
        else:
            if n: r += b"\x00" + bytes([n]); n = 0
            r += bytes([i])
    return base64.urlsafe_b64encode(r).decode().rstrip("=")

def unpack_new_file_id(new_file_id: str):
    try:
        decoded = FileId.decode(new_file_id)
        return encode_file_id(pack("<iiqq", int(decoded.file_type), decoded.dc_id, decoded.media_id, decoded.access_hash))
    except Exception as e:
        logger.error(f"unpack_new_file_id error: {e}")
        return None
