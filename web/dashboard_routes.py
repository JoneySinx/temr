from aiohttp import web

from database.users_chats_db import web_db
from utils import temp
from web.assets import tag
from web.controls import media_panel
from web.http import fast_json_response
from web.identity import require_session
from web.ui import build_page

routes = web.RouteTableDef()

DASHBOARD_BODY = (
    tag('library.css')
    + '<main class="library-page"><header class="library-heading"><h1>Library</h1>'
    '<span id="resultCount" role="status"></span></header>'
    + media_panel() + '</main><div class="toast" id="toast" role="status"></div>'
    + tag('browse.js')
)


@routes.get('/dashboard')
async def dash(req):
    role, _ = await require_session(req)


    return build_page("Home - YourX", DASHBOARD_BODY, "", "dash", role, media="library")


@routes.get('/logout')
async def logout(req):
    res = web.HTTPFound('/login')
    res.del_cookie('admin_return', path='/api/login')
    for name, prefix in (('user_session', ''), ('admin_media', 'media:')):
        token = req.cookies.get(name)
        if token and ':' not in token:
            sid = prefix + token
            temp.USER_SESSIONS.pop(sid, None)
            try:
                await web_db.delete_session(sid)
            except Exception:
                pass
        res.del_cookie(name, path='/')
    return res


@routes.get('/health')
async def koyeb_health_check(req):
    return fast_json_response({"status": "alive"})
