from temr.web.resources import read_template
import re
import asyncio, urllib.parse, html, json, logging
from temr.config import URL
from temr.web.utils.custom_dl import TGCustomYield
from temr.web.utils.media_info import get_media_info, media_mime
from temr.web.brand import BRAND_MARKUP, BRAND_CSS, FAVICON_LINKS
from temr.web.theme import THEME_JS, THEME_TOKENS, WATCH_SKIN
from temr.web.player_assets import PLAYER_CSS, PLAYER_JS, build_player_card_html

logger = logging.getLogger(__name__)

_WATCH_TEMPLATE = read_template("render_template-watch_template.js")


_WATCH_JS = (
    PLAYER_JS
    + """
inlinePlayerInitWatch(__WATCH_CONFIG__);
document.addEventListener('DOMContentLoaded',function(){
if(window.Telegram&&window.Telegram.WebApp&&typeof window.Telegram.WebApp.initData==='string'&&window.Telegram.WebApp.initData.length>0){
    try{window.Telegram.WebApp.ready();window.Telegram.WebApp.expand();}catch(_){}
    inlinePlayerAdaptCopyButton();
}
},{once:true});
"""
)


def _watch_page(title, body, config=None, *, public=False):
    script = ""
    if config is not None:
        config_json = json.dumps(config).replace("<", "\\u003c")
        script = _WATCH_JS.replace("__WATCH_CONFIG__", config_json)
    slots = {
        "__HEADING__": title,
        "__TELEGRAM_SCRIPT__": ""
        if public or config is None
        else '<script defer src="https://telegram.org/js/telegram-web-app.js"></script>',
        "__THEME_JS__": THEME_JS,
        "__THEME_TOKENS__": THEME_TOKENS,
        "__WATCH_SKIN__": WATCH_SKIN,
        "__BRAND_CSS__": BRAND_CSS,
        "__BRAND_MARKUP__": BRAND_MARKUP,
        "__FAVICON_LINKS__": FAVICON_LINKS,
        "__PLAYER_CSS__": PLAYER_CSS if config is not None else "",
        "__PLAYER_CARD__": body,
        "__PLAYER_JS__": script,
    }
    return re.sub(
        r"__[A-Z_]+__", lambda match: slots.get(match[0], match[0]), _WATCH_TEMPLATE
    )


def _notice(message, src=None):
    action = (
        f'<a href="{html.escape(src, quote=True)}">Download Direct</a>' if src else ""
    )
    title = html.escape(message)
    return _watch_page(
        title, f'<main class="watch-notice"><h1>{title}</h1>{action}</main>'
    )


async def media_watch(message_id, query="", *, public=False):
    try:
        info = await get_media_info(message_id)

        if not info:
            return _notice("File not found")

        TGCustomYield.warm_media_session(getattr(info, "file_id_obj", None))

        path = "share/download" if public else "download"
        src = urllib.parse.urljoin(URL, f"{path}/{message_id}")
        if query:
            src += f"?{query}"
        mime = media_mime(info)

        if mime.split("/")[0].strip() == "video":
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
                    from temr.database.ia_filterdb import (
                        unpack_new_file_id,
                        get_files_by_ids,
                    )
                    from temr.web.search_api import _switches_for

                    origin_fid = unpack_new_file_id(raw_fid)
                    if origin_fid:
                        watch_config["fileId"] = origin_fid
                        switches, docs = await asyncio.gather(
                            _switches_for(origin_fid),
                            get_files_by_ids(
                                [origin_fid],
                                include_copies=False,
                                projection={"file_name": 1},
                            ),
                        )
                        if switches and switches.get("group"):
                            watch_config["switches"] = switches
                        if docs and docs[0].get("file_name"):
                            raw_name = docs[0]["file_name"]
                except Exception:
                    logger.debug("watch switches lookup skipped", exc_info=True)

            fn = html.escape(raw_name)
            card_html = build_player_card_html(
                mode="watch",
                title=fn,
                src=html.escape(src, quote=True),
                mime_type=html.escape(mime, quote=True),
            )
            return _watch_page(f"Watch {fn}", card_html, watch_config, public=public)

        return _notice("This file cannot be played in the browser", src)
    except Exception:
        logger.exception("Could not prepare watch page")
        return _notice("Could not load this video. Please try again.")
