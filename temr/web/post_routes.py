import io, time, html, re, hashlib
from urllib.parse import urlsplit
import asyncio
import aiohttp
from aiohttp import web
from bson.objectid import ObjectId
from pymongo.errors import DuplicateKeyError
from temr.common import temp
from temr.config import MEDIA_STORAGE_CHANNEL
from temr.database.ia_filterdb import posts as posts_col, lookup_file_documents
from temr.web.media_urls import file_thumbnail
from temr.web.web_assets import flash_message, build_page, get_auth, fast_json
from temr.web.post_editor import build_post_editor, post_image_src
from temr.web.catalog_cards import render_catalog_card
from temr.web.search_api import catalog_image
from temr.web.catalog_search import catalog_filter, catalog_page, catalog_form_result
from temr.web.catalog_ui import catalog_controls, catalog_navigation
from temr.web import search_api
from temr.web.grouping import group_type, order_series

post_routes = web.RouteTableDef()


async def fetch_direct_ibb_url(session, url):
    url = url.strip()
    if not url:
        return None
    try:
        parsed = urlsplit(url)
        is_ibb_page = (
            parsed.scheme.lower() == "https"
            and parsed.hostname in ("ibb.co", "www.ibb.co")
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
        )
    except ValueError:
        is_ibb_page = False
    if is_ibb_page:
        try:
            async with session.get(url, timeout=10, allow_redirects=False) as resp:
                if resp.status == 200:
                    html_content = await resp.text()
                    match = re.search(
                        r'<meta property="og:image" content="([^"]+)"', html_content
                    )
                    if match:
                        return match.group(1)
        except Exception:
            pass
    return url


async def convert_all_ibb_links(urls):
    async with aiohttp.ClientSession() as session:
        tasks = [fetch_direct_ibb_url(session, u) for u in urls if u.strip()]
        results = await asyncio.gather(*tasks)
        return [r for r in results if r]


@post_routes.get("/admin/create_post")
async def create_post_page(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.HTTPFound("/dashboard")
    body = build_post_editor(err=req.query.get("err", ""), msg=req.query.get("msg", ""))
    return build_page("Create Post", body, "", "posts", role)


def _post_file_cover(doc, source=None):
    if not doc or doc.get("thumb_url") == "NO_THUMB":
        return ""
    raw = str(doc.get("thumb_url") or "")
    return raw if post_image_src(raw) else file_thumbnail(doc, source)


async def _post_group_snapshot(group):
    """Build the same editable snapshot for single and bulk post creation."""
    gid = str(group["_id"])
    ids = list(dict.fromkeys(str(fid) for fid in (group.get("file_ids") or []) if fid))
    if len(ids) > 1000:
        raise ValueError(
            "This group has more than 1000 files; add files manually instead."
        )
    columns = search_api.FILE_COLLECTIONS
    # Post editors may use source copies absent from the visible Master library.
    sources = {
        name: columns[name]
        for name in sorted(columns, key=lambda name: name != "master")
    }
    docs = await lookup_file_documents(ids, sources)
    search_api.apply_group_quality_labels(group, docs)
    qualities = {fid: search_api._switch_quality(doc) for fid, doc in docs.items()}
    live = [
        {"file_id": fid, "name": str(docs[fid].get("file_name") or "Untitled file")}
        for fid in ids
        if fid in docs
    ]
    kind = group_type(group)
    if kind == "series":
        live = order_series(live, group)
    else:
        live.sort(
            key=lambda row: (qualities[row["file_id"]][0], row["name"].casefold())
        )
    files = []
    for row in live:
        _, quality = qualities[row["file_id"]]
        heading = (
            (row.get("episode_label") or row["name"])
            if kind == "series"
            else "Download Links"
        )
        files.append(
            {
                "file_id": row["file_id"],
                "name": row["name"],
                "heading": heading,
                "label": quality or ("Play" if kind == "series" else row["name"]),
            }
        )
    cover = str(group.get("thumb_url") or "")
    if not post_image_src(cover):
        cover = ""
        selected_fid, selected_col = group.get("thumb_fid"), group.get("thumb_col")
        if selected_fid in docs and selected_col in columns:
            # Respect the selected collection: its poster can differ from Master.
            selected_doc = docs[selected_fid]
            if selected_doc["source_col"] != selected_col:
                selected_doc = await columns[selected_col].find_one(
                    {"_id": selected_fid}, {"thumb_url": 1, "thumb_revision": 1}
                )
            cover = _post_file_cover(selected_doc, selected_col)
        if not cover and live:
            # Match the dashboard's representative: first series item or
            # highest-quality version. The thumbnail endpoint can warm it later.
            if kind == "series":
                choices = live
            else:
                known = [row for row in live if qualities[row["file_id"]][0] < 10**9]
                unknown = [row for row in live if qualities[row["file_id"]][0] >= 10**9]
                choices = list(reversed(known)) + unknown
            for row in choices:
                cover = _post_file_cover(docs[row["file_id"]])
                if cover:
                    break
    return {
        "group": {
            "id": gid,
            "name": search_api._display_group_name(group, docs.values()),
            "type": kind,
            "cover": cover,
        },
        "videos": files,
        "missing": len(ids) - len(docs),
    }


@post_routes.get("/api/post/group")
async def api_post_group(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.json_response({"error": "Admin only."}, status=403, dumps=fast_json)
    gid = str(req.query.get("id") or "").strip().lstrip("#")
    if not re.fullmatch(r"[0-9]{1,64}", gid):
        return web.json_response(
            {"error": "Invalid group number."}, status=400, dumps=fast_json
        )
    try:
        group = await search_api.groups.find_one({"_id": gid})
        if not group:
            return web.json_response(
                {"error": "Group not found. Search again."}, status=404, dumps=fast_json
            )
        data = await _post_group_snapshot(group)
        return web.json_response(
            data, dumps=fast_json, headers={"Cache-Control": "no-store"}
        )
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400, dumps=fast_json)
    except Exception:
        search_api.logger.exception("Could not prepare post group")
        return web.json_response(
            {"error": "Could not load the group. Please retry."},
            status=503,
            dumps=fast_json,
        )


BULK_POST_PAGE_SIZE = 50
BULK_POST_LIMIT = 25
POST_CATEGORIES = {"Movies", "Web Series", "App Video", "Porn"}


def _group_post_id(gid):
    # The Mongo _id unique index makes simultaneous attempts and retries safe,
    # without depending on a separately-created index or a process-local lock.
    return ObjectId(hashlib.sha256(("group-post-v1:" + gid).encode()).digest()[:12])


@post_routes.get("/admin/bulk_posts")
async def bulk_posts_page(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.HTTPFound("/dashboard")
    from temr.web.bulk_post_editor import build_bulk_post_editor

    return build_page("Group posts", build_bulk_post_editor(), "", "posts", role)


@post_routes.get("/api/post/bulk/groups")
async def api_bulk_post_groups(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.json_response({"error": "Admin only."}, status=403, dumps=fast_json)
    after = str(req.query.get("after") or "")
    if after and not re.fullmatch(r"[0-9]{1,64}", after):
        return web.json_response(
            {"error": "Invalid cursor."}, status=400, dumps=fast_json
        )
    try:
        flt = {"_id": {"$gt": after}} if after else {}
        groups = (
            await search_api.groups.find(flt)
            .sort("_id", 1)
            .limit(BULK_POST_PAGE_SIZE + 1)
            .to_list(length=BULK_POST_PAGE_SIZE + 1)
        )
        page = groups[:BULK_POST_PAGE_SIZE]
        ids = [_group_post_id(str(group["_id"])) for group in page]
        existing = {
            p["_id"]: p
            async for p in posts_col.find({"_id": {"$in": ids}}, {"source_group_id": 1})
        }
        rows = []
        for group in page:
            gid = str(group["_id"])
            prior = existing.get(_group_post_id(gid))
            rows.append(
                {
                    "id": gid,
                    "name": search_api._display_group_name(group),
                    "type": group_type(group),
                    "count": len(set(group.get("file_ids") or [])),
                    "signature": search_api._group_preview_signature(group),
                    "published": bool(prior and prior.get("source_group_id") == gid),
                    "conflict": bool(prior and prior.get("source_group_id") != gid),
                }
            )
        return web.json_response(
            {
                "groups": rows,
                "next": str(page[-1]["_id"])
                if len(groups) > BULK_POST_PAGE_SIZE and page
                else "",
            },
            dumps=fast_json,
            headers={"Cache-Control": "no-store"},
        )
    except Exception:
        search_api.logger.exception("Could not list groups for bulk posts")
        return web.json_response(
            {"error": "Could not load groups. Please retry."},
            status=503,
            dumps=fast_json,
        )


@post_routes.post("/api/post/bulk/publish")
async def api_bulk_post_publish(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.json_response({"error": "Admin only."}, status=403, dumps=fast_json)
    try:
        data = await req.json()
        items = data.get("groups") if isinstance(data, dict) else None
        if not isinstance(items, list) or not 1 <= len(items) <= BULK_POST_LIMIT:
            raise ValueError("Select 1 to 25 groups per request.")
        seen = set()
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Invalid group details.")
            gid, title, signature = (item.get(k) for k in ("id", "title", "signature"))
            category, description = (
                item.get("category", ""),
                item.get("description", ""),
            )
            if (
                not isinstance(gid, str)
                or not re.fullmatch(r"[0-9]{1,64}", gid)
                or gid in seen
            ):
                raise ValueError("Invalid or duplicate group number.")
            if not isinstance(title, str) or not title.strip() or len(title) > 250:
                raise ValueError("Every group needs a title (up to 250 characters).")
            if not isinstance(category, str) or (
                category and category not in POST_CATEGORIES
            ):
                raise ValueError("Invalid category.")
            if not isinstance(description, str) or len(description) > 4000:
                raise ValueError("Invalid description.")
            if not isinstance(signature, str) or not re.fullmatch(
                r"[0-9a-f]{64}", signature
            ):
                raise ValueError(
                    "Group review expired. Reload and review the group again."
                )
            seen.add(gid)
    except (ValueError, TypeError):
        return web.json_response(
            {"error": "Invalid selection. Check the selected groups and titles."},
            status=400,
            dumps=fast_json,
        )
    except Exception:
        return web.json_response(
            {"error": "Invalid request."}, status=400, dumps=fast_json
        )

    async def publish_one(item):
        gid = item["id"]
        oid = _group_post_id(gid)
        try:
            prior = await posts_col.find_one({"_id": oid}, {"source_group_id": 1})
            if prior:
                if prior.get("source_group_id") != gid:
                    raise ValueError("Post ID conflict. Create this post manually.")
                return {"id": gid, "status": "exists", "post_id": str(oid)}
            group = await search_api.groups.find_one({"_id": gid})
            if (
                not group
                or search_api._group_preview_signature(group) != item["signature"]
            ):
                raise ValueError(
                    "Group changed or was deleted. Reload and review it again."
                )
            snapshot = await _post_group_snapshot(group)
            if snapshot["missing"] or not snapshot["videos"]:
                raise ValueError(
                    "Group has missing files or no available videos. Review it manually."
                )
            # Re-read before writing so a group edited during file lookup is not silently used.
            fresh = await search_api.groups.find_one({"_id": gid})
            if (
                not fresh
                or search_api._group_preview_signature(fresh) != item["signature"]
            ):
                raise ValueError(
                    "Group changed while loading. Reload and review it again."
                )
            post_data = {
                "_id": oid,
                "source_group_id": gid,
                "title": item["title"].strip(),
                "description": item.get("description", "").strip(),
                "category": item.get("category", ""),
                "cover_image": snapshot["group"]["cover"],
                "screenshots": [],
                "tags": [],
                "videos": [
                    {
                        "file_id": v["file_id"],
                        "heading": v["heading"],
                        "custom_name": v["label"],
                    }
                    for v in snapshot["videos"]
                ],
                "created_at": int(time.time()),
            }
            try:
                await posts_col.insert_one(post_data)
            except DuplicateKeyError:
                prior = await posts_col.find_one({"_id": oid}, {"source_group_id": 1})
                if not prior or prior.get("source_group_id") != gid:
                    raise ValueError("Post ID conflict. Create this post manually.")
                return {"id": gid, "status": "exists", "post_id": str(oid)}
            else:
                return {"id": gid, "status": "created", "post_id": str(oid)}
        except ValueError as exc:
            return {"id": gid, "status": "error", "error": str(exc)}
        except Exception:
            search_api.logger.exception("Could not create post for group %s", gid)
            return {
                "id": gid,
                "status": "error",
                "error": "Could not create post. Retry this group.",
            }

    # Preserve review order and keep the pool available for interactive requests.
    results = []
    for start in range(0, len(items), 3):
        batch = items[start : start + 3]
        results.extend(await asyncio.gather(*(publish_one(item) for item in batch)))
    return web.json_response(
        {"results": results}, dumps=fast_json, headers={"Cache-Control": "no-store"}
    )


@post_routes.get("/admin/edit_post/{id}")
async def edit_post_page(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.HTTPFound("/dashboard")
    post_id = req.match_info["id"]
    try:
        post = await posts_col.find_one({"_id": ObjectId(post_id)})
    except Exception:
        return web.HTTPFound("/posts?err=Invalid+post+ID")
    if not post:
        return web.HTTPFound("/posts?err=Post+not+found")
    body = build_post_editor(
        post, post_id, req.query.get("err", ""), req.query.get("msg", "")
    )
    return build_page("Edit Post", body, "", "posts", role)


class PostUploadError(Exception):
    pass


async def process_multipart_post(req, action="publish"):
    reader = await req.multipart()
    post_data = {
        "title": "",
        "description": "",
        "cover_image": "",
        "category": "Movies",
        "screenshots": [],
        "videos": [],
        "tags": [],
    }
    if action == "publish":
        post_data["created_at"] = int(time.time())

    screenshot_urls_raw = ""
    cover, screenshots = None, []
    uploaded_screenshots = []
    temp_v_ids, temp_v_headings, temp_v_names = [], [], []
    post_id = None

    while True:
        part = await reader.next()
        if part is None:
            break
        p_name = part.name

        if p_name == "post_id":
            post_id = (await part.read()).decode().strip()
        elif p_name == "title":
            post_data["title"] = (await part.read()).decode().strip()
        elif p_name == "description":
            post_data["description"] = (await part.read()).decode().strip()
        elif p_name == "category":
            post_data["category"] = (await part.read()).decode().strip()
        elif p_name == "tags":
            post_data["tags"] = [
                t.strip()
                for t in (await part.read()).decode().strip().split(",")
                if t.strip()
            ]

        elif p_name == "video_id":
            temp_v_ids.append((await part.read()).decode().strip())
        elif p_name == "video_heading":
            temp_v_headings.append((await part.read()).decode().strip())
        elif p_name == "video_name":
            temp_v_names.append((await part.read()).decode().strip())

        elif p_name == "cover_url":
            url = (await part.read()).decode().strip()
            if url:
                post_data["cover_image"] = url
        elif p_name == "cover_file" and part.filename:
            img_bytes = await part.read()
            if not img_bytes:
                raise ValueError("The selected cover image is empty.")
            cover = img_bytes
        elif p_name == "screenshot_urls":
            screenshot_urls_raw = (await part.read()).decode().strip()
        elif p_name == "screenshot_files" and part.filename:
            img_bytes = await part.read()
            if not img_bytes:
                raise ValueError("A selected screenshot is empty.")
            screenshots.append(img_bytes)

    old_post = None
    if action == "update":
        if not ObjectId.is_valid(post_id):
            raise ValueError("Invalid post ID.")
        old_post = await posts_col.find_one({"_id": ObjectId(post_id)})
        if not old_post:
            raise LookupError("Post not found.")
    group_post = (old_post or {}).get("source_group_id")
    if post_data["category"] not in POST_CATEGORIES and not (
        group_post and not post_data["category"]
    ):
        raise ValueError("Invalid post category.")
    if not post_data["title"] or (not group_post and not post_data["description"]):
        raise ValueError("Title and description are required.")
    if not (len(temp_v_ids) == len(temp_v_headings) == len(temp_v_names)):
        raise ValueError("A selected video is incomplete. Check its episode and label.")
    for vid, vheading, vname in zip(temp_v_ids, temp_v_headings, temp_v_names):
        if not vid or not vname:
            raise ValueError("Each selected video needs a file and button label.")
        post_data["videos"].append(
            {
                "file_id": vid,
                "heading": vheading or "Download Links",
                "custom_name": vname,
            }
        )

    if cover:
        img_bytes = cover
        with io.BytesIO(img_bytes) as img_buf:
            img_buf.name = "cover.jpg"
            msg = await temp.BOT.send_photo(
                chat_id=MEDIA_STORAGE_CHANNEL, photo=img_buf
            )
        if not msg or not msg.photo:
            raise PostUploadError("Cover image upload failed. Please retry.")
        tg_id = (
            msg.photo.sizes[-1].file_id
            if hasattr(msg.photo, "sizes") and msg.photo.sizes
            else msg.photo.file_id
        )
        post_data["cover_image"] = f"TG_ID:{tg_id}"
    for img_bytes in screenshots:
        with io.BytesIO(img_bytes) as img_buf:
            img_buf.name = f"ss_{int(time.time())}.jpg"
            msg = await temp.BOT.send_photo(
                chat_id=MEDIA_STORAGE_CHANNEL, photo=img_buf
            )
        if not msg or not msg.photo:
            raise PostUploadError("Screenshot upload failed. Please retry.")
        tg_id = (
            msg.photo.sizes[-1].file_id
            if hasattr(msg.photo, "sizes") and msg.photo.sizes
            else msg.photo.file_id
        )
        uploaded_screenshots.append(f"TG_ID:{tg_id}")
    tasks = []
    if post_data["cover_image"] and "ibb.co" in post_data["cover_image"]:
        tasks.append(convert_all_ibb_links([post_data["cover_image"]]))

    raw_urls = []
    if screenshot_urls_raw:
        raw_urls = [u.strip() for u in screenshot_urls_raw.split("\n") if u.strip()]
        tasks.append(convert_all_ibb_links(raw_urls))

    if tasks:
        all_results = await asyncio.gather(*tasks)
        if len(tasks) == 1 and screenshot_urls_raw:
            post_data["screenshots"].extend(all_results[0])
        elif len(tasks) == 2:
            if all_results[0]:
                post_data["cover_image"] = all_results[0][0]
            post_data["screenshots"].extend(all_results[1])
        elif len(tasks) == 1 and not screenshot_urls_raw:
            if all_results[0]:
                post_data["cover_image"] = all_results[0][0]

    post_data["screenshots"].extend(uploaded_screenshots)
    return post_data, post_id, old_post


@post_routes.post("/api/post/publish")
async def api_publish_post(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.json_response({"error": "Unauthorized"}, status=403, dumps=fast_json)
    try:
        post_data, _, _ = await process_multipart_post(req, "publish")
        await posts_col.insert_one(post_data)
        return catalog_form_result(req, "/posts?msg=Post+published+successfully!")
    except PostUploadError as e:
        return catalog_form_result(req, "/posts", str(e), 500)
    except ValueError as e:
        return catalog_form_result(req, "/admin/create_post", str(e))
    except LookupError:
        return catalog_form_result(req, "/admin/create_post", "Post not found.", 404)
    except Exception:
        return catalog_form_result(
            req, "/admin/create_post", "Could not publish the post.", 500
        )


@post_routes.post("/api/post/update")
async def api_update_post(req):
    role, _ = await get_auth(req)
    if role != "admin":
        if "application/json" in req.headers.get("Accept", ""):
            return catalog_form_result(req, "/dashboard", "Unauthorized", 403)
        return web.HTTPFound("/dashboard")
    try:
        post_data, post_id, old_post = await process_multipart_post(req, "update")
        oid = ObjectId(post_id)
        if not post_data.get("cover_image") and old_post.get("cover_image"):
            post_data["cover_image"] = old_post["cover_image"]
        result = await posts_col.update_one({"_id": oid}, {"$set": post_data})
        if not result.matched_count:
            return catalog_form_result(req, "/posts", "Post not found.", 404)
        return catalog_form_result(
            req, f"/post/{post_id}?msg=Post+updated+successfully!"
        )
    except PostUploadError as e:
        return catalog_form_result(req, "/posts", str(e), 500)
    except ValueError as e:
        return catalog_form_result(req, "/posts", str(e))
    except LookupError:
        return catalog_form_result(req, "/posts", "Post not found.", 404)
    except Exception:
        return catalog_form_result(req, "/posts", "Could not update the post.", 500)


@post_routes.post("/api/post/delete")
async def api_delete_post(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.json_response({"success": False}, status=403)
    try:
        data = await req.json()
    except ValueError:
        data = None
    pid = data.get("post_id") if isinstance(data, dict) else None
    if not isinstance(pid, str) or not ObjectId.is_valid(pid):
        return web.json_response({"success": False}, status=400)
    result = await posts_col.delete_one({"_id": ObjectId(pid)})
    if not result.deleted_count:
        return web.json_response({"success": False}, status=404)
    return web.json_response({"success": True})


@post_routes.get("/api/post/photo")
async def get_post_photo(req):
    role, _ = await get_auth(req)
    if role != "admin":
        return web.Response(status=403, headers={"Cache-Control": "no-store"})
    tg_id = req.query.get("id")
    if not tg_id:
        return web.Response(status=400)
    try:
        body_bytes = await catalog_image(tg_id)
        if not body_bytes:
            return web.Response(status=404)
        return web.Response(
            body=body_bytes,
            content_type="image/jpeg",
            headers={"Cache-Control": "private, no-store"},
        )
    except:
        return web.Response(status=500)


@post_routes.get("/posts")
async def posts_directory_page(req):
    role, tg_id = await get_auth(req)
    if not role:
        return web.HTTPFound("/login")

    all_posts, has_next_init = await catalog_page(posts_col, {}, kind="post")

    categories = [
        ("All", "All"),
        ("Movies", "🎬 Movies"),
        ("Web Series", "📺 Web Series"),
        ("App Video", "📱 App Video"),
        ("Porn", "🔞 Porn"),
        ("Uncategorized", "Uncategorized"),
    ]
    if role == "admin":
        categories.append(("__needs_details", "Needs details"))
    search_ui = catalog_controls(
        "post", categories, "Search movies, series, posts...", role == "admin"
    )

    post_items = "".join(render_catalog_card(p, "post") for p in all_posts)

    empty_grid = '<div style="grid-column:1/-1;text-align:center;padding:60px 20px;color:var(--muted);">No posts found.</div>'
    initial_grid = f'<div id="post_grid_container" class="dir-grid"></div><template id="postInitial">{post_items or empty_grid}</template>'

    js_logic = catalog_navigation("post", has_next_init)

    return build_page(
        "Posts Catalog",
        flash_message(req)
        + f'<div class="list-page">{search_ui}{initial_grid}{js_logic}</div>',
        "",
        "posts",
        role,
    )


@post_routes.get("/api/posts/search")
async def api_posts_search(req):
    role, tg_id = await get_auth(req)
    if not role:
        return web.json_response(
            {"error": "Access denied."}, status=403, dumps=fast_json
        )
    q = req.query.get("q", "").strip()
    category = req.query.get("category", "All").strip()

    offset = req.query.get("offset", 0)

    query = catalog_filter(q, category, kind="post", admin=role == "admin")
    try:
        docs, has_next = await catalog_page(posts_col, query, offset, kind="post")
    except Exception:
        return web.json_response(
            {"error": "Post search temporarily unavailable."},
            status=503,
            dumps=fast_json,
        )

    if not docs:
        return web.json_response(
            {
                "html": '<div style="grid-column:1/-1; text-align:center; color:var(--muted); padding:40px;">No posts matching your search.</div>',
                "has_next": False,
            },
            dumps=fast_json,
        )

    html_out = "".join(render_catalog_card(p, "post") for p in docs)

    return web.json_response({"html": html_out, "has_next": has_next}, dumps=fast_json)


@post_routes.get("/post/{id}")
async def single_post_display(req):
    role, tg_id = await get_auth(req)
    if not role:
        return web.HTTPFound("/login")

    try:
        post = await posts_col.find_one({"_id": ObjectId(req.match_info["id"])})
        if not post:
            return web.Response(text="Post Not Found", status=404)
    except:
        return web.Response(text="Invalid ID", status=400)

    cover = post.get("cover_image", "")
    image_url = post_image_src(cover)
    img_src = html.escape(image_url, quote=True)

    title = html.escape(post.get("title") or "Untitled")
    description = html.escape((post.get("description") or "").strip())
    cat = html.escape(post.get("category") or "")
    category = f'<span class="post-category">{cat}</span>' if cat else ""
    tags = "".join(f"<span>#{html.escape(t)}</span>" for t in post.get("tags", []) if t)
    poster = (
        f'''<div class="post-art">
        <img src="{img_src}" alt="{title}" fetchpriority="high" decoding="async"
             onload="if(this.naturalWidth/this.naturalHeight&lt;1.48){{this.classList.add('portrait');this.parentElement.style.backgroundImage='url('+JSON.stringify(this.src)+')'}}"
             onerror="this.parentElement.hidden=true">
    </div>'''
        if img_src
        else ""
    )

    video_buttons = ""
    videos = post.get("videos", [])
    if not videos:
        video_buttons = '<div style="margin-top:16px;color:var(--muted);font-size:14px;">No media attached.</div>'
    else:
        grouped_vids = {}
        for v in videos:
            h = v.get("heading", "Download Links")
            if h not in grouped_vids:
                grouped_vids[h] = []
            grouped_vids[h].append(v)

        for heading, v_list in grouped_vids.items():
            video_buttons += f'<section class="post-links"><h2>{html.escape(heading)}</h2><div class="post-actions">'
            for v in v_list:
                vid_id = html.escape(str(v.get("file_id") or ""), quote=True)
                v_name = html.escape(v.get("custom_name", "Play"))
                player_title = html.escape(
                    f"{heading} · {v.get('custom_name', 'Play')}", quote=True
                )
                video_buttons += f'<button type="button" class="ep-btn" data-fid="{vid_id}" data-title="{player_title}" onclick="openInlinePlayer(this.dataset.fid,this.dataset.title)">{v_name}</button>'

            video_buttons += "</div></section>"

    shots = []
    for ss in post.get("screenshots", []):
        src = html.escape(post_image_src(ss), quote=True)
        if src:
            shots.append(
                f'<a href="{src}" target="_blank" rel="noopener"><img loading="lazy" decoding="async" src="{src}" alt="Screenshot {len(shots) + 1}"></a>'
            )
    gallery_section = (
        f'<section><h2>Screenshots</h2><div class="post-shots">{"".join(shots)}</div></section>'
        if shots
        else ""
    )

    admin_actions = (
        f'''
        <a href="/admin/edit_post/{post["_id"]}" aria-label="Edit post" title="Edit post">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 5l5 5M4 20l5-1L21 7a2 2 0 0 0 0-3l-1-1a2 2 0 0 0-3 0L5 15z"/></svg>
        </a>
        <button type="button" aria-label="Delete post" title="Delete post" data-id="{post["_id"]}" onclick="deletePost(this)">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18M9 6V3h6v3M5 6l1 14q0 1 1 1h10q1 0 1-1l1-14M10 10v7m4-7v7"/></svg>
        </button>
        <script>
        async function deletePost(button){{
            if(button.disabled||!await appConfirm('Delete post', 'Delete this post? This cannot be undone.'))return;
            button.disabled=true;
            try{{
                const response=await fetch('/api/post/delete',{{method:'POST',
                    headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{post_id:button.dataset.id}})}});
                if(!response.ok||!(await response.json()).success)throw Error();
                location.replace('/posts');
            }}catch(error){{
                button.disabled=false;
                showToast('Could not delete this post. Please try again.','error');
            }}
        }}
        </script>
    '''
        if role == "admin"
        else ""
    )

    page_body = f"""
    <style>
    .post-page{{max-width:1100px;margin:auto;padding:8px clamp(12px,3vw,24px) 60px;color:var(--text);overflow-wrap:anywhere}}
    .post-tools{{display:flex;align-items:center;gap:8px;margin:0 0 8px}}
    .post-tools :is(a,button){{display:grid;place-items:center;width:44px;height:44px;background:transparent;color:var(--text);border:none;border-radius:50%;cursor:pointer;touch-action:manipulation}}
    .post-tools a:first-child{{margin-right:auto}}
    .post-tools svg{{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}}
    .post-tools a:first-child svg{{width:25px;height:25px}}
    .post-tools button{{color:var(--accent)}}
    .post-tools :is(a,button):is(:hover,:focus-visible,:active){{background:var(--bg3)}}
    .post-tools button:disabled{{opacity:.45;cursor:wait}}
    .post-hero{{position:relative;overflow:hidden;border-radius:18px;background:var(--card);box-shadow:0 5px 20px #0001;outline:1px solid var(--border)}}
    .post-art{{width:100%;aspect-ratio:16/9;position:relative;overflow:hidden;background:var(--bg3) center/cover}}
    .post-art:has(.portrait):before{{content:"";position:absolute;inset:-24px;background:inherit;filter:blur(18px) brightness(.62)}}
    .post-art img{{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}}
    .post-art img.portrait{{object-fit:contain}}
    .post-info{{min-width:0;align-self:center;padding:clamp(16px,3vw,30px)}}
    .post-category{{font-size:11px;letter-spacing:.09em;text-transform:uppercase;font-weight:800;display:inline-flex;align-items:center;gap:7px;margin-bottom:7px}}
    .post-category:before,.post-page h2:before{{content:"";display:block;flex:none;background:var(--accent);border-radius:4px;width:4px;height:1em}}
    .post-info h1{{font-size:clamp(23px,3vw,36px);line-height:1.15;letter-spacing:-.035em;text-wrap:balance;margin:0}}
    .post-tags{{display:flex;flex-wrap:wrap;gap:6px;margin-top:12px}}
    .post-tags span{{border-radius:20px;background:var(--bg3);padding:5px 10px;font-size:12px;max-width:100%}}
    .post-info p{{margin-top:12px;white-space:pre-line;font-size:15px;line-height:1.6;color:var(--muted)}}
    .post-info :is(p,.post-tags):empty{{display:none}}
    .post-page section{{margin-top:22px}}
    .post-page h2{{display:flex;align-items:center;gap:9px;font-size:18px;line-height:1.35;margin:0 0 12px}}
    .post-actions,.post-shots{{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(min(100%,135px),1fr))}}
    .post-actions .ep-btn{{font:inherit;font-weight:700;font-size:14px;min-height:44px;cursor:pointer;background:var(--bg2);color:var(--text);border-radius:10px;border:1px solid var(--border);padding:11px 14px;text-decoration:none;overflow-wrap:anywhere}}
    .post-actions .ep-btn:before{{content:"";display:inline-block;border-left:9px solid currentColor;border-block:6px solid transparent;margin-right:8px;vertical-align:-1px}}
    .post-actions .ep-btn:first-child,.post-actions .ep-btn:hover{{background:var(--accent);color:white;border-color:var(--accent)}}
    .post-actions .ep-btn:only-child{{max-width:360px}}
    .post-shots{{grid-template-columns:repeat(auto-fit,minmax(min(100%,225px),1fr))}}
    .post-shots img{{display:block;width:100%;aspect-ratio:16/9;object-fit:cover;border-radius:12px}}
    @media(min-width:820px){{.post-hero:has(.post-art:not([hidden])){{display:grid;grid-template-columns:58% 1fr;align-items:center}}}}
    </style>
    <main class="post-page">
        <nav class="post-tools" aria-label="Post actions">
            <a href="/posts" aria-label="Back to posts" title="Back to posts" onclick="return backToPosts(event)">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 12H4m7-7-7 7 7 7"/></svg>
            </a>
            {admin_actions}
        </nav>
        <script>
        function backToPosts(event){{
            if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey||event.button!==0)return true;
            // Prefer the actual previous entry. Direct links always have a real href.
            const nav=window.navigation;
            const previous=nav?.entries?.()[nav.currentEntry.index-1];
            const url=nav ? previous?.url : document.referrer;
            if(url && history.length>1){{
                const from=new URL(url);
                if(from.origin===location.origin && from.pathname==='/posts'){{
                    history.back();
                    return false;
                }}
            }}
            return true;
        }}
        </script>
        <article class="post-hero">
            {poster}
            <div class="post-info">
                {category}
                <h1>{title}</h1>
                <div class="post-tags">{tags}</div>
                <p>{description}</p>
            </div>
        </article>
        {video_buttons}
        {gallery_section}
    </main>
    """
    return build_page(
        f"{post.get('title', 'Post')} - Catalog",
        flash_message(req) + page_body,
        "",
        "posts",
        role,
        preload_image=image_url,
    )
