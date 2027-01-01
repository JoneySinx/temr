"""Use the same cache revision for a file on every library surface."""

import zlib
from urllib.parse import quote


def thumbnail_version(doc):
    raw = str(doc.get("thumb_url") or "")
    return str(
        doc.get("thumb_revision")
        or (
            f"{zlib.crc32(raw.encode('utf-8')):08x}"
            if raw.startswith("TG_ID:")
            else "0"
        )
    )


def thumbnail_url(fid, source, version):
    return (
        f"/api/thumb?file_id={quote(str(fid), safe='')}"
        f"&col={quote(str(source), safe='')}&v={quote(str(version), safe='')}"
    )


def file_thumbnail(doc, source=None):
    return thumbnail_url(
        doc["_id"], source or doc.get("source_col") or "primary", thumbnail_version(doc)
    )


def group_cover(group, *, custom):
    revision = group.get("thumb_revision") or group.get("updated_at") or 0
    if custom:
        return (
            f"/api/group/thumb?gid={quote(str(group['_id']), safe='')}"
            f"&v={quote(str(revision), safe='')}"
        )
    return thumbnail_url(group["thumb_fid"], group["thumb_col"], revision)
