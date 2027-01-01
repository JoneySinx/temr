"""Single-event-loop sliding windows for authentication attempts."""

from collections import deque
from time import monotonic


class AttemptLimits:
    def __init__(self, capacity=4000, clock=monotonic):
        self.capacity = capacity
        self.clock = clock
        self.buckets = {}
        self.next_expiry = float("inf")

    def _prune(self, key, now):
        queue = self.buckets.get(key)
        if queue is not None:
            while queue and queue[0] <= now:
                queue.popleft()
            if not queue:
                del self.buckets[key]
        return queue

    def reserve(self, window, limits):
        """Charge all identities before awaiting I/O, or charge none."""
        now = self.clock()
        missing = 0
        for key, maximum in limits.items():
            queue = self._prune(key, now)
            if not queue:
                missing += 1
            elif len(queue) >= maximum:
                return None
        if len(self.buckets) + missing > self.capacity and now >= self.next_expiry:
            self.next_expiry = float("inf")
            for key in list(self.buckets):
                queue = self._prune(key, now)
                if queue:
                    self.next_expiry = min(self.next_expiry, queue[0])
        if len(self.buckets) + missing > self.capacity:
            return None
        expiry = now + window
        for key in limits:
            self.buckets.setdefault(key, deque()).append(expiry)
        self.next_expiry = min(self.next_expiry, expiry)
        return expiry

    def login_success(self, ip_key, account_key, expiry):
        self.buckets.pop(account_key, None)
        queue = self.buckets.get(ip_key)
        if queue and expiry in queue:
            queue.remove(expiry)
            if not queue:
                del self.buckets[ip_key]
