from temr.web.resources import read_template
import html
from urllib.parse import quote, urlsplit
from temr.web.web_assets import render_category_picker


def post_image_src(value):
    value = str(value or "").strip()
    if value.startswith("TG_ID:"):
        return "/api/post/photo?id=" + quote(value[6:], safe="")
    if value.startswith("/") and not value.startswith("//"):
        return value
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() in ("http", "https") and parsed.netloc:
            return value
    except ValueError:
        pass
    return ""


POST_EDITOR_CSS = read_template("post_editor-post_editor_css.css")


POST_EDITOR_JS = read_template("post_editor-post_editor_js.js")


def _saved_video(video):
    esc = lambda value: html.escape(str(value or ""), quote=True)
    fid = str(video.get("file_id") or "")
    return f'''<div class="selected-video"><div class="selected-video-name">Saved media · {esc(fid[:24])}</div>
      <input type="hidden" name="video_id" value="{esc(fid)}"><div class="selected-video-fields">
      <label class="post-field">Episode / group<input class="post-input" type="text" name="video_heading" value="{esc(video.get("heading") or "Download Links")}" required></label>
      <label class="post-field">Button label<input class="post-input" type="text" name="video_name" value="{esc(video.get("custom_name") or "Play")}" required></label></div>
      <div class="post-video-actions"><button type="button" data-action="up">↑ Up</button><button type="button" data-action="down">↓ Down</button><button type="button" class="remove" data-action="remove">Remove</button></div></div>'''


def build_post_editor(post=None, post_id="", err="", msg=""):
    post = post or {}
    editing = bool(post_id)
    esc = lambda value: html.escape(str(value or ""), quote=True)
    heading, submit = (
        ("Edit post", "Save changes") if editing else ("Create a post", "Publish post")
    )
    back = f"/post/{quote(str(post_id), safe='')}" if editing else "/posts"
    action = "/api/post/update" if editing else "/api/post/publish"
    hidden = (
        f'<input type="hidden" name="post_id" value="{esc(post_id)}">'
        if editing
        else ""
    )
    notices = (f'<div class="err-box">{esc(err)}</div>' if err else "") + (
        f'<div class="success-box">{esc(msg)}</div>' if msg else ""
    )
    group_post = editing and bool(post.get("source_group_id"))
    categories = [
        ("Movies", "🎬 Movies"),
        ("Web Series", "📺 Web Series"),
        ("App Video", "📱 App Video"),
        ("Porn", "🔞 Porn"),
    ]
    if group_post:
        categories.insert(0, ("", "Not set"))
    category_field = render_category_picker(
        categories,
        post.get("category") or ("" if group_post else "Movies"),
        field_class="post-field",
        required=not group_post,
    )
    description_required = "" if group_post else " required"
    video_html = "".join(_saved_video(v) for v in (post.get("videos") or []))
    cover = str(post.get("cover_image") or "")
    cover_preview = post_image_src(cover)
    preview_attr = f' src="{esc(cover_preview)}"' if cover_preview else " hidden"
    screenshots = "\n".join(str(s) for s in (post.get("screenshots") or []))
    tags = ", ".join(str(t) for t in (post.get("tags") or []))
    return (
        POST_EDITOR_CSS
        + f'''
    <main class="post-studio"><header class="post-studio-header"><a class="post-back back-pill-btn" href="{esc(back)}" onclick="return openBackNav(this,event)">← Back</a><div><h1>{heading}</h1></div></header>
    {notices}<div id="postEditorError" class="err-box" role="alert" hidden></div><form id="postEditorForm" action="{action}" method="post" enctype="multipart/form-data">{hidden}
    <div class="post-form-layout"><div>
      <section class="post-section"><div class="post-section-heading"><span class="post-step"><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/></svg></span><div><h2>Add a saved group</h2><p>Import videos, labels and order from a group.</p></div></div>
        <div class="post-group-tools"><input id="postGroupSearch" class="post-input" type="search" autocomplete="off" aria-label="Group name or number" placeholder="Search by name or #ID"><button id="postGroupBrowse" class="post-group-open" type="button">Browse</button></div>
        <span class="post-hint">Up to 25 matches. Your category stays unchanged.</span>
        <div id="postGroupResults" class="post-search-results" hidden></div><div id="postGroupFeedback" class="post-hint post-group-feedback" role="status" aria-live="polite"></div>
      </section>
      <section class="post-section"><div class="post-section-heading"><span class="post-step"><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="M4 20l1-5L17 3l4 4L9 19zM14 6l4 4"/></svg></span><div><h2>Post details</h2></div></div><div class="post-fields">
        <label class="post-field">Title<input class="post-input" name="title" value="{esc(post.get("title"))}" placeholder="e.g. Series name, season 1" required></label>
        {category_field}
        <label class="post-field full">Description<textarea class="post-input" name="description" placeholder="Write a short description..."{description_required}>{esc(post.get("description"))}</textarea></label>
        <label class="post-field full">Search tags<input class="post-input" name="tags" value="{esc(tags)}" placeholder="e.g. Action, Drama, 2026"><span class="post-hint">Separate tags with commas.</span></label>
      </div></section>
      <section class="post-section"><div class="post-section-heading"><span class="post-step"><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="M3 4h18v16H3zM3 16l5-5 6 6 3-3 4 4M17 9a1.5 1.5 0 1 1-3 0 1.5 1.5 0 1 1 3 0"/></svg></span><div><h2>Cover image</h2><p>Add a direct link or choose a new image.</p></div></div>
        <div class="post-cover-grid"><div class="post-cover-preview"><span>No preview</span><img id="postCoverPreview" alt="Cover preview"{preview_attr}></div><div class="post-fields" style="grid-template-columns:1fr">
        <label class="post-field">Image URL or stored image<input id="postCoverUrl" class="post-input" name="cover_url" value="{esc(cover)}" placeholder="https://..."></label>
        <label class="post-field">Or upload an image<input id="postCoverFile" class="post-input post-file" type="file" name="cover_file" accept="image/*"><span class="post-hint">An upload replaces the link above.</span></label></div></div>
      </section>
      <section class="post-section"><div class="post-section-heading"><span class="post-step"><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="M3 7h5l2-3h4l2 3h5v13H3zM16 13a4 4 0 1 1-8 0 4 4 0 1 1 8 0"/></svg></span><div><h2>Screenshots</h2><p>Keep existing images, add links or upload more.</p></div></div><div class="post-fields">
        <label class="post-field full">Image URLs or stored images<textarea id="postScreenshotUrls" class="post-input" name="screenshot_urls" placeholder="One image link per line">{esc(screenshots)}</textarea><span class="post-hint">Remove a line or use × on a preview to remove an existing image.</span></label>
        <div class="post-field full"><div id="postScreenshotPreview" class="post-preview-list"></div></div>
        <label class="post-field full">Upload additional images<input class="post-input post-file" type="file" name="screenshot_files" accept="image/*" multiple></label>
      </div></section>
      <section class="post-section"><div class="post-section-heading"><span class="post-step"><svg class="editor-symbol" aria-hidden="true" viewBox="0 0 24 24"><path d="M3 5h18v14H3zM10 9l5 3-5 3z"/></svg></span><div><h2>Videos &amp; episodes</h2><p>Add a group above or search individual files, then review the buttons.</p></div></div>
        <label class="post-field">Find a file<input id="videoSearchInput" class="post-input" type="search" autocomplete="off" placeholder="Search library files..."></label>
        <div id="videoSearchResults" class="post-search-results" hidden></div>
        <div class="post-video-head"><span>Selected media</span><span id="postVideoCount" class="post-video-count">0 selected</span></div>
        <div id="postVideoEmpty" class="post-video-empty">No files selected yet. Search above to add one.</div><div id="selectedVideosContainer" class="post-video-list">{video_html}</div>
      </section>
    </div><aside class="post-summary"><h2>{"Update your post" if editing else "Ready to publish?"}</h2><p>Review labels and artwork before saving. Group files are a snapshot, not automatically synced.</p><hr><button id="postSubmit" class="post-submit" type="submit" data-label="{submit}">{submit}</button><a class="post-cancel" href="{esc(back)}">Cancel</a></aside></div>
    </form></main>'''
        + POST_EDITOR_JS
    )
