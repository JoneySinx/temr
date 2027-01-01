import os, secrets, logging, gc, ctypes, asyncio, time
from contextlib import aclosing
from urllib.parse import quote, urlencode
from aiohttp import web
from pyrogram.errors import FileReferenceExpired
from temr.web.utils.custom_dl import TGCustomYield
from temr.web.utils.render_template import media_watch
from temr.web.utils.media_info import get_media_info, media_mime
from temr.web.web_assets import get_auth, get_client_ip
from temr.web.login_routes import login_user
from temr.media.security import verify

routes = web.RouteTableDef()
PUBLIC_WATCH = "/share/watch/{message_id}"
PUBLIC_DOWNLOAD = "/share/download/{message_id}"
PUBLIC_MEDIA_ROUTES = frozenset((PUBLIC_WATCH, PUBLIC_DOWNLOAD))
logger = logging.getLogger(__name__)


@routes.get("/", allow_head=True)
async def root_route_handler(request):
    role, _ = await get_auth(request)
    if role:
        raise web.HTTPFound("/dashboard")
    return await login_user(request)


# Previously sent PM buttons may still use this path. Validate their existing
# signatures and navigate directly to the local player without a handoff page.
@routes.get("/open-watch/{message_id}")
async def open_watch_handler(request):
    try:
        mid = int(request.match_info["message_id"])
        exp, signature = request.query.get("e"), request.query.get("s")
        if not verify(mid, exp, signature):
            return web.Response(
                status=403,
                text="Link expired or invalid",
                content_type="text/plain",
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )
        query = urlencode({"e": str(int(exp)), "s": signature})
        raise web.HTTPFound(
            f"/watch/{mid}?{query}",
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
    except ValueError:
        return web.Response(
            status=400, text="Invalid Message ID", content_type="text/plain"
        )


@routes.get(PUBLIC_WATCH)
@routes.get("/watch/{message_id}")
async def watch_handler(request):
    try:
        mid = int(request.match_info["message_id"])
        e, s = request.query.get("e"), request.query.get("s")
        public = request.match_info.route.resource.canonical in PUBLIC_MEDIA_ROUTES
        if not verify(mid, e, s, public=public):
            return web.Response(
                status=403, text="Link expired or invalid", content_type="text/plain"
            )
        _touch_stream(mid)
        return web.Response(
            text=await media_watch(mid, f"e={int(e)}&s={s}", public=public),
            headers={
                "Cache-Control": "private, no-store",
                "Referrer-Policy": "no-referrer",
                "X-Robots-Tag": "noindex, nofollow",
            },
            content_type="text/html",
        )
    except ValueError:
        return web.Response(status=400, text="Invalid Message ID")
    except Exception as e:
        logger.error(f"Watch Error: {e}")
        return web.Response(status=500, text="Internal Server Error")


def parse_range(header, file_size):
    partial = bool(header)
    try:
        if header:
            unit, _, ranges = header.partition("=")
            if unit.strip().lower() != "bytes":
                return 0, file_size - 1, file_size, False
            spec = ranges.split(",", 1)[0].strip()
            a, b = spec.split("-", 1)
            if not (a or b) or not (a + b).isascii() or not (a + b).isdigit():
                return None
            if a == "":
                first, last = max(file_size - int(b), 0), file_size - 1
            else:
                first = int(a)
                last = int(b) if b else file_size - 1
        else:
            first, last = 0, file_size - 1
    except ValueError:
        return None

    last = min(last, file_size - 1)
    if first < 0 or last < first:
        return None
    return first, last, last - first + 1, partial


MAX_CONNS = max(1, int(os.environ.get("STREAM_MAX_CONNS", "30")))
MAX_CONNS_PER_IP = max(1, int(os.environ.get("STREAM_MAX_CONNS_PER_IP", "8")))
_ACTIVE_STREAMS = 0
_ACTIVE_BY_IP = {}
_ACTIVE_STREAM_MIDS = {}
_RECENT_STREAM_MIDS = {}
STREAM_IDLE_GRACE = 600
_client_ip = get_client_ip


def _touch_stream(message_id: int):
    now = time.monotonic()
    _RECENT_STREAM_MIDS[int(message_id)] = now
    if len(_RECENT_STREAM_MIDS) > 1000:
        cutoff = now - STREAM_IDLE_GRACE
        stale = [k for k, ts in _RECENT_STREAM_MIDS.items() if ts < cutoff]
        for k in stale:
            _RECENT_STREAM_MIDS.pop(k, None)


def is_message_streaming(message_id: int) -> bool:
    mid = int(message_id)
    if _ACTIVE_STREAM_MIDS.get(mid, 0) > 0:
        return True
    ts = _RECENT_STREAM_MIDS.get(mid)
    if ts is not None:
        if (time.monotonic() - ts) < STREAM_IDLE_GRACE:
            return True
        _RECENT_STREAM_MIDS.pop(mid, None)
    return False


_trim_task = None


def _trim_now():
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


async def _trim_later(delay=8):
    try:
        await asyncio.sleep(delay)
        if _ACTIVE_STREAMS == 0:
            await asyncio.to_thread(_trim_now)
    except asyncio.CancelledError:
        pass


def _schedule_trim():
    global _trim_task
    if _trim_task and not _trim_task.done():
        _trim_task.cancel()
    _trim_task = asyncio.ensure_future(_trim_later())


@routes.get(PUBLIC_DOWNLOAD)
@routes.get("/download/{message_id}")
async def download_handler(request):
    try:
        mid = int(request.match_info["message_id"])
    except ValueError:
        return web.Response(status=400, text="Invalid Message ID")

    public = request.match_info.route.resource.canonical in PUBLIC_MEDIA_ROUTES
    if not verify(mid, request.query.get("e"), request.query.get("s"), public=public):
        return web.Response(
            status=403, text="Link expired or invalid", content_type="text/plain"
        )

    return await media_download(request, mid)


async def media_download(request, message_id: int):
    global _ACTIVE_STREAMS

    try:
        info = await get_media_info(message_id)
        if not info or not info.file_size or info.file_size < 0:
            return web.Response(status=404, text="Media Not Supported or Not Found")

        file_size = info.file_size
        file_name = info.file_name
        if not file_name:
            file_name = (
                f"video_{secrets.token_hex(3)}.mp4"
                if info.is_video
                else f"file_{secrets.token_hex(3)}.bin"
            )

        mime_type = media_mime(info)
        parsed = parse_range(request.headers.get("Range"), file_size)
        if parsed is None:
            return web.Response(
                status=416,
                body="416: Range Not Satisfiable",
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        fb, ub, req_len, is_partial = parsed

        enc_fn = quote(file_name, safe="")
        disposition = (
            "inline"
            if request.query.get("inline") == "1"
            and mime_type.startswith(("video/", "audio/"))
            else "attachment"
        )
        headers = {
            "Content-Type": mime_type,
            "Content-Disposition": f"{disposition}; filename=\"{enc_fn}\"; filename*=UTF-8''{enc_fn}",
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, no-store, no-transform"
            if request.match_info.route.resource.canonical in PUBLIC_MEDIA_ROUTES
            else "private, max-age=3600, no-transform",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(req_len),
        }
        if is_partial:
            headers["Content-Range"] = f"bytes {fb}-{ub}/{file_size}"
        status = 206 if is_partial else 200

    except Exception as e:
        logger.error(f"Stream Setup Error: {e}")
        return web.Response(status=500, text="Server Error")

    resp = web.StreamResponse(status=status, headers=headers)

    if request.method == "HEAD":
        _touch_stream(message_id)
        await resp.prepare(request)
        await resp.write_eof()
        return resp

    client_ip = _client_ip(request)
    if (
        _ACTIVE_STREAMS >= MAX_CONNS
        or _ACTIVE_BY_IP.get(client_ip, 0) >= MAX_CONNS_PER_IP
    ):
        return web.Response(
            status=503,
            text="Server busy, please retry in a few seconds",
            headers={"Retry-After": "5"},
        )

    mid_int = int(message_id)
    _ACTIVE_STREAMS += 1
    _ACTIVE_BY_IP[client_ip] = _ACTIVE_BY_IP.get(client_ip, 0) + 1
    _ACTIVE_STREAM_MIDS[mid_int] = _ACTIVE_STREAM_MIDS.get(mid_int, 0) + 1
    _touch_stream(mid_int)
    sent_bytes = 0
    try:
        await resp.prepare(request)
        for attempt in range(2):
            try:
                async with aclosing(
                    TGCustomYield().yield_file(
                        info.file_id_obj,
                        fb + sent_bytes,
                        req_len - sent_bytes,
                        file_size,
                    )
                ) as chunks:
                    async for chunk in chunks:
                        if not chunk or sent_bytes + len(chunk) > req_len:
                            raise RuntimeError("Invalid stream chunk length")
                        try:
                            await resp.write(chunk)
                        except ConnectionError:
                            # The player closed this range, usually after a seek.
                            return resp
                        sent_bytes += len(chunk)
                break
            except FileReferenceExpired:
                # Refresh once and resume at the first unsent byte. A Telegram
                # message may have been edited, so never splice different files.
                if attempt:
                    raise
                fresh = await get_media_info(message_id, stale=info)
                if (
                    not fresh
                    or fresh.file_size != file_size
                    or not info.file_id_obj.media_id
                    or fresh.file_id_obj.media_id != info.file_id_obj.media_id
                    or fresh.file_id_obj.file_type != info.file_id_obj.file_type
                ):
                    raise
                info = fresh
        if sent_bytes != req_len:
            raise RuntimeError(
                f"Incomplete stream for {message_id}: sent {sent_bytes} of {req_len} bytes"
            )
        await resp.write_eof()
    except ConnectionError:
        if request.transport is not None and not request.transport.is_closing():
            # An upstream connection failure must not finish a truncated 206.
            raise
    except Exception as e:
        logger.error(f"Stream Error (mid-body): {e!r}")
        raise
    finally:
        _ACTIVE_STREAMS -= 1
        rem_mid = _ACTIVE_STREAM_MIDS.get(mid_int, 1) - 1
        if rem_mid > 0:
            _ACTIVE_STREAM_MIDS[mid_int] = rem_mid
        else:
            _ACTIVE_STREAM_MIDS.pop(mid_int, None)
        _touch_stream(mid_int)
        rem_ip = _ACTIVE_BY_IP.get(client_ip, 1) - 1
        if rem_ip > 0:
            _ACTIVE_BY_IP[client_ip] = rem_ip
        else:
            _ACTIVE_BY_IP.pop(client_ip, None)
        if _ACTIVE_STREAMS == 0:
            _schedule_trim()
    return resp
