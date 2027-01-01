import asyncio
import logging
import re
import time
import uuid

from bson.objectid import ObjectId

from database.store import (
    FILE_COLLECTIONS,
    FILE_PROJECTION,
    _master_col,
    actors,
    archive,
    cloud,
    primary,
    source_file_collections,
)
from info import USE_CAPTION_FILTER

logger = logging.getLogger(__name__)


async def propagate_file_fields(file_id, set_fields=None, unset_fields=None,
                                guard=None, skip_collections=(), strict=False):
    upd = {}
    clean_set = {k: v for k, v in (set_fields or {}).items()}
    if clean_set:
        upd["$set"] = clean_set
    if unset_fields:
        upd["$unset"] = {k: "" for k in unset_fields}
    if not upd:
        return
    skip_items = tuple(skip_collections)
    skip = {str(name).lower() for name in skip_items}
    for cname, col in FILE_COLLECTIONS.items():
        if (cname in skip or str(col.name).lower() in skip
                or any(item is col for item in skip_items)):
            continue
        flt = {"_id": file_id}
        if guard:
            flt.update(guard)
        try:
            await col.update_one(flt, upd)
        except Exception:
            logger.warning("File field propagate failed (%s)", cname, exc_info=True)
            if strict:
                raise


async def propagate_file_edit(file_id, *, name=None, caption=None,
                              quality=None, clear_quality=False):
    set_fields = {}
    if name is not None:
        set_fields["file_name"] = name
    if caption is not None:
        set_fields["caption"] = caption
    if quality:
        set_fields["quality_override"] = quality
    await propagate_file_fields(
        file_id,
        set_fields=set_fields or None,
        unset_fields=["quality_override"] if clear_quality else None,
    )


async def get_file_details(file_id):
    try:
        for col in [primary, cloud, archive]:
            doc = await col.find_one({"_id": file_id}, FILE_PROJECTION)
            if doc:
                doc["file_id"] = doc["_id"]
                return doc
        mcol = _master_col()
        if mcol is not None:
            doc = await mcol.find_one({"_id": file_id}, FILE_PROJECTION)
            if doc:
                doc["file_id"] = doc["_id"]
                return doc
        return None
    except Exception as e:
        logger.error(f"get_file_details error: {e}")
        return None


async def lookup_file_documents(ids, sources, projection=FILE_PROJECTION, *, tolerate_errors=False):
    """Read only outstanding IDs, using the caller's collection order and visibility."""
    remaining = {fid for fid in ids if fid}
    found = {}
    for name, collection in sources.items():
        if not remaining:
            break
        wanted = list(remaining)
        for start in range(0, len(wanted), 1000):
            batch = wanted[start:start + 1000]
            try:
                cursor = collection.find({"_id": {"$in": batch}}, projection)
                docs = await cursor.to_list(length=len(batch))
            except Exception:
                if not tolerate_errors:
                    raise
                logger.warning("File lookup failed in %s", name, exc_info=True)
                break
            for doc in docs:
                fid = doc["_id"]
                doc["source_col"] = name
                found[fid] = doc
                remaining.discard(fid)
    return found


async def get_files_by_ids(ids, *, include_copies=True, projection=FILE_PROJECTION):
    master = _master_col()
    sources = {"master": master} if master is not None else {}
    sources.update(primary=primary, cloud=cloud, archive=archive)
    docs = await lookup_file_documents(ids, sources, projection, tolerate_errors=True)
    out = list(docs.values())
    for doc in out:
        doc["file_id"] = doc["_id"]
    if out and include_copies:
        presence = {}
        wanted = [d["_id"] for d in out]

        async def find_copies(name, col):
            found = []
            try:
                async for hit in col.find({"_id": {"$in": wanted}}, {"_id": 1}):
                    found.append(hit["_id"])
            except Exception:
                logger.warning("file copies lookup failed (%s)", name, exc_info=True)
            return name, found

        # Copy-presence queries are independent; keep their existing failure
        # isolation while avoiding one network round trip per source in series.
        copies = await asyncio.gather(*(find_copies(name, col)
                                        for name, col in source_file_collections().items()))
        for name, found_ids in copies:
            for fid in found_ids:
                presence.setdefault(fid, set()).add(name)
        for d in out:
            copies = set(presence.get(d["_id"], ()))
            if d.get("source_col") != "master":
                copies.add(d.get("source_col") or "primary")
            d["copies"] = sorted(copies)
    return out


def build_actor_search_filter(actor_name, tags_list=None):
    all_terms = []
    if actor_name and str(actor_name).strip():
        all_terms.append(str(actor_name).strip())
    if tags_list and isinstance(tags_list, list):
        for t in tags_list:
            if t and str(t).strip():
                t_str = str(t).strip()
                if t_str not in all_terms:
                    all_terms.append(t_str)
    if not all_terms:
        return None, None, []

    escaped_terms = [re.escape(term) for term in all_terms]
    combined_raw = r'(' + '|'.join(escaped_terms) + r')'
    try:
        regex = re.compile(combined_raw, flags=re.IGNORECASE)
    except Exception:
        regex = re.compile(re.escape(all_terms[0]), flags=re.IGNORECASE)

    reg_flt = {"$or": [{"file_name": regex}, {"caption": regex}]} if USE_CAPTION_FILTER else {"file_name": regex}
    return regex, reg_flt, all_terms


async def delete_actor_profile(actor_id):
    try:
        res = await actors.delete_one({"_id": ObjectId(actor_id)})
        return bool(res.deleted_count)
    except Exception as e:
        logger.error(f"delete_actor_profile error: {e}")
        return False

async def delete_gallery_image_by_index(actor_id, index: int):
    try:
        oid = ObjectId(actor_id)
        doc = await actors.find_one({"_id": oid}, {"gallery": 1})
        gallery = (doc or {}).get("gallery")
        if not isinstance(gallery, list) or index < 0 or index >= len(gallery):
            return False
        remaining = gallery[:index] + gallery[index + 1:]
        res = await actors.update_one(
            {"_id": oid, "gallery": gallery},
            {"$set": {"gallery": remaining, "gallery_updated_at": int(time.time()),
                      "gallery_revision": uuid.uuid4().hex}},
        )
        return bool(res.matched_count)
    except Exception as e:
        logger.error(f"delete_gallery_image error: {e}")
        return False
