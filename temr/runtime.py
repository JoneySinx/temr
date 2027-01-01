import logging
import asyncio
import sys
import signal
import os
import time
import math
from typing import Union, AsyncGenerator
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

try:
    import uvloop

    asyncio.set_event_loop_policy(uvloop.EventLoopPolicy())
except ImportError:
    pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler()],
)
_pyro_level = getattr(
    logging, os.environ.get("PYROGRAM_LOG_LEVEL", "WARNING").upper(), logging.WARNING
)
logging.getLogger("pyrogram").setLevel(_pyro_level)
logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
logging.getLogger("aiohttp.server").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)

from aiohttp import web
from temr.media.queue import MediaQueue
from pyrogram.raw.functions.messages import SendMedia, SendMultiMedia
from pyrogram import Client, types, filters, StopPropagation
from pyrogram.errors import (
    FloodWait,
    BadMsgNotification,
    InternalServerError,
    ServiceUnavailable,
    AuthKeyUnregistered,
    AuthKeyInvalid,
    AuthKeyDuplicated,
    SessionRevoked,
    SessionExpired,
)
from pyrogram.handlers import MessageHandler, CallbackQueryHandler
from pyrogram.storage import SQLiteStorage
from temr.web.app import create_app
from temr.web.search_api import start_group_scan, stop_group_scan
from temr.web.stream_routes import is_message_streaming, STREAM_IDLE_GRACE
from temr.config import (
    API_ID,
    API_HASH,
    BOT_TOKEN,
    PORT,
    ADMINS,
    is_bot_admin,
    LOG_CHANNEL,
    BIN_CHANNEL,
    TIME_ZONE,
    STARTUP_GROUP_SCAN,
    PROXY,
    SESSION_STRING,
    SESSION_DIR,
    AUTH_RETRY_ATTEMPTS,
    AUTH_RETRY_DELAY,
)
from temr.common import temp
from temr.database.users_chats_db import db
from temr.database.ia_filterdb import (
    client as media_client,
    ensure_indexes,
    sync_master_collection,
    master_needs_backfill,
)
from temr.telegram.plugins.commands import (
    ACCESS_DENIED,
    load_send_all_setting,
    load_search_mode,
)
from temr.telegram.commands import sync_command_menu
from temr.media.security import init_secret


async def admin_message_guard(client, message):
    user = getattr(message, "from_user", None)
    if user and is_bot_admin(user.id, ADMINS):
        return
    # Only /start needs a visible reply; silently ignore other unsolicited input.
    if await (filters.command("start") & filters.incoming)(client, message):
        try:
            await message.reply(ACCESS_DENIED)
        except Exception:
            logger.warning("Could not send access-denied reply", exc_info=True)
    raise StopPropagation


async def admin_callback_guard(client, query):
    user = getattr(query, "from_user", None)
    if user and is_bot_admin(user.id, ADMINS):
        return
    try:
        await query.answer(ACCESS_DENIED, show_alert=True)
    except Exception:
        logger.warning("Could not answer unauthorized callback", exc_info=True)
    raise StopPropagation


async def ban_check_middleware(client, message):
    uid = message.from_user.id if message.from_user else None
    cid = message.chat.id if message.chat else None
    if (uid and int(uid) in temp.BANNED_USERS) or (
        cid and int(cid) in temp.BANNED_CHATS
    ):
        # Banned non-admins should receive the same /start response while all
        # other banned traffic remains blocked as before.
        if (
            uid
            and not is_bot_admin(uid, ADMINS)
            and await (filters.command("start") & filters.incoming)(client, message)
        ):
            try:
                await message.reply(ACCESS_DENIED)
            except Exception:
                logger.warning("Could not send access-denied reply", exc_info=True)
        raise StopPropagation


async def process_expired_delete_tasks(bot):
    cursor = await db.get_expired_delete_tasks()

    async for task in cursor:
        chat_id = task["chat_id"]
        message_id = task["message_id"]

        if chat_id == BIN_CHANNEL and is_message_streaming(message_id):
            await db.add_to_delete_queue(chat_id, message_id, STREAM_IDLE_GRACE)
            continue

        try:
            await bot.delete_messages(chat_id, message_id)
        except FloodWait as fw:
            logger.warning(f"auto_delete FloodWait {fw.value}s")
            await asyncio.sleep(fw.value)
            break
        except Exception as tg_err:
            d_at = task.get("delete_at")
            if isinstance(d_at, datetime):
                # PyMongo may return naive UTC or timezone-aware datetimes.
                deadline = (
                    d_at.replace(tzinfo=timezone.utc)
                    if d_at.utcoffset() is None
                    else d_at.astimezone(timezone.utc)
                )
                too_old = (
                    datetime.now(timezone.utc) - deadline
                ).total_seconds() > 86400
            else:
                too_old = False
            if not too_old:
                logger.warning(
                    f"auto_delete failed in {chat_id}/{message_id}, will retry: {tg_err}"
                )
                continue
            logger.error(f"auto_delete giving up on {chat_id}/{message_id}: {tg_err}")

        await db.remove_from_delete_queue(chat_id, message_id)


async def auto_delete_worker(bot):
    while True:
        try:
            await process_expired_delete_tasks(bot)
        except Exception as e:
            logger.error(f"Error in auto_delete_worker loop: {e}")

        await asyncio.sleep(15)


# Space out indexing batches across consecutive jobs in this process. Telegram
# does not publish a fixed limit, so this reduces load rather than guaranteeing
# that FloodWait will never occur.
def _index_request_interval():
    try:
        value = float(os.environ.get("INDEX_REQUEST_INTERVAL", "4"))
        if not math.isfinite(value) or not 0.1 <= value <= 60:
            raise ValueError
        return value
    except ValueError:
        logger.warning("Invalid INDEX_REQUEST_INTERVAL; using 4 seconds")
        return 4.0


INDEX_REQUEST_INTERVAL = _index_request_interval()
INDEX_FETCH_SIZE = 100


async def _pace_index_requests(client):
    loop = asyncio.get_running_loop()
    last = getattr(client, "_index_last_request_at", None)
    if last is not None:
        while not temp.CANCEL:
            delay = INDEX_REQUEST_INTERVAL - (loop.time() - last)
            if delay <= 0:
                break
            # Check cancellation regularly instead of waiting the full interval.
            await asyncio.sleep(min(delay, 1.0))
    client._index_last_request_at = loop.time()


class Bot(Client):
    async def invoke(
        self, query, retries=None, timeout=None, sleep_threshold=None, **kwargs
    ):
        invoke = super().invoke
        if not isinstance(query, (SendMedia, SendMultiMedia)):
            return await invoke(query, retries, timeout, sleep_threshold, **kwargs)
        peer = query.peer
        key = (
            type(peer),
            getattr(peer, "channel_id", None)
            or getattr(peer, "chat_id", None)
            or getattr(peer, "user_id", None),
        )
        # Handle short waits centrally instead of sleeping inside each RPC.
        return await self.media_queue.send(
            key,
            lambda: invoke(query, retries, timeout, 0, **kwargs),
            max_wait=15 if sleep_threshold is None else sleep_threshold,
        )

    def __init__(self):
        self.media_queue = MediaQueue()
        has_persistent_dir = bool(SESSION_DIR or os.path.isdir("/data"))
        session_dir = SESSION_DIR or ("/data" if os.path.isdir("/data") else ".")
        use_mongo_session = not SESSION_STRING and not has_persistent_dir
        if has_persistent_dir:
            try:
                os.makedirs(session_dir, exist_ok=True)
            except OSError as e:
                logger.error(f"SESSION_DIR is not writable ({session_dir}): {e}")
                raise
        if SESSION_STRING:
            logger.info("📁 Telegram session: using SESSION_STRING")
        elif has_persistent_dir:
            session_file = os.path.join(session_dir, "Auto_Filter_Bot.session")
            logger.info(
                "📁 Telegram session directory: %s (existing session: %s)",
                session_dir,
                os.path.exists(session_file),
            )
        else:
            logger.info(
                "📁 Telegram session: using MongoDB persistence (no /data volume needed)"
            )
        super().__init__(
            name="Auto_Filter_Bot",
            api_id=API_ID,
            api_hash=API_HASH,
            bot_token=BOT_TOKEN,
            plugins={"root": "temr.telegram.plugins"},
            workdir=session_dir,
            proxy=PROXY or None,
            session_string=SESSION_STRING or None,
            in_memory=True if use_mongo_session else None,
        )
        # Install before connecting so no plugin can process an update first.
        self.add_handler(MessageHandler(admin_message_guard), group=-2)
        self.add_handler(CallbackQueryHandler(admin_callback_guard), group=-2)
        self._use_mongo_session = use_mongo_session
        self._runner = None
        self._delete_task = None
        self._command_menu_task = None

    async def _start_web(self):
        if getattr(self, "_runner", None):
            return
        temp.START_TIME = time.time()
        self._runner = web.AppRunner(create_app(), access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, "0.0.0.0", PORT).start()
        logger.info(f"🌐 Web Server & Mini App Stream Live on Port {PORT}")

    async def _start_telegram(self):
        fast_attempts = max(1, AUTH_RETRY_ATTEMPTS)
        configured_plugins = getattr(self, "plugins", None)
        use_mongo = getattr(self, "_use_mongo_session", False)
        loaded_from_db = False
        if use_mongo:
            saved_session = await db.get_bot_session(BOT_TOKEN)
            if saved_session:
                try:
                    self.session_string = saved_session
                    self.storage = SQLiteStorage(
                        self.name,
                        workdir=self.workdir,
                        session_string=saved_session,
                        in_memory=True,
                    )
                    loaded_from_db = True
                    logger.info("📁 Loaded saved Telegram session from MongoDB")
                except Exception as e:
                    logger.warning(
                        f"Saved Telegram session invalid, generating fresh session: {e}"
                    )
                    self.session_string = None
                    self.storage = SQLiteStorage(
                        self.name, workdir=self.workdir, in_memory=True
                    )
                    await db.delete_bot_session(BOT_TOKEN)

        attempt = 0
        while True:
            attempt += 1
            if attempt > 1:
                groups = getattr(getattr(self, "dispatcher", None), "groups", {}) or {}
                handlers_loaded = any(
                    group >= 0 and handlers for group, handlers in groups.items()
                )
                self.plugins = None if handlers_loaded else configured_plugins
            try:
                await super().start()
                if use_mongo and not loaded_from_db:
                    try:
                        exported = await self.export_session_string()
                        if await db.save_bot_session(BOT_TOKEN, exported):
                            logger.info(
                                "💾 Saved Telegram session to MongoDB for future restarts"
                            )
                    except Exception as e:
                        logger.warning(f"Could not export/save Telegram session: {e}")
                temp.BOT = self
                temp.BOT_READY = True
                logger.info("✅ Telegram client connected; media APIs are live")
                return
            except (
                AuthKeyUnregistered,
                AuthKeyInvalid,
                AuthKeyDuplicated,
                SessionRevoked,
                SessionExpired,
            ) as e:
                if not (use_mongo and loaded_from_db):
                    raise
                logger.warning(
                    f"Saved MongoDB Telegram session expired/rejected ({e}); creating a fresh session"
                )
                loaded_from_db = False
                self.session_string = None
                self.storage = SQLiteStorage(
                    self.name, workdir=self.workdir, in_memory=True
                )
                await db.delete_bot_session(BOT_TOKEN)
            except FloodWait as e:
                wait = max(30, int(getattr(e, "value", 0) or 0))
                logger.error(
                    "Telegram FloodWait during startup: waiting %ss before retry %s. "
                    "Web is still up; do not redeploy repeatedly.",
                    wait,
                    attempt,
                )
                await asyncio.sleep(wait)
            except (
                TimeoutError,
                OSError,
                BadMsgNotification,
                InternalServerError,
                ServiceUnavailable,
            ) as e:
                detail = str(e) or repr(e)
                delay = (
                    max(5, AUTH_RETRY_DELAY * attempt)
                    if attempt < fast_attempts
                    else 300
                )
                logger.error(
                    "Telegram authorization attempt %s failed: %s. "
                    "This is a Telegram/network failure; web stays healthy and "
                    "will retry in %ss. Do not redeploy repeatedly.",
                    attempt,
                    detail,
                    delay,
                )
                await asyncio.sleep(delay)
            finally:
                self.plugins = configured_plugins

    async def start(self):
        self._stopped = False
        try:
            await init_secret()
        except Exception as e:
            logger.error(f"Stream secret load failed (will retry after DB sync): {e}")

        await self._start_web()

        await self._start_telegram()

        # Telegram menu updates run separately so a temporary API failure or
        # FloodWait cannot block database initialization or the web app.
        self._command_menu_task = asyncio.create_task(sync_command_menu(self))

        failed_indexes = await ensure_indexes()
        await db._ensure_indexes()
        try:
            await load_send_all_setting()
        except Exception as e:
            logger.warning(f"Could not load Send All setting: {e}; keeping default ON")
        try:
            await load_search_mode()
        except Exception as e:
            logger.warning(f"Could not load search mode: {e}; keeping default MASTER")
        try:
            await init_secret()
        except Exception as e:
            logger.error(f"Stream secret load failed: {e}")
        if failed_indexes:
            logger.warning(
                "Database started with index errors: %s", ", ".join(failed_indexes)
            )
        else:
            logger.info("Database startup checks complete")

        try:
            if await master_needs_backfill():
                logger.info(
                    "🌟 Master is empty but source collections have files — starting one-time backfill"
                )

                async def _master_backfill():
                    try:
                        await sync_master_collection()
                    except Exception:
                        logger.exception("Startup Master backfill failed")

                self._master_sync_task = asyncio.create_task(_master_backfill())
        except Exception:
            logger.exception("Could not schedule Master backfill")

        try:
            b_users, b_chats = await db.get_banned()
            temp.BANNED_USERS = {int(x) for x in b_users}
            temp.BANNED_CHATS = {int(x) for x in b_chats}
            logger.info(
                f"✅ Loaded {len(temp.BANNED_USERS)} banned users and {len(temp.BANNED_CHATS)} banned chats"
            )
        except Exception as e:
            logger.error(f"Error loading banned list: {e}")

        async def ban_check_cb_middleware(client, query):
            uid = query.from_user.id if query.from_user else None
            cid = (
                query.message.chat.id
                if getattr(query, "message", None) and query.message.chat
                else None
            )
            if (uid and int(uid) in temp.BANNED_USERS) or (
                cid and int(cid) in temp.BANNED_CHATS
            ):
                try:
                    await query.answer("❌ Access denied.", show_alert=True)
                except Exception:
                    pass
                raise StopPropagation

        self.add_handler(MessageHandler(ban_check_middleware), group=-1)
        self.add_handler(CallbackQueryHandler(ban_check_cb_middleware), group=-1)
        logger.info("🛡️ Global Security Guard Activated")

        local_tz = ZoneInfo(TIME_ZONE)

        def build_status_msg():
            now = datetime.now(local_tz)
            return (
                "🤖 <b>Bot Restarted!</b>\n\n"
                "<blockquote>"
                f"📅 <b>Date:</b> {now.strftime('%d %B %Y')}\n"
                f"🕐 <b>Time:</b> {now.strftime('%I:%M:%S %p')}\n"
                f"🌏 <b>Timezone:</b> {TIME_ZONE}"
                "</blockquote>"
            )

        if os.path.exists("restart.txt"):
            try:
                with open("restart.txt", "r") as f:
                    content = f.read().strip().split()
                    if len(content) == 2:
                        chat_id, msg_id = map(int, content)
                        await self.edit_message_text(
                            chat_id=chat_id, message_id=msg_id, text=build_status_msg()
                        )
            except Exception as e:
                logger.error(f"Restart message error: {e}")
            finally:
                try:
                    os.remove("restart.txt")
                except:
                    pass

        temp.BOT = self
        me = await self.get_me()
        temp.U_NAME = me.username

        if STARTUP_GROUP_SCAN:
            try:
                if start_group_scan():
                    logger.info("🗂️ Startup group scan scheduled in background")
            except Exception as e:
                logger.error(f"Could not schedule startup group scan: {e}")
        else:
            logger.info(
                "🗂️ Startup group scan disabled (set STARTUP_GROUP_SCAN=true to enable)"
            )

        self._delete_task = asyncio.create_task(auto_delete_worker(self))
        logger.info("⏳ Persistent Auto-Delete RAM Guard Activated")

        startup_msg = build_status_msg()

        async def _safe_send(admin_id):
            try:
                await self.send_message(admin_id, startup_msg)
            except FloodWait as e:
                await asyncio.sleep(e.value)
                try:
                    await self.send_message(admin_id, startup_msg)
                except Exception:
                    logger.warning("Startup DM retry failed", exc_info=True)
            except Exception:
                pass

        await asyncio.gather(*[_safe_send(aid) for aid in ADMINS])

        if LOG_CHANNEL:
            try:
                await self.send_message(
                    LOG_CHANNEL,
                    f"<b>⚡ {me.mention} System Rebuilt & Synced Successfully on {TIME_ZONE}! 🚀</b>",
                )
            except Exception as e:
                logger.warning(f"Failed to send log to LOG_CHANNEL: {e}")

        logger.info(f"@{me.username} is Smoothly Operational!")

    async def stop(self, *args):
        if not hasattr(self, "_stop_lock"):
            self._stop_lock = asyncio.Lock()
        async with self._stop_lock:
            await self._shutdown()

    async def _shutdown(self):
        if getattr(self, "_stopped", False):
            return
        self._stopped = True
        logger.info("Initiating Graceful Shutdown Pipeline...")
        temp.BOT_READY = False

        if getattr(self, "_runner", None):
            await self._runner.cleanup()
            self._runner = None
            logger.info("✅ Web App Runner Cleaned Up")

        if getattr(self, "_master_sync_task", None):
            self._master_sync_task.cancel()
            await asyncio.gather(self._master_sync_task, return_exceptions=True)
            self._master_sync_task = None
        await stop_group_scan()

        if getattr(self, "_command_menu_task", None):
            self._command_menu_task.cancel()
            try:
                await self._command_menu_task
            except asyncio.CancelledError:
                pass
            self._command_menu_task = None

        if getattr(self, "_delete_task", None):
            self._delete_task.cancel()
            try:
                await self._delete_task
            except asyncio.CancelledError:
                pass
            logger.info("✅ Auto-Delete Engine Flushed & Stopped")

        if getattr(self, "is_connected", False):
            await super().stop()
        logger.info("System Halted Gracefully. All Memory Freed ✅")

    async def iter_messages(
        self, chat_id: Union[int, str], limit: int, offset: int = 0
    ) -> AsyncGenerator["types.Message", None]:
        current = offset
        waits = 0
        while current < limit:
            if temp.CANCEL:
                return
            diff = min(INDEX_FETCH_SIZE, limit - current)
            try:
                await _pace_index_requests(self)
                if temp.CANCEL:
                    return
                # Reply chains are not needed for indexing and trigger extra API calls.
                messages = await self.get_messages(
                    chat_id, list(range(current + 1, current + diff + 1)), replies=0
                )
                # Leave a gap after the response too, including after Telegram's
                # internal FloodWait sleep, before starting the next batch.
                self._index_last_request_at = asyncio.get_running_loop().time()
                waits = 0
            except FloodWait as exc:
                if waits >= 3:
                    raise
                waits += 1
                logger.warning(
                    "Index fetch paused for %ss at offset %s", exc.value, current
                )
                for _ in range(int(exc.value) + 1):
                    if temp.CANCEL:
                        return
                    await asyncio.sleep(1)
                continue
            except Exception:
                logger.exception("Error fetching indexing messages")
                raise
            for message in messages:
                if message is not None:
                    yield message
            current += diff


async def main():
    bot = Bot()
    bot.shutdown_requested = asyncio.Event()
    bot.restart_requested = False

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, bot.shutdown_requested.set)
        except NotImplementedError:
            pass

    try:
        await bot.start()
        await bot.shutdown_requested.wait()
    finally:
        try:
            await bot.stop()
        finally:
            # Both pools are shared for the process lifetime, including bot restarts.
            await asyncio.gather(media_client.close(), db.client.close())
    if bot.restart_requested:
        os.execl(sys.executable, sys.executable, "-m", "temr")


def run():
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Process Interrupted Externally.")
