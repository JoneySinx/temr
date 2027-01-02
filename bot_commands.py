"""Telegram's default command menu, refreshed when the bot starts.

The menu only advertises commands; handlers and the global admin guard remain
responsible for authorization. Keep this list in sync with plugin handlers.
"""
import asyncio
import logging

from pyrogram import filters
from pyrogram.errors import FloodWait
from pyrogram.types import BotCommand

from info import ADMINS
from media_queue import flood_wait_seconds

logger = logging.getLogger(__name__)

# Keep configured IDs numeric and give the filter its own copy.
ADMIN_FILTER = filters.user([*ADMINS])

# Commands use lowercase letters, digits and underscores as Telegram requires.
# The maintenance tools under plugins/temp are loaded by the plugin loader too.
BOT_COMMANDS = (
    ("start", "Start the bot and open the menu"),
    ("id", "Show user, chat or replied message IDs"),
    ("stats", "Show library and database statistics"),
    ("mode", "Choose the bot search collection"),
    ("sendall", "Turn group Send All buttons on or off"),
    ("send_all", "Alias for the Send All setting"),
    ("sync_master", "Sync missing files into the All catalog"),
    ("link", "Public link for replied media (24h, or /link 2h)"),
    ("delete", "Move matching collection files to Recycle Bin"),
    ("delete_all", "Move a collection to Recycle Bin after confirmation"),
    ("settings", "Open settings in a group (group admins)"),
    ("search", "Turn group search on or off (group admins)"),
    ("check_db", "Inspect or copy a database in private chat"),
    ("cancel", "Cancel a pending database operation in private chat"),
    ("repair_library", "Repair new files or retry previous failures"),
    ("restart", "Restart the bot"),
)


async def sync_command_menu(client):
    """Update the default menu without holding startup hostage to Telegram.

    A temporary failure is retried with capped backoff until successful or
    the task is cancelled during shutdown. Telegram FloodWait is respected.
    """
    attempts = 0
    while True:
        attempts += 1
        try:
            commands = [BotCommand(name, description) for name, description in BOT_COMMANDS]
            ok = await asyncio.wait_for(client.set_bot_commands(commands), timeout=20)
            if not ok:
                raise RuntimeError("Telegram did not confirm the command menu update")
            logger.info("Telegram command menu updated (%s commands)", len(commands))
            return
        except FloodWait as exc:
            delay = flood_wait_seconds(exc)
            logger.warning("Command menu rate-limited; retrying in %ss", delay)
        except Exception as exc:
            delay = min(30 * (2 ** min(attempts - 1, 4)), 300)
            logger.warning("Could not update Telegram command menu: %s; retrying in %ss", exc, delay)
        await asyncio.sleep(delay)
