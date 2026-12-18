import time
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class CacheEntry:
    """An upstream response with an absolute monotonic expiry."""

    body: bytes
    etag: str
    expires_at: float


class UpstreamCache:
    """Cache upstream responses by upstream, path, and query."""

    def __init__(
        self,
        ttl_by_upstream: dict[str, float] | None = None,
        default_ttl: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Configure TTLs in seconds and the clock used to measure them."""
        self._ttl_by_upstream = dict(ttl_by_upstream or {})
        self._default_ttl = default_ttl
        self._clock = clock
        self._entries: dict[tuple[str, str, str], CacheEntry] = {}

    def get(self, upstream: str, path: str, query: str = "") -> CacheEntry | None:
        """Return a fresh entry, evicting it if its TTL has elapsed."""
        key = self._key(upstream, path, query)
        entry = self._entries.get(key)
        if entry is not None and self._clock() >= entry.expires_at:
            del self._entries[key]
            return None
        return entry

    def set(
        self, upstream: str, path: str, query: str, body: bytes, etag: str
    ) -> CacheEntry:
        """Store and return an entry with the configured upstream TTL."""
        ttl = self._ttl_by_upstream.get(upstream, self._default_ttl)
        entry = CacheEntry(body=body, etag=etag, expires_at=self._clock() + ttl)
        self._entries[self._key(upstream, path, query)] = entry
        return entry

    def not_modified(
        self, upstream: str, path: str, query: str, if_none_match: str | None
    ) -> bool:
        """Return whether a fresh entry satisfies the If-None-Match header."""
        entry = self.get(upstream, path, query)
        if entry is None or if_none_match is None:
            return False
        if if_none_match.strip() == "*":
            return True

        etag = entry.etag.removeprefix("W/")
        start = 0
        quoted = False
        # A comma inside a quoted ETag is part of the tag.
        for index, char in enumerate(if_none_match + ","):
            if char == '"':
                quoted = not quoted
            elif char == "," and not quoted:
                tag = if_none_match[start:index].strip().removeprefix("W/")
                if tag == etag:
                    return True
                start = index + 1
        return False

    @staticmethod
    def _normalise_query(query: str) -> str:
        return "&".join(sorted(query.split("&")))

    @staticmethod
    def _key(upstream: str, path: str, query: str) -> tuple[str, str, str]:
        return upstream, path, UpstreamCache._normalise_query(query)


def build_cache(
    ttl_by_upstream: dict[str, float] | None = None,
    default_ttl: float = 60.0,
    clock: Callable[[], float] = time.monotonic,
) -> UpstreamCache:
    """Build an upstream cache with the supplied TTLs and clock."""
    return UpstreamCache(ttl_by_upstream, default_ttl, clock)
