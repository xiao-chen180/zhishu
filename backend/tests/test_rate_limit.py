"""限流器单元测试（内存实现 + Redis 故障降级）"""

from app.core.rate_limit import FixedWindowLimiter, RedisFixedWindowLimiter


def test_fixed_window_limits_and_resets():
    limiter = FixedWindowLimiter(max_calls=2, window_seconds=60)
    assert limiter.allow("k") is True
    assert limiter.allow("k") is True
    assert limiter.allow("k") is False
    limiter.reset("k")
    assert limiter.allow("k") is True


def test_keys_are_isolated():
    limiter = FixedWindowLimiter(max_calls=1, window_seconds=60)
    assert limiter.allow("a") is True
    assert limiter.allow("b") is True
    assert limiter.allow("a") is False


def test_redis_limiter_falls_back_to_memory_when_redis_unavailable(monkeypatch):
    limiter = RedisFixedWindowLimiter("test", max_calls=1, window_seconds=60)

    class BrokenRedis:
        def pipeline(self):
            raise ConnectionError("redis down")

    monkeypatch.setattr(limiter, "_client", lambda: BrokenRedis())
    # 第一次：Redis 失败 → 降级到进程内限流并进入冷却期
    assert limiter.allow("k") is True
    # 第二次：冷却期内直接走进程内限流，达到上限
    assert limiter.allow("k") is False


def test_redis_limiter_counts_via_redis(monkeypatch):
    limiter = RedisFixedWindowLimiter("login", max_calls=1, window_seconds=60)
    store: dict[str, int] = {}

    class FakePipe:
        def __init__(self):
            self._key = None

        def incr(self, key):
            self._key = key
            store[key] = store.get(key, 0) + 1

        def expire(self, key, ttl):
            pass

        def execute(self):
            return [store[self._key], True]

    class FakeRedis:
        def pipeline(self):
            return FakePipe()

        def delete(self, key):
            store.pop(key, None)

    monkeypatch.setattr(limiter, "_client", lambda: FakeRedis())
    monkeypatch.setattr(limiter, "_key", lambda key: f"test:{key}")
    assert limiter.allow("u1") is True
    assert limiter.allow("u1") is False
    assert limiter.allow("u2") is True
    limiter.reset("u1")
    assert limiter.allow("u1") is True
