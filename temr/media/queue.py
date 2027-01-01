"""Per-client pacing for Telegram media RPCs. No worker tasks to shut down."""

import asyncio
from contextvars import ContextVar
from time import monotonic

from pyrogram.errors import FloodWait

_background = ContextVar("background_media", default=False)


async def background_send(method, **kwargs):
    token = _background.set(True)
    try:
        return await method(**kwargs)
    finally:
        _background.reset(token)


class MediaQueue:
    def __init__(self):
        self.pending = {}
        self.busy = set()
        self.ready = {}
        self.timer = None
        self.next_send = 0.0
        self.interval = 0.10
        self.chat_interval = 1.0

    def _dispatch(self):
        """One timer per queue. Wake only the selected sender."""
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        if not self.pending or len(self.busy) >= 4:
            return
        now = monotonic()
        deadline = float("inf")
        selected = None
        for future, (peer, background, queued) in self.pending.items():
            if future.done() or peer in self.busy:
                continue
            ready = max(self.next_send, self.ready.get(peer, 0))
            if ready > now:
                deadline = min(deadline, ready)
                continue
            if selected is None:
                selected = future
            # FIFO within each class. Old background work regains normal priority.
            if not background or now - queued >= 8:
                selected = future
                break
        if selected is None:
            if deadline < float("inf"):
                self.timer = asyncio.get_running_loop().call_later(
                    deadline - now, self._dispatch
                )
            return
        peer, _, _ = self.pending.pop(selected)
        self.busy.add(peer)
        self.next_send = now + self.interval
        self.ready[peer] = now + self.chat_interval
        selected.set_result(None)
        if self.pending and len(self.busy) < 4:
            self.timer = asyncio.get_running_loop().call_later(
                self.interval, self._dispatch
            )

    async def acquire(self, peer):
        ticket = asyncio.get_running_loop().create_future()
        self.pending[ticket] = (peer, _background.get(), monotonic())
        if self.timer is None or self.next_send <= monotonic():
            self._dispatch()
        try:
            await ticket
        except asyncio.CancelledError:
            if self.pending.pop(ticket, None) is None:
                # Cancelled after selection but before the sender resumed.
                self.busy.discard(peer)
            self._dispatch()
            raise

    async def send(self, peer, invoke, max_wait=15):
        for attempt in range(2):
            await self.acquire(peer)
            try:
                result = await invoke()
            except FloodWait as exc:
                wait = max(1, exc.value or 1)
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
                self._dispatch()
