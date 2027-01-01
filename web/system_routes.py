import asyncio
import gc
from functools import cache
from pathlib import Path

from aiohttp import web

from database.store import db as filter_db
from utils import get_size
from web.assets import picker, tag
from web.brand import BRAND_MARKUP, FAVICON_LINKS
from web.controls import media_panel
from web.http import api_error, fast_json_response
from web.identity import require_admin
from web.player import PLAYER_UI
from web.search_cache import _invalidate_search_caches, thumb_cache

routes = web.RouteTableDef()


@routes.get("/api/db_stats")
async def api_db_stats(req):
    await require_admin(req)

    try:
        stats = await filter_db.command("dbstats")
        used_bytes = stats.get("storageSize", 0) + stats.get("indexSize", 0)
        limit_bytes = 512 * 1024 * 1024
        percent = (used_bytes / limit_bytes) * 100

        return fast_json_response({
            "used": get_size(used_bytes),
            "total": "512.0 MB",
            "percent": min(round(percent, 2), 100)
        })
    except Exception as e:
        return api_error(str(e), 500)


@routes.post("/api/flush_cache")
async def api_flush_cache(req):
    await require_admin(req)
    try:
        thumb_cache.clear()
        _invalidate_search_caches()
        gc.collect()
        return fast_json_response({"success": True})
    except Exception as e:
        return api_error(str(e), 500)


@cache
def _miniapp_template():
    # Only static markup is shared. Telegram initialization happens in the browser.
    html_src = Path(__file__).with_name("miniapp.html").read_text(encoding="utf-8")
    slots = {
        "__STYLES__": tag("mini.css"),
        "__SCRIPTS__": tag("mini.js"),
        "__PANEL__": media_panel("mini"), "__PLAYLIST_PICKER__": picker(),
        "__PLAYER_UI__": PLAYER_UI, "__FAVICON_LINKS__": FAVICON_LINKS, "__BRAND_MARKUP__": BRAND_MARKUP,
    }
    for key, value in slots.items():
        html_src = html_src.replace(key, value)
    return html_src.encode("utf-8")


@routes.get("/miniapp")
async def miniapp_page(req):
    try:
        body = await asyncio.to_thread(_miniapp_template)
    except FileNotFoundError:
        return web.Response(text="miniapp.html page template not found.", status=404)
    return web.Response(body=body, content_type="text/html", charset="utf-8")
