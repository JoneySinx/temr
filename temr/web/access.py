"""Default-deny access policy for the production aiohttp application."""

import secrets
import time

from aiohttp import web

from temr.database.users_chats_db import web_db
from temr.web import search_api
from temr.web.stream_routes import PUBLIC_MEDIA_ROUTES
from temr.web.login_routes import _is_https
from temr.web.web_assets import get_auth, get_media_auth, _css_path, _js_path

# No catalog data on these routes. OTP enrollment still checks the configured IDs.
_ENTRY = frozenset(
    {
        "/",
        "/health",
        "/login",
        "/api/login",
        "/logout",
        "/register",
        "/api/register_step1",
        "/api/register_step2",
        "/verify_registration",
        "/forgot_password",
        "/api/forgot_password",
        "/api/reset_password",
        "/favicon.ico",
        "/brand-icon-32.png",
        "/brand-icon-192.png",
        _css_path,
        _js_path,
    }
)
_MEDIA = frozenset(
    {
        "/watch/{message_id}",
        "/open-watch/{message_id}",
        "/download/{message_id}",
        "/api/watch/switch",
        "/miniapp",
    }
)
_PRIVATE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}


async def telegram_media(req):
    # Native video elements cannot supply the Telegram header on range requests.
    if not req.headers.get("X-Telegram-Init-Data"):
        raise web.HTTPForbidden(headers=_PRIVATE)
    role, uid = await search_api.get_user_role(req)
    if role != "admin":
        raise web.HTTPForbidden(headers=_PRIVATE)
    response = web.Response(status=204, headers=_PRIVATE)
    if await get_media_auth(req) == ("admin", uid):
        return response
    token = secrets.token_urlsafe(32)
    ttl = min(6 * 3600, search_api.INIT_DATA_MAX_AGE)
    await web_db.create_session("media:" + token, uid, time.time() + ttl)
    secure = _is_https(req)
    response.set_cookie(
        "admin_media",
        token,
        max_age=ttl,
        path="/",
        httponly=True,
        secure=secure,
        samesite="None" if secure else "Lax",
    )
    return response


# Only this minimal loader is visible before Telegram identifies the administrator.
_LAUNCH = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Admin sign in</title>
<style>body{background:#000;color:white;text-align:center;margin:30vh auto;font:16px system-ui}
a{color:white;background:#cf0017;padding:12px 20px;border-radius:9px;text-decoration:none}</style>
</head><body><p id="status">Checking admin access…</p><a href="/login">Admin sign in</a>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<script>
(async()=>{
 const data=window.Telegram?.WebApp?.initData;
 if(!data){location.replace('/login');return;}
 const key='admin-media-retry';
 try{
   if(Number(sessionStorage.getItem(key))>Date.now()-10000)throw Error();
   const result=await fetch('/api/telegram-media',{method:'POST',headers:{'X-Telegram-Init-Data':data}});
   if(!result.ok)throw Error();
   sessionStorage.setItem(key,String(Date.now()));
   location.reload();
 }catch(e){document.getElementById('status').textContent='Admin access required. Reopen from Telegram or sign in.';}
})();
</script></body></html>"""


@web.middleware
async def admin_access(req, handler):
    if req.match_info.http_exception is not None:
        return await handler(req)
    route = req.match_info.route.resource.canonical
    # The two share handlers require a file-specific public signature.
    if route in _ENTRY or handler is telegram_media or route in PUBLIC_MEDIA_ROUTES:
        return await handler(req)
    if req.headers.get("X-Telegram-Init-Data"):
        role, uid = await search_api.get_user_role(req)
        if role != "admin":
            raise web.HTTPForbidden(headers=_PRIVATE)
        req["verified_telegram_admin"] = uid
    else:
        role, _ = await get_auth(req)
        if role != "admin" and route in _MEDIA:
            role, _ = await get_media_auth(req)
    if role == "admin":
        return await handler(req)
    if (
        req.method == "GET"
        and route in _MEDIA
        and "text/html" in req.headers.get("Accept", "")
    ):
        response = web.Response(
            text=_LAUNCH, content_type="text/html", headers=_PRIVATE
        )
        if route != "/miniapp" and len(str(req.rel_url)) <= 512:
            response.set_cookie(
                "admin_return",
                str(req.rel_url),
                httponly=True,
                secure=_is_https(req),
                samesite="Lax",
                max_age=300,
                path="/api/login",
            )
        return response
    if (
        route in _MEDIA
        or route.startswith("/api/")
        or route == "/setup_stream"
        or req.method != "GET"
    ):
        raise web.HTTPForbidden(headers=_PRIVATE)
    raise web.HTTPFound("/login", headers=_PRIVATE)
