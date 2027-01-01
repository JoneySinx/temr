import asyncio
import html
import json
import logging
import re
import urllib.parse

from info import URL
from web.assets import tag
from web.brand import BRAND_MARKUP, FAVICON_LINKS
from web.player import build_player_card_html
from web.utils.custom_dl import TGCustomYield
from web.utils.media_info import get_media_info, media_mime

logger = logging.getLogger(__name__)

_WATCH_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>__HEADING__</title>
__FAVICON_LINKS__
__THEME_JS__
__TELEGRAM_SCRIPT__
__BASE_STYLES__
<style>
*{margin:0;padding:0;box-sizing:border-box;}
body{background:var(--bg);font-family:'DM Sans',sans-serif;color:var(--text);min-height:100vh;transition:background .2s,color .2s;}
.navbar{width:100%;padding:16px 4%;display:flex;align-items:center;justify-content:space-between;position:fixed;top:0;z-index:999;backdrop-filter:blur(6px);transition:background .3s;}
.logo{font-size:24px;font-weight:900;letter-spacing:1px;color:var(--accent);display:flex;align-items:center;gap:8px;text-decoration:none;transition:.3s;}
.logo:hover{transform:scale(1.02);}
.theme-btn{background:var(--card);border:1px solid var(--border);color:var(--text);padding:8px 16px;border-radius:10px;font-family:'DM Sans',sans-serif;font-weight:800;font-size:13px;cursor:pointer;transition:.2s;}
.theme-btn:hover{border-color:var(--accent);color:var(--accent);}
.hero-container{width:100%;max-width:722px;margin:auto;padding:86px 16px 40px;}
.watch-notice{margin:12vh auto 0;background:var(--card);border:1px solid var(--border);border-radius:14px;padding:32px 16px;text-align:center}
.watch-notice h1{font-size:22px;line-height:1.4}
.watch-notice a{display:inline-block;margin-top:20px;padding:12px 24px;background:var(--accent);color:#fff;text-decoration:none;border-radius:8px;font-weight:bold}
#toast{visibility:hidden;min-width:200px;background:var(--accent);color:#fff;text-align:center;border-radius:10px;padding:12px 18px;position:fixed;right:20px;bottom:20px;z-index:9999;font-size:13px;font-weight:800;box-shadow:0 10px 30px rgba(0,0,0,.45);}
#toast.show{visibility:visible;animation:fi .35s,fo .35s 2.4s;}
@keyframes fi{from{opacity:0;transform:translateY(12px);}to{opacity:1;transform:translateY(0);}}
@keyframes fo{from{opacity:1;transform:translateY(0);}to{opacity:0;transform:translateY(12px);}}
@media(max-width:768px){.logo{font-size:20px;}}
@media(max-width:500px){.hero-container{padding:76px 10px 30px;}}
</style>
__PLAYER_CSS__
</head>
<body>
<div class="navbar">
    <a href="/" class="logo watch-brand" aria-label="YourX home">__BRAND_MARKUP__</a>
    <button class="theme-btn" id="theme-btn">Theme</button>
</div>
<div class="hero-container">
__PLAYER_CARD__
</div>
<div id="toast">Link Copied!</div>

<script>
document.getElementById('theme-btn').addEventListener('click',toggleThemeFixed);
function showToast(msg){
    var t=document.getElementById('toast');
    if(!t)return;
    t.textContent=msg||'Link Copied!';
    t.classList.add('show');
    setTimeout(function(){t.classList.remove('show');},2800);
}
__PLAYER_JS__
</script>
</body></html>"""


_WATCH_JS = """
inlinePlayerInitWatch(__WATCH_CONFIG__);
document.addEventListener('DOMContentLoaded',function(){
if(window.Telegram&&window.Telegram.WebApp&&typeof window.Telegram.WebApp.initData==='string'&&window.Telegram.WebApp.initData.length>0){
    try{window.Telegram.WebApp.ready();window.Telegram.WebApp.expand();}catch(_){}
    inlinePlayerAdaptCopyButton();
}
},{once:true});
"""


def _watch_page(title, body, config=None, *, public=False):
    script = ""
    if config is not None:
        config_json = json.dumps(config).replace("<", "\\u003c")
        script = _WATCH_JS.replace("__WATCH_CONFIG__", config_json)
    slots = {
        "__HEADING__": title,
        "__TELEGRAM_SCRIPT__": "" if public or config is None else '<script defer src="https://telegram.org/js/telegram-web-app.js"></script>',
        "__THEME_JS__": tag("theme.js"),
        "__BASE_STYLES__": tag("tokens.css"),
        "__BRAND_MARKUP__": BRAND_MARKUP,
        "__FAVICON_LINKS__": FAVICON_LINKS,
        "__PLAYER_CSS__": tag("player.css") + tag("player.js") if config is not None else "",
        "__PLAYER_CARD__": body,
        "__PLAYER_JS__": script,
    }
    return re.sub(r"__[A-Z_]+__", lambda match: slots.get(match[0], match[0]), _WATCH_TEMPLATE)


def _notice(message, src=None):
    action = f'<a href="{html.escape(src, quote=True)}">Download Direct</a>' if src else ""
    title = html.escape(message)
    return _watch_page(title, f'<main class="watch-notice"><h1>{title}</h1>{action}</main>')


async def media_watch(message_id, query="", *, public=False):
    try:
        info = await get_media_info(message_id)

        if not info:
            return _notice("File not found")

        TGCustomYield.warm_media_session(getattr(info, "file_id_obj", None))

        path = 'share/download' if public else 'download'
        src = urllib.parse.urljoin(URL, f'{path}/{message_id}')
        if query:
            src += f'?{query}'
        mime = media_mime(info)

        if mime.split('/')[0].strip() == 'video':
            qs = urllib.parse.parse_qs(query or "")
            raw_name = info.file_name or "YourX Movie"
            watch_config = {
                "mid": int(message_id),
                "e": (qs.get("e") or [""])[0],
                "s": (qs.get("s") or [""])[0],
                "fileId": "",
                "downloadUrl": src,
                "switches": None,
            }
            raw_fid = getattr(info, "file_id", None)
            if raw_fid and not public:
                try:
                    from database.files import get_files_by_ids
                    from database.metadata import unpack_new_file_id
                    from web.playback import _switches_for
                    origin_fid = unpack_new_file_id(raw_fid)
                    if origin_fid:
                        watch_config["fileId"] = origin_fid
                        switches, docs = await asyncio.gather(
                            _switches_for(origin_fid),
                            get_files_by_ids([origin_fid], include_copies=False, projection={"file_name": 1}),
                        )
                        if switches and switches.get("group"):
                            watch_config["switches"] = switches
                        if docs and docs[0].get("file_name"):
                            raw_name = docs[0]["file_name"]
                except Exception:
                    logger.debug("watch switches lookup skipped", exc_info=True)

            fn = html.escape(raw_name)
            card_html = build_player_card_html(mode="watch", title=fn, src=html.escape(src, quote=True), mime_type=html.escape(mime, quote=True))
            return _watch_page(f"Watch {fn}", card_html, watch_config, public=public)

        return _notice("This file cannot be played in the browser", src)
    except Exception:
        logger.exception("Could not prepare watch page")
        return _notice("Could not load this video. Please try again.")
