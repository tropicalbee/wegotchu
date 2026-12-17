"""Bounded sliding-window request limits and explicitly trusted proxy addresses."""

import ipaddress
import time
from collections import OrderedDict, deque


class RateLimited(Exception):
    def __init__(self, retry_after_s: float):
        super().__init__("too many requests")
        self.retry_after_s = retry_after_s


class RateLimiter:
    def __init__(self, clock=time.monotonic, max_keys=10_000):
        if max_keys < 1:
            raise ValueError("max_keys must be positive")
        self.clock = clock
        self.max_keys = max_keys
        self._buckets = {}

    def hit(self, bucket: str, key: str, *, limit: int, window_s: float) -> None:
        if limit < 1 or window_s <= 0:
            raise ValueError("limit and window must be positive")
        now = self.clock()
        keys = self._buckets.setdefault(bucket, OrderedDict())
        # Each bucket is ordered by the key's last successful hit, so the keys whose newest
        # stamp has left the window are exactly a prefix. Expiry uses this call's window;
        # every caller uses one window per bucket, so that matches a per-key window.
        while keys:
            front = next(iter(keys))
            if keys[front][-1] > now - window_s:
                break
            del keys[front]
        stamps = keys.get(key)
        if stamps is not None:
            while stamps and stamps[0] <= now - window_s:
                stamps.popleft()
            if not stamps:
                # Every stamp has expired under this call's window: the key is new again.
                del keys[key]
                stamps = None
            elif len(stamps) >= limit:
                raise RateLimited(max(0.0, stamps[0] + window_s - now))
        if stamps is None:
            if len(keys) >= self.max_keys:
                keys.popitem(last=False)
            stamps = keys[key] = deque(maxlen=limit)
        stamps.append(now)
        keys.move_to_end(key)


def client_key(request, *, trust_proxy: bool, hops: int = 1) -> str:
    socket = request.client.host if request.client else "unknown"
    if not trust_proxy or hops < 1:
        return socket
    header = request.headers.get("x-forwarded-for", "")
    entries = [entry.strip() for entry in header.split(",")]
    if len(entries) < hops:
        return socket
    try:
        return str(ipaddress.ip_address(entries[-hops]))
    except ValueError:
        return socket
