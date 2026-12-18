from cache import CacheEntry, UpstreamCache, build_cache


class _FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_cache_hit() -> None:
    """An omitted query and an empty query retrieve the same entry."""
    cache = UpstreamCache(clock=_FakeClock())

    entry = cache.set("a", "/x", "", b"response", '"abc"')

    assert entry == CacheEntry(body=b"response", etag='"abc"', expires_at=160.0)
    assert cache.get("a", "/x") == entry
    assert cache.get("a", "/x", "") == entry


def test_cache_key() -> None:
    """Query order does not matter, but upstream, path, and query values do."""
    cache = UpstreamCache(clock=_FakeClock())
    entry = cache.set("a", "/x", "b=2&a=1", b"response", '"abc"')

    assert cache.get("a", "/x", "b=2&a=1") == entry
    assert cache.get("a", "/x", "a=1&b=2") == entry
    assert cache.get("other", "/x", "a=1&b=2") is None
    assert cache.get("a", "/other", "a=1&b=2") is None
    assert cache.get("a", "/x", "a=1&b=3") is None


def test_cache_evicts_at_expiry() -> None:
    """A read at the expiry boundary removes the entry."""
    clock = _FakeClock()
    cache = UpstreamCache(default_ttl=2.0, clock=clock)
    entry = cache.set("a", "/x", "", b"response", '"abc"')

    clock.now = entry.expires_at - 0.5
    assert cache.get("a", "/x") == entry

    clock.now = entry.expires_at
    assert cache.get("a", "/x") is None
    assert not cache._entries


def test_per_upstream_ttl() -> None:
    """A configured upstream uses its own TTL; others use the fallback."""
    clock = _FakeClock()
    cache = build_cache({"a": 2.0}, default_ttl=10.0, clock=clock)

    custom = cache.set("a", "/x", "", b"response", '"abc"')
    fallback = cache.set("b", "/x", "", b"response", '"abc"')

    assert custom.expires_at == 102.0
    assert fallback.expires_at == 110.0
    clock.now = 103.0
    assert cache.get("a", "/x") is None
    assert cache.get("b", "/x") == fallback


def test_not_modified() -> None:
    """Exact, weak, listed, and wildcard tags can match only fresh entries."""
    clock = _FakeClock()
    cache = UpstreamCache(default_ttl=2.0, clock=clock)
    entry = cache.set("a", "/x", "", b"response", '"abc"')

    assert cache.not_modified("a", "/x", "", '"abc"')
    assert cache.not_modified("a", "/x", "", 'W/"abc"')
    assert cache.not_modified("a", "/x", "", '"other", W/"abc", "third"')
    assert cache.not_modified("a", "/x", "", "*")
    assert not cache.not_modified("a", "/x", "", '"other"')
    assert not cache.not_modified("a", "/x", "", None)
    assert not cache.not_modified("a", "/missing", "", "*")

    clock.now = entry.expires_at + 1.0
    assert not cache.not_modified("a", "/x", "", '"abc"')
    assert not cache.not_modified("a", "/x", "", "*")


def test_not_modified_with_comma_in_weak_etag() -> None:
    """Weak comparison preserves commas inside quoted tags."""
    cache = UpstreamCache(clock=_FakeClock())
    cache.set("a", "/x", "", b"response", 'W/"abc,def"')

    assert cache.not_modified("a", "/x", "", '"other", "abc,def"')
    assert not cache.not_modified("a", "/x", "", '"abc", "def"')
