import asyncio
import html as _html
import logging
import re
import zlib
from collections import Counter, defaultdict

from database.metadata import doc_resolution_text
from database.store import FILE_COLLECTIONS, groups
from utils import get_duration_str, get_size
from web.grouping import (
    ambiguous_episode,
    ambiguous_release,
    auto_group_plan,
    duration_seconds,
    episode_identity,
    filename_release_label,
    group_type,
    order_series,
    quality_title_key,
    series_key,
    series_title,
    strip_release_segments,
)
from web.media_urls import file_thumbnail, group_cover

logger = logging.getLogger(__name__)


def _row_in_collection(row, col):
    copies = row.get("copies")
    if col in ("all", "master"):
        return True
    if copies:
        return col in copies
    return row.get("raw_collection") == col


def _build_results_list(all_m, mode):
    results_list = []
    for d in all_m:
        fid = d.get("file_ref") or d.get("_id")
        db_id = d.get("_id")
        source_collection_name = d.get("source_col", "primary")
        seconds = duration_seconds(d)
        detected_res = doc_resolution_text(d)
        display_res, _ = _quality_description(d.get("quality_override"), detected_res, d.get("file_name"))

        tg_thumb = "" if mode == "none" else file_thumbnail(d)

        results_list.append({
            "file_id": db_id,
            "name": d.get("file_name", "Unknown File"),
            "episode_hint": episode_identity(d.get("file_name")),
            "size": get_size(d.get("file_size", 0)),
            "duration": get_duration_str(seconds),
            "duration_seconds": seconds,
            "res": display_res,
            "detected_res": detected_res,
            "quality_override": str(d.get("quality_override") or ""),
            "type": (d.get("file_type") or "document").upper(),
            "source": source_collection_name.capitalize(),
            "raw_collection": source_collection_name,
            "copies": list(d.get("copies") or ()) or [source_collection_name],
            "poster": tg_thumb,
            "tg_thumb": tg_thumb,
            "stream_id": fid,
            "watch": f"/setup_stream?file_id={fid}&mode=watch",
            "download": f"/setup_stream?file_id={fid}&mode=download",
            "caption": d.get("caption", ""),
            "gid": str(d.get("group_id") or ""),
            "group_num": str(d.get("group_id") or ""),
            "group_auto_excluded": bool(d.get("group_auto_excluded")),
        })
    return results_list


_RES_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:(?:240|360|480|540|576|720|1080|1440|2160|4320)\s*[pP]|4[kK]|8[kK]|(?i:fhd|qhd|uhd))(?![A-Za-z0-9])")
_EXT_TAIL_RE = re.compile(
    r"[\s._\-]*(?<![A-Za-z0-9])(?:mp4|mkv|avi|mov|webm|m4v|ts|wmv|flv|mpg|mpeg)\s*$", re.I)
_SEP_RE = re.compile(r"[\s|_\-–.,:;()\[\]{}+~!@#$%^&*=/\\'\"`<>?·•]+")
_DIM_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])(\d{3,4})[x×](\d{3,4})(?![A-Za-z0-9])", re.I)


def _strip_dimensions(name):
    def replace(match):
        w, h = int(match.group(1)), int(match.group(2))
        return " " if 320 <= w <= 7680 and 200 <= h <= 4320 else match.group(0)
    return _DIM_TOKEN_RE.sub(replace, name)


def _group_key(name):
    s = _EXT_TAIL_RE.sub("", str(name or ""))
    s = _strip_dimensions(_RES_TOKEN_RE.sub(" ", s)).lower()
    return _SEP_RE.sub(" ", s).strip()


def _group_title(name):
    s = _EXT_TAIL_RE.sub("", strip_release_segments(name)[0])
    s = _strip_dimensions(_RES_TOKEN_RE.sub(" ", s))
    s = re.sub(r"([|\-–_.])(\s*\1)+", r"\1", s)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"^[\s|\-–_.]+|[\s|\-–_.]+$", "", s)
    return s


def _quality_label(res_text, name=""):
    # Prefer supplied metadata (or an explicit override) to a filename hint.
    value = str(res_text or "")
    m = re.search(r"(?<!\d)(\d{3,5})\s*[x×]\s*(\d{3,5})(?!\d)", value, re.I)
    eh = 0
    if m:
        w, h = int(m.group(1)), int(m.group(2))
        # Use the shorter display axis, allowing for cropped widescreen frames.
        long_edge, short_edge = max(w, h), min(w, h)
        eh = max(short_edge, int(long_edge * 9 / 16))
    else:
        t = _RES_TOKEN_RE.search(value) or _RES_TOKEN_RE.search(str(name or ""))
        if t:
            tok = t.group(0).lower().replace(" ", "")
            eh = {"4k": 2160, "8k": 4320, "uhd": 2160, "fhd": 1080, "qhd": 1440}.get(tok) or int(re.sub(r"\D", "", tok) or 0)
    if not eh:
        return "", 0
    for lim, lab in ((4000, "8K"), (2000, "2160p"), (1300, "1440p"), (1000, "1080p"),
                     (650, "720p"), (450, "480p"), (330, "360p"), (220, "240p")):
        if eh >= lim:
            return lab, eh
    return f"{eh}p", eh


def _quality_description(override, detected, name):
    override = str(override or "").strip()
    if override:
        _, height = _quality_label(override)
        if not height:
            _, height = _quality_label(detected, name)
        return override, height
    return _quality_label(detected, name)


def _shared_release_label(names):
    labels = [filename_release_label(name) for name in names]
    if len(labels) < 2 or not all(labels):
        return ""
    first = " ".join(labels[0].split())
    if all(" ".join(label.split()).casefold() == first.casefold() for label in labels[1:]):
        return first
    return ""


def _automatic_group_name(base, names):
    source = _shared_release_label(names)
    return f"{base} l {source}" if base and source else base


def _display_group_name(group, rows=()):
    base = str((group or {}).get("name") or "")
    if not group or not group.get("auto_created") or group_type(group) != "quality":
        return base
    ids = list(dict.fromkeys(group.get("file_ids") or []))
    snapshots = {item.get("id"): str(item.get("name") or "") for item in (group.get("files") or [])
                 if isinstance(item, dict) and item.get("id")}
    for row in rows:
        fid = _row_id(row)
        if fid in ids:
            snapshots[fid] = _row_name(row)
    if len(ids) < 2 or any(not snapshots.get(fid) for fid in ids):
        return base
    names = [snapshots[fid] for fid in ids]
    # Preserve administrator-edited names; only decorate the original auto name.
    if " ".join(base.split()).casefold() != " ".join(_group_title(names[0]).split()).casefold():
        return base
    return _automatic_group_name(base, names)


def _row_id(row):
    return row.get("file_id") or row.get("_id")


def _row_name(row):
    return str(row.get("name") or row.get("file_name") or "")


def _file_auto_keys(name):
    keys = {_group_key(name), quality_title_key(name)}
    if episode_identity(name):
        keys.add(series_key(name))
    return {key for key in keys if key}


def _stored_auto_keys(group):
    keys = set()
    for value in group.get("auto_keys") or []:
        value = str(value or "")
        if value:
            keys.update((value, quality_title_key(value)))
            if episode_identity(value):
                keys.add(series_key(value))
    if keys:
        for item in group.get("files") or []:
            if isinstance(item, dict):
                keys.update(_file_auto_keys(item.get("name") or ""))
    return {key for key in keys if key}


def _next_episode(group, incoming, members):
    # An unedited auto group of E01 encodes can become the series when E02 arrives.
    if (group_type(group) != "quality" or not group.get("auto_created")
            or group.get("manual_edit") or group.get("excluded") or group.get("episode_labels")
            or group.get("episode_order") or group.get("updated_at") != group.get("created_at")):
        return False
    name = _row_name(incoming)
    key, episode = series_key(name), episode_identity(name)
    ids = group.get("file_ids") or []
    if len(key) < 2 or not episode or len(ids) < 2:
        return False
    names = [_row_name(members.get(fid, {})) for fid in ids]
    previous = episode_identity(names[0])
    return bool(previous and previous != episode and all(
        episode_identity(n) == previous and series_key(n) == key for n in names))


def _join_compatible(group, incoming, members):
    ids = list(dict.fromkeys(group.get("file_ids") or []))
    if not ids or any(fid not in members for fid in ids):
        return False
    name = _row_name(incoming)
    if (ambiguous_episode(name) or ambiguous_release(name)
            or any(ambiguous_episode(_row_name(members[fid])) or ambiguous_release(_row_name(members[fid]))
                   for fid in ids)):
        return False
    episode = episode_identity(name)
    if group_type(group) == "series":
        key = series_key(name) if episode else ""
        return bool(key) and all(episode_identity(_row_name(members[fid]))
                                 and series_key(_row_name(members[fid])) == key for fid in ids)
    if episode and _next_episode(group, incoming, members):
        return True
    key, seconds = quality_title_key(name), duration_seconds(incoming)
    return bool(key and seconds) and all(
        quality_title_key(_row_name(members[fid])) == key
        and duration_seconds(members[fid]) == seconds
        and episode_identity(_row_name(members[fid])) == episode for fid in ids)


async def _manual_map(items, joins=None, blocked=None, strict=False):
    rows = []
    for item in items:
        if isinstance(item, dict):
            row = item
        else:
            row = {"file_id": item[0], "name": item[1]}
        if _row_id(row):
            rows.append(row)
    out = {}
    if not rows:
        return out
    ids = {_row_id(row) for row in rows}
    keys = set().union(*(_file_auto_keys(_row_name(row)) for row in rows))
    def legacy_prefix(key):
        words = key.split()[:12]
        if not words or len(words[0]) < 2:
            return None
        return re.compile("^" + re.escape(words[0]) + r"(?=\s|$)" + "".join(
            r"(?=.*\s" + re.escape(word) + r"(?=\s|$))" for word in words[1:]))
    prefixes = {pattern for key in keys if (pattern := legacy_prefix(key))}
    try:
        cond = [{"file_ids": {"$in": list(ids)}}]
        if keys:
            cond.append({"auto_keys": {"$in": list(keys | prefixes)}})
        found = [g async for g in groups.find({"$or": cond})]
        by_key = defaultdict(list)
        for group in found:
            for key in _stored_auto_keys(group):
                by_key[key].append(group)
            for fid in group.get("file_ids") or []:
                if fid in ids:
                    out[fid] = group
        candidates = [row for row in rows if _row_id(row) not in out]
        if not candidates or not by_key:
            return out
        candidate_keys = set().union(*(_file_auto_keys(_row_name(row)) for row in candidates))
        relevant = {str(group["_id"]): group for key in candidate_keys for group in by_key.get(key, [])}
        if not relevant:
            return out
        member_ids = {fid for group in relevant.values() for fid in (group.get("file_ids") or [])}
        live, exclusions = await _live_group_files(member_ids | {_row_id(row) for row in candidates})
        if blocked is not None:
            blocked.update(exclusions)
        for row in candidates:
            fid = _row_id(row)
            if fid not in live or fid in exclusions or (blocked is not None and fid in blocked):
                continue
            matches, seen = [], set()
            for key in _file_auto_keys(_row_name(live[fid])):
                for group in by_key.get(key, []):
                    gid = str(group["_id"])
                    if gid not in seen:
                        seen.add(gid)
                        matches.append(group)
            if any(fid in (group.get("excluded") or []) for group in matches):
                if blocked is not None:
                    blocked.add(fid)
                continue
            matches.sort(key=lambda group: (group_type(group) != "series", str(group["_id"])))
            for group in matches:
                if _join_compatible(group, live[fid], live):
                    out[fid] = group
                    if joins is not None:
                        joins.append((str(group["_id"]), fid, _row_name(live[fid])))
                    break
    except Exception as e:
        logger.warning(f"manual group lookup failed: {e}")
        if strict:
            raise
    return out


def _episode_meta(group, key):
    return next((dict(m) for m in group.get("episode_meta") or [] if m.get("key") == key), {"key": key})


def _with_episode_meta(group, meta):
    return [m for m in group.get("episode_meta") or [] if m["key"] != meta["key"]] + [meta]


def _episode_cards(group):
    # Telegram photo IDs stay server-side.
    return {m["key"]: {"actors": m.get("actors", []), "caption": m.get("caption", ""),
                       "thumb_fid": m.get("thumb_fid", ""), "custom_thumb": bool(m.get("thumb_url")),
                       "revision": m.get("thumb_revision", "")}
            for m in group.get("episode_meta") or []}


def group_results(results, manual=None, blocked=None):
    manual = manual or {}
    blocked = set(blocked or ())
    rows, seen = [], set()
    for row in results:
        fid = _row_id(row)
        if row.get("group_auto_excluded") and fid:
            blocked.add(fid)
        if fid and fid in seen:
            continue
        if fid:
            seen.add(fid)
        rows.append(row)

    plans = auto_group_plan([row for row in rows if _row_id(row) not in manual], blocked)
    automatic = {}
    for index, plan in enumerate(plans):
        for fid, _ in plan["items"]:
            automatic[fid] = index
    order, buckets = [], {}
    for row in rows:
        fid = _row_id(row)
        if fid in manual:
            key = ("saved", str(manual[fid]["_id"]))
        elif fid in automatic:
            key = ("auto", automatic[fid])
        else:
            order.append(("single", row))
            continue
        if key not in buckets:
            buckets[key] = []
            order.append(("group", key))
        buckets[key].append(row)

    out = []
    for kind, bucket in order:
        if kind == "single":
            out.append(bucket)
            continue
        items = buckets[bucket]
        if len(items) < 2:
            out.extend(dict(item, gid="", group_num="", group_type="") for item in items)
            continue
        mg = manual.get(_row_id(items[0])) if bucket[0] == "saved" else None
        plan = plans[bucket[1]] if not mg else None
        gid = str(mg["_id"]) if mg else ""
        num = (mg.get("num") or gid) if mg else ""
        gtype = group_type(mg) if mg else plan["kind"]
        quality_labels = _quality_labels(mg)
        variants = []
        for it in items:
            override = str(it.get("quality_override") or "")
            detected = it.get("detected_res") or (it.get("res") if not override else "")
            lab, height = _quality_description(override, detected, it.get("name"))
            custom = quality_labels.get(it["file_id"])
            if custom:
                it = dict(it, quality_custom_label=custom, quality_default=lab, res=custom)
                lab = custom
            variants.append((height, dict(it, ql=lab, quality_height=height, gid=gid, group_num=num, group_type=gtype)))
        if gtype == "series":
            vlist = order_series([d for _, d in variants], mg)
        else:
            variants.sort(key=lambda x: x[0])
            vlist = [d for _, d in variants]
            if mg:
                series_info = {d["file_id"]: d for d in order_series(vlist, mg)}
                for item in vlist:
                    info = series_info[item["file_id"]]
                    for field in ("episode_label", "episode_custom_label", "episode_detected_label", "episode_position"):
                        item[field] = info.get(field)

        chips, seen = [], {}
        if gtype == "quality":
            for d in vlist:
                lab = d["ql"] or "Unknown"
                if lab in seen:
                    seen[lab]["count"] += 1
                else:
                    seen[lab] = {"label": lab, "count": 1}
                    chips.append(seen[lab])

        choices = vlist if gtype == "series" else list(reversed(vlist))
        rep = choices[0]
        thumb = next((d.get("tg_thumb") for d in choices if d.get("tg_thumb")), "")
        if mg and thumb:
            if mg.get("thumb_url"):
                thumb = group_cover(mg, custom=True)
            elif mg.get("thumb_fid") and mg.get("thumb_col"):
                thumb = group_cover(mg, custom=False)
        if mg:
            title = _html.escape(_display_group_name(mg, vlist))
            key = "m" + gid
        else:
            name = _row_name(items[0])
            raw_title = (series_title(name) if gtype == "series" else _group_title(name)) or name
            if gtype == "quality":
                raw_title = _automatic_group_name(raw_title, [_row_name(item) for item in vlist])
            title = _html.escape(raw_title)
            identity = (gtype, plan["key"], plan.get("seconds", 0), plan.get("episode", ""))
            key = f"{zlib.crc32(repr(identity).encode('utf-8')):08x}"
        runtimes = [duration_seconds(item) for item in vlist if duration_seconds(item)]
        common_duration = Counter(runtimes).most_common(1)[0][0] if runtimes else 0
        out.append({
            "group": True,
            "group_type": gtype,
            "manual": bool(mg),
            "gid": gid,
            "nkey": "" if mg else plan["key"],
            "num": num,
            "custom_thumb": bool(mg and mg.get("thumb_url")),
            "episode_meta": _episode_cards(mg) if mg and gtype == "series" else {},
            "key": key,
            "title": title,
            "count": len(vlist),
            "episode_count": len({item.get("episode_detected_label") or ("file", item["file_id"])
                                  for item in vlist}) if gtype == "series" else None,
            "type": rep.get("type", "VIDEO"),
            "tg_thumb": thumb,
            "thumb_fid": (mg.get("thumb_fid") or "") if mg else "",
            "actors": list((mg or {}).get("actors") or []),
            "caption": str((mg or {}).get("caption") or ""),
            "duration": get_duration_str(common_duration) if gtype == "quality" else "",
            "size": rep.get("size", ""),
            "source": rep.get("raw_collection", "primary"),
            "sources": [c for c in ("primary", "cloud", "archive")
                        if any(c in (d.get("copies") or [d.get("raw_collection")]) for d in vlist)],
            "chips": chips,
            "variants": vlist,
        })
    return out


async def _live_group_files(ids):
    ids = list(dict.fromkeys(i for i in ids if i))
    rows, runtimes, blocked = {}, defaultdict(set), set()
    async def read_collection(col, batch):
        projection = {"file_name": 1, "duration": 1, "duration_seconds": 1, "group_auto_excluded": 1}
        return [doc async for doc in col.find({"_id": {"$in": batch}}, projection)]

    for start in range(0, len(ids), 1000):
        batch = ids[start:start + 1000]
        # Read the independent collections concurrently, but merge in their
        # original order so filename precedence and conflict handling stay intact.
        pages = await asyncio.gather(*(read_collection(col, batch) for col in FILE_COLLECTIONS.values()))
        for docs in pages:
            for doc in docs:
                fid = doc["_id"]
                rows.setdefault(fid, {"_id": fid, "file_name": str(doc.get("file_name") or "")})
                seconds = duration_seconds(doc)
                if seconds:
                    runtimes[fid].add(seconds)
                if doc.get("group_auto_excluded"):
                    blocked.add(fid)
    for fid, row in rows.items():
        values = runtimes[fid]
        row["duration_seconds"] = next(iter(values)) if len(values) == 1 else 0
        row["duration"] = row["duration_seconds"]
    return rows, blocked


def _quality_labels(group):
    return {entry["id"]: entry["label"] for entry in (group or {}).get("quality_labels") or []
            if isinstance(entry, dict) and entry.get("id") and entry.get("label")}


def apply_group_quality_labels(group, docs):
    for member, label in _quality_labels(group).items():
        if member in docs:
            docs[member] = dict(docs[member], quality_override=label)


def _quality_updates(data, members, group=None):
    # Patch only submitted files so a single episode edit preserves other episodes.
    if "quality_labels" not in data:
        return {}
    entries = data["quality_labels"]
    if not isinstance(entries, list):
        raise ValueError("Quality labels must be a list.")
    allowed, seen = set(members), set()
    labels = _quality_labels(group)
    for entry in entries:
        fid = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(fid, str) or fid not in allowed or fid in seen:
            raise ValueError("Choose distinct files from this group.")
        seen.add(fid)
        label = entry.get("label")
        if not isinstance(label, str) or len(label.strip()) > 32:
            raise ValueError("Quality labels must be at most 32 characters.")
        if label.strip():
            labels[fid] = label.strip()
        else:
            labels.pop(fid, None)
    return {"quality_labels": [{"id": fid, "label": label} for fid, label in labels.items()]}


def _episode_updates(data, members):
    allowed = set(members)
    updates = {}
    if "episode_order" in data:
        order = data["episode_order"]
        if not isinstance(order, list) or any(not isinstance(i, str) or i not in allowed for i in order):
            raise ValueError("Episode order must contain only files in the group.")
        if len(order) != len(set(order)):
            raise ValueError("Episode order contains duplicates.")
        ordered_ids = set(order)
        updates["episode_order"] = order + [i for i in members if i not in ordered_ids]
    if "episode_labels" in data:
        labels = data["episode_labels"]
        if not isinstance(labels, list):
            raise ValueError("Episode labels must be a list.")
        clean, seen = [], set()
        for item in labels:
            if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                    or item["id"] not in allowed or item["id"] in seen):
                raise ValueError("Episode labels must refer to distinct files in the group.")
            label = item.get("label", "")
            if not isinstance(label, str) or len(label.strip()) > 80:
                raise ValueError("Episode labels must be at most 80 characters.")
            seen.add(item["id"])
            if label.strip():
                clean.append({"id": item["id"], "label": label.strip()})
        updates["episode_labels"] = clean
    return updates
