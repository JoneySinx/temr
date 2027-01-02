"""Per-client pacing for Telegram media RPCs. No worker tasks to shut down."""
import asyncio
from contextvars import ContextVar
from time import monotonic

from pyrogram.errors import FloodWait

_background = ContextVar("background_media", default=False)


def flood_wait_seconds(error: FloodWait) -> int:
    """Telegram may omit the wait value or send it as text."""
    try:
        return max(1, int(error.value or 0))
    except ValueError:
        return 1


async def background_send(method, **kwargs):
    token = _background.set(True)
    try:
        return await method(**kwargs)
    finally:
        _background.reset(token)


class MediaQueue:
    def __init__(self):
        self.pending = []
        self.busy = set()
        self.ready = {}
        self.changed = asyncio.Event()
        self.next_send = 0.0
        self.interval = 0.10
        self.chat_interval = 1.0

    def wake(self):
        self.changed.set()
        self.changed = asyncio.Event()

    async def acquire(self, peer):
        ticket = (peer, _background.get(), monotonic(), object())
        self.pending.append(ticket)
        self.wake()
        try:
            while True:
                now = monotonic()
                # Age queued work so sustained playback cannot starve posters.
                eligible = [t for t in self.pending if t[0] not in self.busy]
                deadline = None
                if eligible and len(self.busy) < 4:
                    deadline = max(self.next_send, min(self.ready.get(t[0], 0) for t in eligible))
                    if deadline <= now:
                        winner = min((t for t in eligible if self.ready.get(t[0], 0) <= now),
                                     key=lambda t: (t[1] and now - t[2] < 8, t[2]))
                        if winner is ticket:
                            self.busy.add(peer)
                            self.next_send = now + self.interval
                            self.ready[peer] = now + self.chat_interval
                            return
                        deadline = None
                try:
                    await asyncio.wait_for(self.changed.wait(), None if deadline is None else deadline-now)
                except asyncio.TimeoutError:
                    pass
        finally:
            self.pending.remove(ticket)
            self.wake()

    async def send(self, peer, invoke, max_wait=15):
        for attempt in range(2):
            await self.acquire(peer)
            try:
                result = await invoke()
            except FloodWait as exc:
                wait = flood_wait_seconds(exc)
                self.next_send = max(self.next_send, monotonic() + wait + 0.15)
                self.interval = min(1.0, self.interval * 2)
                self.chat_interval = min(4.0, self.chat_interval * 1.5)
                if attempt or wait > max_wait:
                    raise
            else:
                self.interval = max(0.10, self.interval * 0.96)
                self.chat_interval = max(1.0, self.chat_interval * 0.97)
                return result
            finally:
                self.busy.remove(peer)
                if len(self.ready) > 256:
                    now = monotonic()
                    self.ready = {k: v for k, v in self.ready.items() if v > now}
                self.wake()
