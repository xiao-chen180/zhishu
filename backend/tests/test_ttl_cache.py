"""TTL 缓存与学习指引缓存的回归测试"""

import asyncio

from app.core.ttl_cache import TTLCache, cache_or_compute


def test_ttl_cache_basic_get_set():
    c = TTLCache(maxsize=10, default_ttl=60)
    assert c.get("k") is None
    c.set("k", "v")
    assert c.get("k") == "v"
    assert len(c) == 1


def test_ttl_cache_expiry():
    c = TTLCache(maxsize=10, default_ttl=60)
    c.set("k", "v", ttl=0.01)
    import time
    time.sleep(0.03)
    assert c.get("k") is None


def test_ttl_cache_lru_eviction():
    c = TTLCache(maxsize=2, default_ttl=60)
    c.set("a", 1)
    c.set("b", 2)
    # 访问 a，使其成为最近使用
    assert c.get("a") == 1
    c.set("c", 3)  # 触发淘汰，应淘汰最久未用的 b
    assert c.get("b") is None
    assert c.get("a") == 1
    assert c.get("c") == 3


def test_cache_or_compute_sync():
    c = TTLCache(maxsize=10, default_ttl=60)
    calls = {"n": 0}

    def compute():
        calls["n"] += 1
        return "result"

    r1 = asyncio.run(cache_or_compute(c, "k", compute))
    r2 = asyncio.run(cache_or_compute(c, "k", compute))
    assert r1 == r2 == "result"
    assert calls["n"] == 1  # 第二次命中缓存，不再计算


def test_cache_or_compute_async():
    c = TTLCache(maxsize=10, default_ttl=60)
    calls = {"n": 0}

    async def compute():
        calls["n"] += 1
        return {"data": 42}

    async def run():
        a = await cache_or_compute(c, "k", compute)
        b = await cache_or_compute(c, "k", compute)
        return a, b

    a, b = asyncio.run(run())
    assert a == b == {"data": 42}
    assert calls["n"] == 1
