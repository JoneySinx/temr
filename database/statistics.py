"""Shared counts for the Telegram and web dashboards."""
import asyncio
import logging
from typing import NamedTuple

from database.recycle import recycle_file_count
from database.store import (
    db_count_documents,
    get_directory_counts,
    get_post_category_counts,
)
from database.users_chats_db import db

logger = logging.getLogger(__name__)


class Snapshot(NamedTuple):
    files: dict
    users: int
    directory: tuple
    posts: tuple
    deleted: int | None


async def count_or(query, default=0):
    try:
        return await query
    except Exception:
        logger.warning("Could not load a dashboard counter", exc_info=True)
        return default


async def snapshot():
    files, users, directory, posts, deleted = await asyncio.gather(
        count_or(db_count_documents(), {}),
        count_or(db.total_users_count()),
        count_or(get_directory_counts(), (0,) * 4),
        count_or(get_post_category_counts(), (0,) * 5),
        count_or(recycle_file_count(), None),
    )
    return Snapshot(files if isinstance(files, dict) else {}, users, directory, posts, deleted)
