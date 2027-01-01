import asyncio
import os

from lru import LRU

from database.group_search import invalidate_group_tag_cache
from database.recent import invalidate_recent
from info import MAX_THUMB_CACHE

MAX_CACHE = MAX_THUMB_CACHE
thumb_semaphore = asyncio.Semaphore(15)
thumb_cache = LRU(MAX_CACHE)


# Opt in on larger deployments. A speculative page can trigger many Telegram reads.
_PREFETCH_NEXT_PAGE = os.getenv("PREFETCH_NEXT_PAGE", "false").lower() in ("1", "true", "yes")
_prefetch_pending = set()
PREFETCH_CACHE = LRU(40)
TRENDING_CACHE = LRU(40)
TRENDING_CACHE_TTL = 300
epoch = 0


def _invalidate_search_caches():
    global epoch
    epoch += 1
    invalidate_recent()
    PREFETCH_CACHE.clear()
    TRENDING_CACHE.clear()
    _master_pages.clear()
    _GH_CACHE.clear()
    _SIB_CACHE.clear()
    invalidate_group_tag_cache()


_SIB_CACHE = LRU(256)
_SIB_TTL = 300


_GH_CACHE = LRU(64)
_GH_TTL = 60


_MASTER_SEARCH_TTL = 60
_master_pages = LRU(32)
_master_pending = {}
