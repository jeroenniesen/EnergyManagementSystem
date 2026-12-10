"""In-memory sliding-window rate limiter (one relay process, so no shared state needed)."""

from __future__ import annotations

import ipaddress
import time
from collections import OrderedDict, deque


class RateLimiter:
    def __init__(self, limit: int, window_s: float, max_keys: int = 10_000, clock=time.monotonic):
        self.limit = limit
        self.window_s = window_s
        self._max_keys = max_keys
        self._clock = clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def _bucket(self, key: str) -> deque[float]:
        now = self._clock()
        q = self._hits.get(key)
        if q is None:
            q = self._hits[key] = deque()
            while len(self._hits) > self._max_keys:  # bound memory under a flood of keys
                self._hits.popitem(last=False)
        else:
            self._hits.move_to_end(key)
        while q and q[0] <= now - self.window_s:
            q.popleft()
        return q

    def blocked(self, key: str) -> bool:
        return len(self._bucket(key)) >= self.limit

    def hit(self, key: str) -> bool:
        """Count one event; True if it is still within the limit."""
        q = self._bucket(key)
        if len(q) >= self.limit:
            return False
        q.append(self._clock())
        return True

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)


def ip_key(address: str | None) -> str:
    """Rate-limit key for a client address: the IPv4 address, or the IPv6 /64."""
    if not address:
        return "?"
    host = address
    if address.count(":") == 1 or (address.startswith("[") and "]:" in address):
        host = address.rsplit(":", 1)[0]
    host = host.strip("[]")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host[:64]
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)
