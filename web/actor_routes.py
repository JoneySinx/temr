import html
import io
import re
import time
import uuid
from urllib.parse import quote, urlsplit

from aiohttp import web
from bson.objectid import ObjectId

from database.files import delete_actor_profile, delete_gallery_image_by_index
from database.store import actors
from info import MAX_WEB_RESULTS, MEDIA_STORAGE_CHANNEL
from utils import temp
from web.assets import tag
from web.catalog_search import catalog_form_result
from web.catalog_ui import directory
from web.controls import media_panel
from web.http import api_error, fast_json, fast_json_response, read_object
from web.identity import require_session
from web.search import actor_search_page, grouped_response, search_response
from web.search_cache import _invalidate_search_caches
from web.thumbnails import catalog_image
from web.ui import DEFAULT_MEDIA_MODE, build_page, flash_message, render_category_picker

routes = web.RouteTableDef()

@routes.get('/actors')
@routes.get('/api/directory/search')
async def actors_directory_page(req):
    return await directory(req, actors, 'actor')


def _clean_link(v):
    if not isinstance(v, str):
        return ""
    v = v.strip()
    if not v or len(v) > 8192 or "\\" in v or re.search(r"[\s\x00-\x1f\x7f]", v):
        return ""
    if not re.match(r"^https?://", v, re.I):
        if re.match(r"^[a-z][a-z0-9+.\-]*:", v, re.I) and not re.match(r"^[^/:]+:\d+(?:[/?#]|$)", v):
            return ""
        v = "https://" + v
    try:
        parsed = urlsplit(v)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            return ""
        _ = parsed.port
    except ValueError:
        return ""
    return v


_LEGACY_LINK_LABELS = {"instagram": "Instagram", "youtube": "YouTube", "twitter": "Twitter / X"}


def _profile_links(actor):
    saved = actor.get("profile_links")
    if isinstance(saved, list):
        candidates = saved
    else:
        legacy = actor.get("social_links") or {}
        candidates = [{"label": _LEGACY_LINK_LABELS.get(str(k).lower(), str(k)), "url": v}
                      for k, v in legacy.items()] if isinstance(legacy, dict) else []
    result = []
    for item in candidates:
        if not isinstance(item, dict):
            continue
        url = _clean_link(item.get("url"))
        if url:
            label = str(item.get("label") or "").strip() or urlsplit(url).hostname
            result.append({"label": label, "url": url})
    return result


def _parse_profile_links(labels, urls):
    if len(labels) != len(urls):
        raise ValueError("Each link must have a matching name and URL.")
    links = []
    for label, raw in zip(labels, urls):
        if not isinstance(label, str) or not isinstance(raw, str):
            raise ValueError("Invalid link fields.")
        label, raw = label.strip(), raw.strip()
        if not label and not raw:
            continue
        if len(label) > 200:
            raise ValueError("Link names must be at most 200 characters.")
        url = _clean_link(raw)
        if not url:
            raise ValueError("Enter a valid http or https URL for each link.")
        links.append({"label": label or urlsplit(url).hostname, "url": url})
    return links


ACTOR_FORM_CSS = tag("actor-form.css")

PROFILE_FORM_JS = tag("actor-form.js")


def actor_form_fields(name="", category="actor", bio="", tags="", links=None):
    links = links or []
    esc = lambda value: html.escape(str(value or ""), quote=True)

    def link_row(link):
        return (
            '<div class="profile-link-row"><label class="profile-field">Name <span>(optional)</span>'
            f'<input class="em-input" name="link_label" maxlength="200" value="{esc(link.get("label"))}" placeholder="Website, Instagram, shop…"></label>'
            '<label class="profile-field">URL'
            f'<input class="em-input" name="link_url" inputmode="url" value="{esc(link.get("url"))}" placeholder="https://example.com"></label>'
            '<button class="profile-link-remove" type="button" data-link-remove>Remove</button></div>'
        )

    link_rows = ''.join(link_row(link) for link in links)
    category_field = render_category_picker(
        [("actor", "🎭 Actor"), ("app", "📱 App"), ("website", "🌐 Website")],
        category or "actor",
        field_class="profile-field",
    )
    return (
        '<section class="profile-section"><div class="profile-section-head"><span><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21a8 7 0 0 1 16 0"/></svg></span><h2>Profile details</h2></div>'
        '<div class="profile-fields">'
        f'<label class="profile-field">Display name<input type="text" name="name" value="{esc(name)}" placeholder="Name of actor, app or website" class="em-input" required></label>'
        + category_field +
        f'<label class="profile-field full">Biography<textarea name="bio" placeholder="Add a short introduction..." class="em-input" required>{esc(bio)}</textarea></label>'
        f'<label class="profile-field full">Search tags<input type="text" name="tags" value="{esc(tags)}" placeholder="e.g. Actor name, Alias, Genre" class="em-input"><small>Separate tags with commas to help match linked videos.</small></label>'
        '</div></section>'
        '<section class="profile-section"><div class="profile-section-head"><span><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="M9 15l6-6M7 11l-2 2a4.25 4.25 0 0 0 6 6l2-2M11 7l2-2a4.25 4.25 0 0 1 6 6l-2 2"/></svg></span><h2>Links</h2></div>'
        '<input type="hidden" name="links_present" value="1">'
        f'<template data-link-template>{link_row({})}</template>'
        f'<div class="profile-links" data-profile-links>{link_rows}</div>'
        '<button class="profile-link-add" type="button" data-link-add>+ Add link</button></section>'
    )


@routes.get('/admin/create_actor')
async def create_actor_page(req):
    role, _ = await require_session(req)
    err, msg = html.escape(req.query.get('err', '')), html.escape(req.query.get('msg', ''))
    notices = (f'<div class="err-box">{err}</div>' if err else '') + (f'<div class="success-box">{msg}</div>' if msg else '')
    content = ACTOR_FORM_CSS + f'''
    <main class="profile-studio">
      <header class="profile-studio-head"><a class="profile-back back-pill-btn" href="/actors" onclick="return openBackNav(this,event)">← Back</a><div><h1>Create a profile</h1></div></header>
      {notices}
      <form action="/api/create_actor" method="post" enctype="multipart/form-data" data-profile-form>
        <div class="err-box profile-form-error" role="alert" hidden></div>
        <section class="profile-section" aria-label="Profile photo">
          <div class="profile-media">
            <label for="newProfilePhoto" class="profile-photo"><img id="newProfilePreview" alt="Selected profile image" hidden><span aria-hidden="true"><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21a8 7 0 0 1 16 0"/></svg></span><b class="photo-badge"><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="M3 7h5l2-3h4l2 3h5v13H3zM16 13a4 4 0 1 1-8 0 4 4 0 1 1 8 0"/></svg></b></label>
            <div class="profile-media-copy"><h2>Profile photo</h2><p class="profile-help">Choose a portrait or icon.</p>
              <label class="photo-choice"><span id="photoChoiceLabel">Upload photo</span><input id="newProfilePhoto" class="profile-file" type="file" name="photo" accept="image/*" required></label>
            </div>
          </div>
        </section>
        {actor_form_fields()}
        <div class="profile-form-actions"><a class="profile-cancel" href="/actors">Cancel</a><button class="em-save-btn" type="submit">Create profile</button></div>
      </form>
    </main>
    <script>document.getElementById('newProfilePhoto').addEventListener('change',function(){{var img=document.getElementById('newProfilePreview');document.getElementById('photoChoiceLabel').textContent=this.files.length?'Change photo':'Upload photo';if(img.dataset.objectUrl)URL.revokeObjectURL(img.dataset.objectUrl);if(this.files&&this.files[0]){{img.dataset.objectUrl=URL.createObjectURL(this.files[0]);img.src=img.dataset.objectUrl;img.hidden=false;}}else{{img.hidden=true;img.removeAttribute('src');}}}});</script>'''
    return build_page("Create New Profile", content + PROFILE_FORM_JS, "", "actors", role)

@routes.post('/api/create_actor')
async def api_create_actor(req):
    await require_session(req)
    try:
        reader = await req.multipart()
        name, bio, tags_raw, image_bytes, category = None, None, "", None, "actor"
        insta, yt, twitter = "", "", ""
        links_present, labels, urls = False, [], []
        while True:
            part = await reader.next()
            if part is None: break
            if part.name == 'name': name = (await part.read()).decode().strip()
            elif part.name == 'bio': bio = (await part.read()).decode().strip()
            elif part.name == 'tags': tags_raw = (await part.read()).decode().strip()
            elif part.name == 'category': category = (await part.read()).decode().strip()
            elif part.name == 'insta': insta = _clean_link((await part.read()).decode())
            elif part.name == 'yt': yt = _clean_link((await part.read()).decode())
            elif part.name == 'twitter': twitter = _clean_link((await part.read()).decode())
            elif part.name == 'links_present': links_present = True
            elif part.name == 'link_label': labels.append((await part.read()).decode())
            elif part.name == 'link_url': urls.append((await part.read()).decode())
            elif part.name == 'photo': image_bytes = await part.read()

        if not name or not bio or not image_bytes:
            return catalog_form_result(req, '/admin/create_actor', 'Name, biography and profile photo are required.')
        try:
            links = _parse_profile_links(labels, urls) if links_present else None
        except ValueError as exc:
            return catalog_form_result(req, '/admin/create_actor', str(exc))

        with io.BytesIO(image_bytes) as img_buffer:
            img_buffer.name = f"{name.replace(' ', '_')}.jpg"
            msg = await temp.BOT.send_photo(chat_id=MEDIA_STORAGE_CHANNEL, photo=img_buffer)
        if not msg or not msg.photo:
            return catalog_form_result(req, '/admin/create_actor', 'Profile photo upload failed. Please retry.', 500)

        tg_photo_id = msg.photo.sizes[-1].file_id if hasattr(msg.photo, "sizes") and msg.photo.sizes else msg.photo.file_id
        now_ts = int(time.time())
        profile = {"name": name, "bio": bio, "category": category, "tags": [t.strip() for t in tags_raw.split(",") if t.strip()], "photo_url": f"TG_ID:{tg_photo_id}", "is_actor_permanent": True, "photo_updated_at": now_ts, "photo_revision": uuid.uuid4().hex, "social_links": {"instagram": insta, "youtube": yt, "twitter": twitter}, "gallery": [], "is_gallery_permanent": True, "created_at": now_ts}
        if links is not None:
            profile["profile_links"] = links
        await actors.insert_one(profile)
        _invalidate_search_caches()
        return catalog_form_result(req, '/actors?msg=Profile+created+successfully!')
    except Exception as e:
        return catalog_form_result(req, '/admin/create_actor', str(e) or 'Could not create the profile.', 500)


@routes.get('/api/actor/photo')
async def get_actor_photo(req):
    await require_session(req)
    actor_id, img_index = req.query.get("id"), req.query.get("gallery_idx")
    if not actor_id: return web.Response(status=400)
    try:
        avatar = img_index is None
        field = "photo_url" if avatar else "gallery"
        doc = await actors.find_one({"_id": ObjectId(actor_id)}, {field: 1})
        if not doc: return web.Response(status=404)
        if not avatar and (not img_index.isdecimal() or int(img_index) >= len(doc.get("gallery") or [])):
            return web.Response(status=404)
        raw_url = doc.get(field) if avatar else doc[field][int(img_index)]
        if not raw_url or not raw_url.startswith("TG_ID:"):
            return web.Response(status=404)
        body_bytes = await catalog_image(raw_url[6:], cache=avatar)
        if not body_bytes: return web.Response(status=404)
        filename = "avatar.jpg" if avatar else "photo.jpg"
        headers = {"Cache-Control": "private, no-store", "Content-Disposition": f'inline; filename="{filename}"'}
        return web.Response(body=body_bytes, content_type="image/jpeg", headers=headers)
    except Exception: return web.Response(status=500)


ACTOR_PROFILE_CSS = tag("actor.css")


@routes.get('/actor/{id}')
async def actor_profile_display(req):
    role, _ = await require_session(req)
    try:
        actor_id = req.match_info['id']
        actor = await actors.find_one({"_id": ObjectId(actor_id)})
        if not actor: return web.Response(text="Profile Not Found", status=404)
    except: return web.Response(text="Invalid ID", status=400)

    actor_name, tags_list, category = actor["name"], actor.get("tags") or [], actor.get("category", "actor")
    links, gallery_list = _profile_links(actor), actor.get("gallery", [])

    cat_emoji = "🎭" if category == "actor" else "📱" if category == "app" else "🌐"
    cat_badge = f'<span class="actor-category">{cat_emoji} {html.escape(str(category).title())}</span>'
    t_html = "".join(
        f'<button type="button" class="actor-tag" onclick="searchActorTag({html.escape(fast_json(t), quote=True)})" title="Filter media by #{html.escape(t, quote=True)}">#{html.escape(t)}</button>'
        for t in tags_list
    )
    tags_chips_html = f'<div class="actor-chips">{cat_badge}{t_html}</div>'
    s_html = "".join(
        f'<a class="actor-link" href="{html.escape(link["url"], quote=True)}" target="_blank" rel="noopener noreferrer">{html.escape(link["label"])}</a>'
        for link in links
    )
    social_html = f'<div class="actor-links" aria-label="Profile links">{s_html}</div>' if s_html else '<div class="actor-links"><span class="actor-links-empty">🔗 No external links.</span></div>'

    gallery_grid_html = f'''<div class="actor-gallery-upload"><form action="/api/actor/gallery_upload" method="post" enctype="multipart/form-data"><input type="hidden" name="actor_id" value="{actor_id}"><label class="actor-gallery-choose">📂 Add photos to gallery<input type="file" name="gallery_img" accept="image/*" multiple onchange="this.form.submit()"></label></form><span class="actor-gallery-upload-copy">Select several photos at once — they are saved to Telegram one at a time</span></div>''' if role == 'admin' else ""
    gallery_urls = []
    if not gallery_list:
        gallery_grid_html += '<div class="actor-gallery-empty">🖼️ The gallery is empty.</div>'
    else:
        gallery_v = actor.get("gallery_revision") or int(actor.get("gallery_updated_at") or actor.get("photo_updated_at") or actor.get("created_at") or 0)
        gallery_urls = [f"/api/actor/photo?id={actor_id}&gallery_idx={i}&v={quote(str(gallery_v), safe='')}" for i in range(len(gallery_list))]
        g_items = "".join([f'<div class="gallery-item-wrap" role="button" tabindex="0" aria-label="Enlarge image" data-src="{html.escape(gallery_urls[i], quote=True)}" data-idx="{i}" onclick="openLightbox(this.dataset.src,{i})"><img src="{html.escape(gallery_urls[i], quote=True)}" class="gallery-item" loading="lazy" onload="this.classList.add(\'on\')" onerror="this.classList.add(\'on\')">' + (f'<button class="gallery-del-btn" title="Remove" onclick="deleteGalleryImage(\'{actor_id}\', {i}, event)">✕</button>' if role=='admin' else "") + '</div>' for i in range(len(gallery_list))])
        gallery_grid_html += f'<div class="gallery-grid">{g_items}</div>'

    admin_top_btns = (
        f'<div class="actor-top-actions">'
        f'<button type="button" class="actor-btn" onclick="openActorEditModal()">✏️ Edit Profile</button>'
        f'<button type="button" class="actor-btn ghost" onclick="deleteActorProfile(\'{actor_id}\')">🗑 Delete</button>'
        f'</div>'
        if role == 'admin' else ""
    )

    video_tag_pills = "".join(
        f'<button type="button" class="actor-tagpill" onclick="searchActorTag({html.escape(fast_json(t), quote=True)})">🏷️ <b>#{html.escape(t)}</b></button>'
        for t in tags_list[:12]
    ) or f'<span class="actor-tagpill">🏷️ No search tags — searching by <b>{html.escape(actor_name)}</b></span>'

    gallery_json_payload = fast_json(gallery_urls)
    safe_bio = html.escape(actor.get("bio", ""))
    bio_html = safe_bio if safe_bio else '<span style="color:var(--muted)">No description available.</span>'
    photo_v = quote(str(actor.get("photo_revision") or actor.get("photo_updated_at") or actor.get("created_at") or 0), safe="")
    profile_edit_modal = f'''
    <div class="edit-modal" id="actorEditModal" role="dialog" aria-modal="true" aria-labelledby="actorEditTitle" onclick="if(event.target===this)closeActorEditModal()">
      <div class="em-card profile-modal-card"><button class="em-close" type="button" aria-label="Close" onclick="closeActorEditModal()">&#10005;</button>
        <h2 class="em-title" id="actorEditTitle">Edit profile</h2>
        <div class="profile-edit-body">
        <div class="profile-section"><div class="profile-media"><div class="profile-photo"><img loading="lazy" id="actorEditPreview" src="/api/actor/photo?id={actor_id}&amp;v={html.escape(str(photo_v), quote=True)}" alt="Current profile photo"></div>
          <div class="profile-media-copy"><label class="profile-field">Profile photo<input class="profile-file" type="file" accept="image/*" onchange="updateActorAvatar('{actor_id}',this)"></label><div class="profile-help">The photo is updated immediately when selected.</div></div></div></div>
        <form action="/api/actor/update_profile" method="post" data-profile-form><input type="hidden" name="actor_id" value="{actor_id}">
          <div class="err-box profile-form-error" role="alert" hidden></div>
          {actor_form_fields(actor_name, category, actor.get("bio", ""), ", ".join(tags_list), links)}
          <div class="profile-form-actions"><button class="profile-cancel" type="button" onclick="closeActorEditModal()">Cancel</button><button class="em-save-btn" type="submit">Save changes</button></div>
        </form>
        </div>
      </div>
    </div>''' if role == 'admin' else ""

    gallery_badge = f'<span class="actor-tab-badge">{len(gallery_list)}</span>'
    actor_page_markup = f'''{ACTOR_PROFILE_CSS}<main class="actor-page" data-actor="{actor_id}" data-gallery="{html.escape(gallery_json_payload)}"><div class="actor-top-bar"><a class="actor-back back-pill-btn" href="/actors" onclick="return backToDirectory(event)">← Back</a>{admin_top_btns}</div><div class="actor-tab-bar" role="tablist"><button type="button" id="actorInfoTabBtn" class="actor-tab active" aria-pressed="true" role="tab" aria-selected="true" aria-controls="tab-info" tabindex="0" data-tab="overview" onclick="switchActorTab(event,'tab-info')"><span class="actor-tab-ico" aria-hidden="true">ℹ️</span><span class="actor-tab-label">Overview</span></button><button type="button" id="actorMediaTabBtn" class="actor-tab" aria-pressed="false" role="tab" aria-selected="false" aria-controls="tab-video" tabindex="-1" data-tab="videos" onclick="switchActorTab(event,'tab-video')"><span class="actor-tab-ico" aria-hidden="true">🎬</span><span class="actor-tab-label">Videos</span></button><button type="button" id="actorGalleryTabBtn" class="actor-tab" aria-pressed="false" role="tab" aria-selected="false" aria-controls="tab-gallery" tabindex="-1" data-tab="gallery" onclick="switchActorTab(event,'tab-gallery')"><span class="actor-tab-ico" aria-hidden="true">🖼️</span><span class="actor-tab-label">Gallery{gallery_badge}</span></button></div><div id="tab-info" class="actor-panel active" role="tabpanel" aria-labelledby="actorInfoTabBtn"><div class="actor-header-wrap"><div class="avatar-box-master" onclick="openLightbox('/api/actor/photo?id={actor_id}&v={photo_v}',-1)"><img fetchpriority="high" id="actorMasterAvatarImage" src="/api/actor/photo?id={actor_id}&v={photo_v}" alt="{html.escape(actor_name, quote=True)} profile photo"><span class="avatar-zoom-pill" aria-hidden="true">🔍 Enlarge</span></div><div class="actor-identity"><h1>{html.escape(actor_name)}</h1>{tags_chips_html}<div class="actor-bio-copy">{bio_html}</div>{social_html}</div></div></div><div id="tab-video" class="actor-panel" role="tabpanel" aria-labelledby="actorMediaTabBtn"><div class="actor-tagline">{video_tag_pills}</div>{media_panel("actor")}</div><div id="tab-gallery" class="actor-panel" role="tabpanel" aria-labelledby="actorGalleryTabBtn">{gallery_grid_html}</div></main><div id="actorLightboxModal" class="lightbox" onclick="closeLightbox()"><button type="button" class="lightbox-close" aria-label="Close lightbox" onclick="closeLightbox()">&times;</button><button type="button" class="lightbox-nav lightbox-prev" id="lbPrevBtn" aria-label="Previous photo" onclick="stepLightbox(-1,event)">&#8249;</button><img id="lightboxTargetImg" class="lightbox-img" src="" onclick="event.stopPropagation()"><button type="button" class="lightbox-nav lightbox-next" id="lbNextBtn" aria-label="Next photo" onclick="stepLightbox(1,event)">&#8250;</button><div class="lightbox-counter" id="lbCounter" hidden></div></div>{profile_edit_modal}'''

    profile = actor_page_markup + tag("browse.js") + tag("actor.js")

    return build_page(
        f"{actor_name} - Directory Profile",
        flash_message(req) + tag("library.css") + ACTOR_FORM_CSS + profile + PROFILE_FORM_JS,
        "",
        "actors",
        role,
        media="library", preload_image=f"/api/actor/photo?id={actor_id}&v={photo_v}",
    )

@routes.get('/api/actor/search')
async def api_actor_search_handler(req):
    role, _ = await require_session(req)
    if role == "admin" and req.query.get("fresh") == "1":
        _invalidate_search_caches()

    actor_id, q_custom = req.query.get("id"), req.query.get("q", "").strip()
    off = req.query.get("offset", "0")
    col = req.query.get("col", "all").lower()
    mode = req.query.get("mode", DEFAULT_MEDIA_MODE).lower()
    want_group = req.query.get("group", "1") == "1"
    gf = req.query.get("gf", "all").lower()

    if not actor_id:
        return search_response(req, [], "", role)
    if not ObjectId.is_valid(actor_id):
        return api_error("Invalid profile ID")
    try:
        actor = await actors.find_one({"_id": ObjectId(actor_id)}, {"name": 1, "tags": 1})
    except Exception:
        return api_error("Profile search temporarily unavailable.", 503)
    if not actor:
        return search_response(req, [], "", role)

    final_tags = [] if q_custom else [tag.strip() for tag in actor.get("tags") or []
                                     if isinstance(tag, str) and tag.strip()]
    search_query = q_custom or (final_tags[0] if final_tags else actor.get("name", ""))
    if not search_query:
        return search_response(req, [], "", role)

    page = actor_search_page(actor_id, search_query, final_tags, col, off, MAX_WEB_RESULTS, mode, gf, want_group)
    return await grouped_response(req, page, role)


@routes.post('/api/actor/update_profile')
async def api_actor_update_profile(req):
    await require_session(req)
    try:
        d = await req.post()
        actor_id, name, bio = d.get('actor_id'), d.get('name', '').strip(), d.get('bio', '').strip()
        category = d.get('category', 'actor').strip()
        if not actor_id or not name or not bio:
            return catalog_form_result(req, '/actors', 'Name and biography are required.')
        oid = ObjectId(actor_id)
        existing = await actors.find_one({"_id": oid})
        if not existing:
            return catalog_form_result(req, '/actors', 'Profile not found.', 404)
        updates = {"name": name, "bio": bio, "category": category,
                   "tags": [t.strip() for t in d.get('tags', '').strip().split(",") if t.strip()]}
        if 'links_present' in d:
            try:
                updates['profile_links'] = _parse_profile_links(d.getall('link_label', []), d.getall('link_url', []))
            except ValueError as exc:
                return catalog_form_result(req, f'/actor/{actor_id}', str(exc))
        else:
            fields = {'insta': 'instagram', 'yt': 'youtube', 'twitter': 'twitter'}
            supplied = {key: d[field] for field, key in fields.items() if field in d}
            if supplied:
                legacy = dict(existing.get('social_links') or {})
                for key, value in supplied.items():
                    legacy[key] = _clean_link(value)
                updates['social_links'] = legacy
                if isinstance(existing.get('profile_links'), list):
                    links = _profile_links(existing)
                    for key, value in supplied.items():
                        label = _LEGACY_LINK_LABELS[key]
                        links = [link for link in links if link['label'].casefold() != label.casefold()]
                        if _clean_link(value):
                            links.append({'label': label, 'url': _clean_link(value)})
                    updates['profile_links'] = links
        result = await actors.update_one({"_id": oid}, {"$set": updates})
        if not result.matched_count:
            return catalog_form_result(req, '/actors', 'Profile not found.', 404)
        if result.modified_count:
            _invalidate_search_caches()
        return catalog_form_result(req, f'/actor/{actor_id}?msg=Profile+updated+successfully!')
    except Exception as e:
        return catalog_form_result(req, '/actors', str(e) or 'Could not update the profile.', 500)

@routes.post('/api/actor/update_avatar')
async def api_actor_update_avatar(req):
    await require_session(req)
    try:
        data = await req.post()
        photo = data.get("photo")
        if not ObjectId.is_valid(data.get("actor_id")) or not isinstance(photo, web.FileField):
            return fast_json_response({"success": False, "error": "Invalid assets data"}, status=400)
        image = photo.file.read()
        if not image:
            return fast_json_response({"success": False, "error": "Empty photo"}, status=400)
        if not await actors.find_one({"_id": ObjectId(data["actor_id"])}, {"_id": 1}):
            return fast_json_response({"success": False, "error": "Profile not found"}, status=404)
        with io.BytesIO(image) as img_buffer:
            img_buffer.name = f"avatar_{data.get('actor_id')}_{int(time.time())}.jpg"
            msg = await temp.BOT.send_photo(chat_id=MEDIA_STORAGE_CHANNEL, photo=img_buffer)

        if not msg or not msg.photo: return fast_json_response({"success": False, "error": "Telegram upload failed"})
        tg_photo_id = msg.photo.sizes[-1].file_id if hasattr(msg.photo, "sizes") and msg.photo.sizes else msg.photo.file_id

        revision, updated_at = uuid.uuid4().hex, int(time.time())
        result = await actors.update_one({"_id": ObjectId(data.get("actor_id"))}, {"$set": {
            "photo_url": f"TG_ID:{tg_photo_id}", "is_actor_permanent": True,
            "photo_updated_at": updated_at, "photo_revision": revision}})
        if not result.matched_count:
            return fast_json_response({"success": False, "error": "Profile not found"}, status=404)
        return fast_json_response({"success": True, "photo_updated_at": updated_at, "photo_revision": revision})
    except Exception:
        return fast_json_response({"success": False, "error": "Avatar update failed"}, status=500)

@routes.post('/api/actor/gallery_upload')
async def api_actor_gallery_upload(req):
    await require_session(req)
    try:
        reader = await req.multipart()
        actor_id, image_bytes_list = None, []
        while True:
            part = await reader.next()
            if part is None: break
            if part.name == 'actor_id':
                actor_id = (await part.read()).decode().strip()
            elif part.name == 'gallery_img':
                image_bytes = await part.read()
                if image_bytes:
                    image_bytes_list.append(image_bytes)

        if not ObjectId.is_valid(actor_id) or not image_bytes_list:
            return web.HTTPFound('/actors?err=Assets reading packet failure')

        if not await actors.find_one({"_id": ObjectId(actor_id)}, {"_id": 1}):
            return web.HTTPFound('/actors?err=Profile+not+found')
        tg_photo_ids = []
        for image_number, image_bytes in enumerate(image_bytes_list, start=1):
            with io.BytesIO(image_bytes) as img_buffer:
                img_buffer.name = f"gallery_{actor_id}_{int(time.time())}_{image_number}.jpg"
                msg = await temp.BOT.send_photo(chat_id=MEDIA_STORAGE_CHANNEL, photo=img_buffer)

            if not msg or not msg.photo:
                return web.HTTPFound(f'/actor/{actor_id}?err=Telegram Node Gallery Upload Failed ({image_number}/{len(image_bytes_list)})')
            tg_photo_id = msg.photo.sizes[-1].file_id if hasattr(msg.photo, "sizes") and msg.photo.sizes else msg.photo.file_id
            value = f"TG_ID:{tg_photo_id}"
            result = await actors.update_one(
                {"_id": ObjectId(actor_id)},
                {"$push": {"gallery": value}, "$set": {"is_gallery_permanent": True,
                 "gallery_updated_at": int(time.time()), "gallery_revision": uuid.uuid4().hex}})
            if not result.matched_count:
                return web.HTTPFound('/actors?err=Profile+not+found')
            tg_photo_ids.append(value)
        return web.HTTPFound(f'/actor/{actor_id}?msg={len(tg_photo_ids)} portrait(s) uploaded successfully to star gallery!')
    except Exception:
        return web.HTTPFound('/actors?err=Gallery+upload+interrupted')

@routes.post('/api/actor/gallery_delete')
async def api_actor_gallery_delete(req):
    await require_session(req)
    body = await read_object(req)
    try:
        actor_id, index = body.get("actor_id"), body.get("index")
        if not actor_id or index is None:
            return fast_json_response({"success": False, "error": "Missing actor_id/index"})
        ok = await delete_gallery_image_by_index(actor_id, int(index))
        if not ok:
            return fast_json_response({"success": False, "error": "Profile or gallery changed. Refresh and try again."})
        return fast_json_response({"success": True})
    except Exception as e: return fast_json_response({"success": False, "error": str(e)})

@routes.post('/api/actor/delete')
async def api_actor_delete(req):
    await require_session(req)
    if not req.query.get("id"): return api_error("Missing ID")
    try:
        ok = await delete_actor_profile(req.query.get("id"))
        if not ok: return api_error("Actor not found", 404)
        _invalidate_search_caches()
        return fast_json_response({"success": True})
    except Exception as e: return api_error(str(e), 500)
