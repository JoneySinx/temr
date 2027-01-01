"""Shared document shell and controls for admin and sign-in pages."""
import html

from aiohttp import web

from web.assets import picker, tag, template
from web.brand import BRAND_MARKUP, FAVICON_LINKS
from web.player import PLAYER_UI

DEFAULT_VIEW_MODE = "text"
DEFAULT_CATALOG_MODE = DEFAULT_VIEW_MODE
DEFAULT_MEDIA_MODE = "none" if DEFAULT_VIEW_MODE == "text" else "tg"

def _h(html):
    res = web.Response(body=html.encode('utf-8', 'replace'), content_type='text/html', charset='utf-8')
    res.enable_compression()
    return res


def render_category_picker(options, selected_value="", field_class="profile-field", *, required=True):
    esc = lambda value: html.escape(str(value or ""), quote=True)
    items = list(options)
    selected = str(selected_value or "")
    if selected and all(val != selected for val, _ in items):
        items.insert(0, (selected, selected))
    if not selected and items:
        selected = items[0][0]
    select_opts = ''.join(
        f'<option value="{esc(val)}"{" selected" if val == selected else ""}>{esc(lbl)}</option>'
        for val, lbl in items
    )
    return (f'<label class="{esc(field_class)}">Category'
            f'<select name="category" class="em-input"{" required" if required else ""}>{select_opts}</select></label>')


def _nav_icon(path):
    return f'<svg class="sb-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="{path}"/></svg>'


NAV_MENU = (
    ("dash", "/dashboard", "M3 10l9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1Z", "Home"),
    ("posts", "/posts", "M5 3h14v16a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7h2m0-4v16m4-11h6m-6 4h6m-6 4h4", "Posts"),
    ("playlists", "/playlists", "M3 5h18M3 10h11M3 15h7m5-2 7 4-7 4Z", "Playlists"),
    ("actors", "/actors", "M15 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM3 21v-1a6 5 0 0 1 6-5h4a6 5 0 0 1 6 5v1M18 5a4 4 0 0 1 0 7m2 4q2 1 2 4", "Actors"),
    ("stats", "/stats", "M4 20V10m8 10V4m8 16v-7", "Database Stats"),
    ("failed", "/admin/failed-files", "M10 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h6M10 3l5 5h-5V3m7 9a5 5 0 1 0 0 10 5 5 0 1 0 0-10Zm0 3v2m0 2h.01", "Failed Files"),
    ("recycle", "/admin/recycle", "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15m-9 4v7m4-7v7", "Recycle Bin"),
    ("profile", "/profile", "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0ZM6 18.5q6-7 12 0", "Profile Settings"),
)

SIGN_OUT_LINK = '<a href="/logout" class="sb-logout" aria-label="Sign out" title="Sign out">' + _nav_icon('M10 4H4v16h6m-1-8h12m-5-5 5 5-5 5') + '<span>Sign out</span></a>'

def flash_message(req):
    message = req.query.get("err") or req.query.get("msg")
    if not message:
        return ""
    role = "alert" if req.query.get("err") else "status"
    return f'<div class="scard" role="{role}">{html.escape(message)}</div>'


def navigation(active, admin):
    theme = ('<button class="theme-btn theme-switch" type="button" aria-label="Switch theme" '
             'title="Switch theme" onclick="toggleThemeFixed()">'
             + _nav_icon('M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1')
             + '</button>')
    brand = f'<a class="logo" href="/" aria-label="YourX home">{BRAND_MARKUP}</a>'
    if not admin:
        return f'<header class="topbar">{brand}{theme}</header>'

    links, dock = [], []
    title = ''
    for key, url, icon, label in NAV_MENU:
        current = ' aria-current="page"' if key == active else ''
        link = f'<a href="{url}" class="sb-link" aria-label="{label}" title="{label}"{current}>{_nav_icon(icon)}<span>{label}</span></a>'
        if current:
            title = label
        if len(links) == 4:
            links.append('<div class="rail-label">Manage</div>')
        if len(links) < 4:
            dock.append(link)
        links.append(link)
    return f'''
    <aside class="sidebar" id="sidebar" tabindex="-1" aria-hidden="true" inert>
        {brand}<button type="button" class="rail-close" aria-label="Close menu" onclick="closeSidebar()">✕</button><nav class="sb-nav" aria-label="Admin"><div class="rail-label">Browse</div>
        {''.join(links)}</nav><div class="sb-footer">{SIGN_OUT_LINK}</div>
    </aside>
    <div class="nav-shade" aria-hidden="true" onclick="closeSidebar()"></div>
    <header class="topbar">
        <button id="navEdge" type="button" aria-label="Open navigation menu" aria-controls="sidebar"
          aria-expanded="false" onclick="toggleSidebar()">{_nav_icon("M3 5h18M3 12h18M3 19h18")}</button>
        {brand}<div class="breadcrumb">YourX <span>/</span> <strong>{title}</strong></div>
        <div class="topbar-right">{theme}</div>
    </header>
    <nav class="mobile-dock" aria-label="Browse">{''.join(dock)}</nav>'''


def build_page(title, body, cls="", active_tab="", role=None, *, media=None, preload_image=""):
    admin = role == "admin"
    head = FAVICON_LINKS + tag("theme.js") + tag("admin.css" if admin else "app.css")
    extras = ""
    if admin:
        cls += " workspace"
        editing = media in ("library", "recycle")
        head += tag("workspace.js" if editing or media == "playlists" else "app.js")
        if media:
            extras = PLAYER_UI
        if editing:
            head += '<script async src="https://cdn.jsdelivr.net/npm/cropperjs@2.3.1/dist/cropper.min.js"></script>'
            extras += template("editor.html")
        if media in ("library", "playlists"):
            extras += '<script>window.PLAYLIST_ADMIN=true</script>' + picker()
        if active_tab in ("actors", "posts"):
            head += '<style>@view-transition{navigation:auto}</style>'
    if preload_image:
        head += f'<link rel="preload" as="image" fetchpriority="high" href="{html.escape(preload_image)}">'
    return _h(f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
        <title>{html.escape(str(title))}</title>{head}</head>
        <body class="{cls.strip()}" data-page="{active_tab}">
        {navigation(active_tab, admin)}{body}{extras}</body></html>''')


def form_wrapper(title, content, err="", msg=""):
    error = f'<div class="err-box" role="alert">{html.escape(str(err))}</div>' if err else ""
    success = f'<div class="success-box" role="status">{html.escape(str(msg))}</div>' if msg else ""
    return f'''<main class="login-wrap"><section class="login-card">
      <div class="rail-label">Admin access</div><h1>{html.escape(title)}</h1>
      {error}{success}{content}</section></main>'''
