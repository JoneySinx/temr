import asyncio
import html
import re
import math
import logging
from lru import LRU
from pyrogram import Client, ContinuePropagation, filters, enums
from pyrogram.types import LinkPreviewOptions
from temr.telegram.keyboards import ui_button, ui_keyboard

from temr.config import MAX_BOT_RESULTS, SPELL_CHECK
from temr.common import (
    get_size,
    is_check_admin,
    temp,
    get_settings,
    save_group_settings,
)
from temr.database.ia_filterdb import get_search_results, get_db_spell_suggestions
from temr.database.users_chats_db import db
from temr.telegram.messages import script

logger = logging.getLogger(__name__)

BUTTONS = LRU(300)
SRC_TO_SHORT = {
    "master": "mst",
    "primary": "pri",
    "cloud": "cld",
    "archive": "arc",
    "all": "all",
}
SHORT_TO_SRC = {
    "mst": "master",
    "pri": "primary",
    "cld": "cloud",
    "arc": "archive",
    "all": "all",
}

SPELL_SUGGESTIONS = LRU(300)

ACTIVE_DELETE_TASKS = {}


async def is_valid_search(message):
    if not message.from_user or not message.text or message.text.startswith("/"):
        return False
    if (
        getattr(message, "forward_origin", None)
        or message.photo
        or message.video
        or message.document
    ):
        return False
    if message.entities and any(
        e.type in [enums.MessageEntityType.URL, enums.MessageEntityType.TEXT_LINK]
        for e in message.entities
    ):
        return False
    if not any(c.isalnum() for c in message.text):
        return False
    return True


async def start_auto_delete_timer(client, chat_id, message_id, delay=300):
    task_key = f"{chat_id}_{message_id}"

    previous = ACTIVE_DELETE_TASKS.pop(task_key, None)
    if previous:
        previous.cancel()
    if delay is None:
        return

    async def _delete_task():
        try:
            await asyncio.sleep(delay)
            await client.delete_messages(chat_id, message_id)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"Auto-delete runtime error: {e}")
        finally:
            if ACTIVE_DELETE_TASKS.get(task_key) is asyncio.current_task():
                ACTIVE_DELETE_TASKS.pop(task_key, None)

    task = asyncio.create_task(_delete_task())
    ACTIVE_DELETE_TASKS[task_key] = task


async def get_spell_suggestions(query, limit=5, collection_type="all"):
    return await get_db_spell_suggestions(
        query, limit=limit, collection_type=collection_type
    )


def get_filter_ui(
    search, files, total, act_src, offset, chat_id, req_id, key, next_off, delay=300
):
    list_items = [
        f"📁 <a href='https://t.me/{temp.U_NAME}?start=file_{chat_id}_{f['_id']}'>[{get_size(f['file_size'])}] {html.escape(str(f['file_name']), quote=False)}</a>"
        for f in files
    ]
    files_text = "\n\n".join(list_items)

    total_pages = math.ceil(total / MAX_BOT_RESULTS)
    curr_page = (int(offset) // MAX_BOT_RESULTS) + 1

    delay_min = max(1, round((delay or 0) / 60))

    header_bq = (
        f"<blockquote>🎬 <b>Total:</b> {total}\n📚 <b>Source:</b> {act_src.upper()}\n"
        f"📄 <b>Page:</b> {curr_page}/{total_pages}</blockquote>"
    )
    footer_bq = (
        f"<blockquote>⚠️ This message will delete in {delay_min}m.</blockquote>"
        if delay
        else ""
    )

    cap = f"{header_bq}\n\n{files_text}\n\n{footer_bq}".rstrip()

    btn = []

    act_src_lower = act_src.lower()
    act_src_short = SRC_TO_SHORT.get(act_src_lower, "all")

    nav = []
    prev_off = int(offset) - MAX_BOT_RESULTS
    if prev_off >= 0:
        nav.append(
            ui_button(
                "◀️ Prev", callback_data=f"nav_{req_id}_{key}_{prev_off}_{act_src_short}"
            )
        )

    if next_off:
        nav.append(
            ui_button(
                "Next ▶️", callback_data=f"nav_{req_id}_{key}_{next_off}_{act_src_short}"
            )
        )

    if nav:
        btn.append(nav)

    return cap, ui_keyboard(btn) if btn else None


def get_settings_markup(settings):
    s_del = "✅ ON" if settings.get("auto_delete", True) else "❌ OFF"
    s_spl = "✅ ON" if settings.get("spell_check", True) else "❌ OFF"
    buttons = [
        [ui_button(f"⏳ Auto Delete: {s_del}", callback_data="set_toggle_auto_delete")],
        [ui_button(f"🧠 Spell Check: {s_spl}", callback_data="set_toggle_spell_check")],
        [ui_button("❌ Close Panel", callback_data="close_admin_panel")],
    ]
    return ui_keyboard(buttons)


async def _settings_admin(client, event):
    actor = event.from_user
    if not actor:
        return False
    message = getattr(event, "message", None) or event
    return await is_check_admin(client, message.chat.id, actor.id)


@Client.on_message(filters.command("settings") & filters.group)
async def group_settings_panel(client, message):
    if not await _settings_admin(client, message):
        return
    settings = await get_settings(message.chat.id)
    await message.reply(
        f"⚙️ <b>Welcome to Inline Control Center!</b>\n\nConfigure settings for <b>{html.escape(message.chat.title or '')}</b> 👇",
        reply_markup=get_settings_markup(settings),
    )


@Client.on_callback_query(filters.regex(r"^set_toggle_"))
async def toggle_settings_callback(client, query):
    try:
        if not await _settings_admin(client, query):
            return await query.answer(
                "❌ Only Group Admins can tweak settings!", show_alert=True
            )
        await query.answer()

        key = query.data.removeprefix("set_toggle_")
        settings = await save_group_settings(query.message.chat.id, key)
        await query.message.edit_reply_markup(
            reply_markup=get_settings_markup(settings)
        )
    except Exception as e:
        logger.error(f"Settings Toggle Error: {e}")


@Client.on_callback_query(filters.regex(r"^close_admin_panel"))
async def close_admin_panel(client, query):
    if not await _settings_admin(client, query):
        return await query.answer(
            "Only group admins can close this panel.", show_alert=True
        )
    await query.answer()
    try:
        await query.message.delete()
    except:
        pass


@Client.on_message(filters.command("search") & filters.group)
async def search_toggle(client, message):
    if not await _settings_admin(client, message):
        return
    if len(message.command) != 2 or message.command[1].lower() not in ("on", "off"):
        return await message.reply("Usage: `/search on` or `/search off`")
    state = message.command[1].lower() == "on"
    await save_group_settings(message.chat.id, "search_enabled", state)
    await message.reply(f"✅ Search is now **{'ENABLED' if state else 'DISABLED'}**")


@Client.on_message(filters.private & filters.text & filters.incoming)
async def pm_search(client, message):
    if not await is_valid_search(message):
        raise ContinuePropagation

    settings = await get_settings(message.chat.id)
    await auto_filter(
        client, message, collection_type=temp.SEARCH_MODE, settings=settings
    )


@Client.on_message(filters.group & filters.text & filters.incoming)
async def group_search(client, message):
    if not await is_valid_search(message):
        raise ContinuePropagation
    chat_id, user_id = message.chat.id, message.from_user.id

    settings = await get_settings(chat_id)
    if not settings.get("search_enabled", True):
        return

    text_lower = message.text.lower()

    if "http" in text_lower or "t.me/" in text_lower:
        if re.search(r"(?:http|www\.|t\.me/)", text_lower):
            if not await is_check_admin(client, chat_id, user_id):
                try:
                    await message.delete()
                except:
                    pass
                msg = await message.reply(
                    "❌ External Links not allowed in Premium Group!"
                )
                await asyncio.sleep(5)
                try:
                    await msg.delete()
                except:
                    pass
                return

    await auto_filter(
        client, message, collection_type=temp.SEARCH_MODE, settings=settings
    )


async def auto_filter(client, msg, collection_type="all", settings=None):
    search = msg.text.strip()

    counts_out = {}
    files, next_offset, total, act_src = await get_search_results(
        search,
        MAX_BOT_RESULTS,
        0,
        collection_type=collection_type,
        counts_out=counts_out,
    )

    if not settings:
        settings = await get_settings(msg.chat.id)
    auto_delete = settings.get("auto_delete", True)

    if not files:
        if SPELL_CHECK and settings.get("spell_check", True):
            suggestions = await get_spell_suggestions(
                search, limit=5, collection_type=collection_type
            )
            if suggestions:
                try:
                    m = await msg.reply("🤔 Checking spelling...")
                except:
                    return
                skey = f"{m.chat.id}-{m.id}"
                SPELL_SUGGESTIONS[skey] = suggestions
                btn = [
                    [
                        ui_button(
                            f"🔍 {s[:100]}{'…' if len(s) > 100 else ''}",
                            callback_data=f"spellchk_{msg.from_user.id}_{skey}_{i}",
                        )
                    ]
                    for i, s in enumerate(suggestions)
                ]
                cap = "🤔 **Did you mean?**"
                try:
                    await m.edit_text(cap, reply_markup=ui_keyboard(btn))
                    if auto_delete:
                        await start_auto_delete_timer(
                            client, m.chat.id, m.id, delay=300
                        )
                except:
                    pass
                return

        try:
            m = await msg.reply(
                script.NOT_FILE_TXT.format(
                    msg.from_user.mention, html.escape(search, quote=False)
                )
            )
            if auto_delete:
                await start_auto_delete_timer(client, m.chat.id, m.id, delay=15)
        except:
            pass
        return

    key = f"{msg.chat.id}-{msg.id}"
    BUTTONS[key] = {"query": search, "counts": {act_src.lower(): counts_out}}

    cap, markup = get_filter_ui(
        search,
        files,
        total,
        act_src,
        0,
        msg.chat.id,
        msg.from_user.id,
        key,
        next_offset,
        delay=300 if auto_delete else 0,
    )

    try:
        res = await msg.reply(
            cap,
            reply_markup=markup,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        if auto_delete:
            await start_auto_delete_timer(client, res.chat.id, res.id, delay=300)
    except Exception as e:
        logger.error(f"Auto filter response error: {e}")


@Client.on_callback_query(filters.regex(r"^close_(?!admin_panel)"))
async def close_callback(client, query):
    try:
        parts = query.data.split("_")
        if (
            len(parts) > 1
            and parts[1].isdigit()
            and int(parts[1]) != query.from_user.id
        ):
            return await query.answer(
                "❌ You cannot close this result!", show_alert=True
            )
        await query.answer()

        chat_id = query.message.chat.id
        current_msg_id = query.message.id

        await start_auto_delete_timer(client, chat_id, current_msg_id, delay=None)

        search_key = f"{chat_id}-{current_msg_id}"
        BUTTONS.pop(search_key, None)

        msg_ids_to_clean = [current_msg_id]
        reply_id = None
        if query.message.reply_to_message:
            reply_id = query.message.reply_to_message.id
        elif getattr(query.message, "reply_to_message_id", None):
            reply_id = query.message.reply_to_message_id
        if reply_id:
            msg_ids_to_clean.append(reply_id)
            reply_key = f"{chat_id}-{reply_id}"
            BUTTONS.pop(reply_key, None)

        for k, v in list(temp.PM_FILES.items()):
            if v.get("file_msg") == current_msg_id or k == current_msg_id:
                if v.get("note_msg"):
                    msg_ids_to_clean.append(v["note_msg"])
                del temp.PM_FILES[k]
                break

        msg_ids_to_clean = [m for m in msg_ids_to_clean if m]
        cleanup = [client.delete_messages(chat_id, msg_ids_to_clean)]
        cleanup.extend(
            db.remove_from_delete_queue(chat_id, mid) for mid in msg_ids_to_clean
        )
        await asyncio.gather(*cleanup, return_exceptions=True)
    except Exception:
        try:
            await query.message.delete()
        except:
            pass


async def _edit_results(
    client, query, search, files, total, source, offset, key, next_offset, settings
):
    message = query.message
    delay = 300 if settings.get("auto_delete", True) else None
    caption, markup = get_filter_ui(
        search,
        files,
        total,
        source,
        offset,
        message.chat.id,
        query.from_user.id,
        key,
        next_offset,
        delay=delay,
    )
    await message.edit_text(
        caption,
        reply_markup=markup,
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )
    # Turning off auto-delete must also cancel a timer set by the previous page.
    await start_auto_delete_timer(client, message.chat.id, message.id, delay=delay)


@Client.on_callback_query(filters.regex(r"^spellchk_"))
async def spell_check_handler(client, query):
    answered = False
    try:
        _, req_id, skey, idx = query.data.split("_", 3)
        if int(req_id) != query.from_user.id:
            return await query.answer(
                "❌ This suggestion is not for you!", show_alert=True
            )

        if skey != f"{query.message.chat.id}-{query.message.id}":
            return await query.answer(
                "❌ This suggestion has expired, please search again.", show_alert=True
            )
        suggestions = SPELL_SUGGESTIONS.get(skey)
        if not suggestions or not idx.isdecimal() or int(idx) >= len(suggestions):
            return await query.answer(
                "❌ This suggestion has expired, please search again.", show_alert=True
            )
        suggestion = suggestions[int(idx)]

        await query.answer("🔍 Searching...", show_alert=False)
        answered = True
        counts_out = {}
        files, next_offset, total, act_src = await get_search_results(
            suggestion,
            MAX_BOT_RESULTS,
            0,
            collection_type=temp.SEARCH_MODE,
            counts_out=counts_out,
        )

        if not files:
            return await query.message.edit_text(
                "❌ This file is no longer available. Please search again."
            )

        key = f"{query.message.chat.id}-{query.message.id}"
        BUTTONS[key] = {"query": suggestion, "counts": {act_src.lower(): counts_out}}

        settings = await get_settings(query.message.chat.id)

        await _edit_results(
            client,
            query,
            suggestion,
            files,
            total,
            act_src,
            0,
            key,
            next_offset,
            settings,
        )

    except Exception as e:
        logger.error(f"Spellcheck Callback Error: {e}")
        if answered:
            return
        await query.answer("❌ Error during search!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^nav_"))
async def pagination_handler(client, query):
    try:
        data = query.data.split("_")
        req, key = data[1], data[2]
        if int(req) != query.from_user.id:
            return await query.answer("❌ Not for you!", show_alert=True)
    except:
        return await query.answer("❌ Error!", show_alert=True)

    entry = BUTTONS.get(key)
    if not entry:
        return await query.answer("❌ Search Expired!", show_alert=True)
    if entry.get("loading"):
        return await query.answer("Loading…")
    try:
        offset, coll_type = int(data[3]), SHORT_TO_SRC[data[4]]
        if offset < 0:
            raise ValueError
    except (IndexError, KeyError, ValueError):
        return await query.answer("Please search again.", show_alert=True)

    entry["loading"] = True
    try:
        await query.answer()
        search = entry["query"]
        counts = {}
        files, next_off, total, act_src = await get_search_results(
            search,
            MAX_BOT_RESULTS,
            offset,
            collection_type=coll_type,
            cached_counts=entry["counts"].get(coll_type),
            counts_out=counts,
        )
        if not files:
            # The library changed after the buttons were rendered. Rebuild page one.
            entry["counts"].pop(coll_type, None)
            if offset:
                offset, counts = 0, {}
                files, next_off, total, act_src = await get_search_results(
                    search,
                    MAX_BOT_RESULTS,
                    offset,
                    collection_type=coll_type,
                    counts_out=counts,
                )
            if not files:
                await query.message.edit_text(
                    "No matching files remain. Please search again."
                )
                return
        if counts:
            entry["counts"][coll_type] = counts
        settings = await get_settings(query.message.chat.id)
        await _edit_results(
            client,
            query,
            search,
            files,
            total,
            act_src,
            offset,
            key,
            next_off,
            settings,
        )
    except Exception:
        logger.exception("Pagination delivery failed")
    finally:
        entry.pop("loading", None)
