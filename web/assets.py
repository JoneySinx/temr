"""Only preloaded CSS, JS and the three brand icons are public."""
from functools import cache
from hashlib import sha256
from pathlib import Path

from aiohttp import web

STATIC = Path(__file__).with_name("static")
ICONS = ("favicon.ico", "brand-icon-32.png", "brand-icon-192.png")
ASSET_ROUTE = "/assets/{filename}"


@cache
def template(name):
    return (STATIC / name).read_text(encoding="utf-8").strip()


# Combine files used together once at startup. Each output is cached independently.
_APP_CSS = ("tokens.css", "base.css", "shell.css")
_APP_JS = ("media.js", "shell.js")
_BUNDLES = {
    "actor-form.css": ("forms.css", "actor-form.css"),
    "post-editor.css": ("forms.css", "post-editor.css"),
    "app.css": _APP_CSS,
    "admin.css": (*_APP_CSS, "dialogs.css", "controls.css"),
    "app.js": _APP_JS,
    "workspace.js": (*_APP_JS, "editor.js"),
    "library.css": ("cards.css", "library.css"),
    "browse.js": ("groups.js", "merge.js", "group-editor.js", "browse.js"),
    "mini.css": ("tokens.css", "mini.css", "controls.css"),
    "mini.js": ("media.js", "mini.js"),
    "tokens.css": ("tokens.css",),  # Standalone watch page
}


def _build():
    files, tags = {}, {}
    bundled = {part for parts in _BUNDLES.values() for part in parts}
    outputs = {p.name: (p.name,) for p in STATIC.iterdir()
               if p.suffix in {".css", ".js"} and p.name not in bundled}
    for name, sources in (outputs | _BUNDLES).items():
        path = Path(name)
        separator = b"\n;\n" if path.suffix == ".js" else b"\n"
        body = separator.join((STATIC / src).read_bytes() for src in sources)
        filename = f"{path.stem}-{sha256(body).hexdigest()[:16]}{path.suffix}"
        url = f"/assets/{filename}"
        css = path.suffix == ".css"
        files[filename] = body, "text/css" if css else "application/javascript"
        tags[path.name] = (f'<link rel="stylesheet" href="{url}">' if css
                           else f'<script src="{url}"></script>')
    return files, tags


_files, _tags = _build()


def tag(name):
    return _tags[name]


def component(name):
    return tag(name + ".css") + template(name + ".html") + tag(name + ".js")


def picker():
    return component("picker")


async def serve_asset(request):
    entry = _files.get(request.match_info["filename"])
    if entry is None:
        raise web.HTTPNotFound()
    body, mime = entry
    response = web.Response(body=body, content_type=mime, charset="utf-8",
                            headers={"Cache-Control": "public, max-age=31536000, immutable"})
    response.enable_compression()
    return response


async def serve_icon(request):
    return web.FileResponse(STATIC / request.path[1:], headers={"Cache-Control": "public, max-age=86400"})


def install_assets(app):
    app.router.add_get(ASSET_ROUTE, serve_asset)
    for name in ICONS:
        app.router.add_get("/" + name, serve_icon)
