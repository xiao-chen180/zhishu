"""限流 — 登录、验证码等敏感端点

两种后端（由 RATE_LIMIT_BACKEND 选择）：
- memory: 进程内滑动窗口（默认，单 worker 有效）
- redis:  基于 Redis 的固定窗口（多 worker / 多实例共享）
  Redis 不可用时自动降级为进程内限流，并进入冷却期避免每次请求都超时。

两个实现都采用惰性清理，规模受 _MAX_KEYS 约束，避免内存无限增长。
"""

import logging
import threading
import time
from collections import defaultdict

from app.core.config import settings

logger = logging.getLogger(__name__)

_MAX_KEYS = 10_000
# Redis 故障后的降级冷却时间（秒），冷却期内直接走进程内限流
_REDIS_RETRY_COOLDOWN = 30.0


class FixedWindowLimiter:
    """固定窗口限流器：window_seconds 内最多 max_calls 次"""

    def __init__(self, max_calls: int, window_seconds: int):
        self.max_calls = max_calls
        self.window = window_seconds
        self._hits: dict[str, list[float]] = defaultdict(list)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        """记录一次调用；超出配额返回 False"""
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get(key, ()) if now - t < self.window]
            if len(hits) >= self.max_calls:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits

            # 惰性清理，防止字典无限增长
            if len(self._hits) > _MAX_KEYS:
                self._hits = {k: v for k, v in self._hits.items() if v}
            return True

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


class RedisFixedWindowLimiter(FixedWindowLimiter):
    """Redis 固定窗口限流器；Redis 故障时降级到父类进程内实现"""

    def __init__(self, name: str, max_calls: int, window_seconds: int):
        super().__init__(max_calls, window_seconds)
        self.name = name
        self._redis = None
        self._redis_down_until = 0.0
        self._redis_lock = threading.Lock()

    def _client(self):
        if self._redis is None:
            with self._redis_lock:
                if self._redis is None:
                    import redis

                    self._redis = redis.Redis.from_url(
                        settings.REDIS_URL,
                        socket_timeout=1.0,
                        socket_connect_timeout=1.0,
                        decode_responses=True,
                    )
        return self._redis

    def _key(self, key: str) -> str:
        # 固定窗口：桶号写入 key，过期由 EXPIRE 兜底
        bucket = int(time.time() // self.window)
        return f"zhishu:ratelimit:{self.name}:{bucket}:{key}"

    def allow(self, key: str) -> bool:
        if time.monotonic() >= self._redis_down_until:
            try:
                redis_key = self._key(key)
                pipe = self._client().pipeline()
                pipe.incr(redis_key)
                pipe.expire(redis_key, self.window * 2)
                count, _ = pipe.execute()
                return int(count) <= self.max_calls
            except Exception as e:
                self._redis_down_until = time.monotonic() + _REDIS_RETRY_COOLDOWN
                logger.warning("Redis 限流不可用，降级为进程内限流: %s", e)
        return super().allow(key)

    def reset(self, key: str) -> None:
        super().reset(key)
        try:
            self._client().delete(self._key(key))
        except Exception:
            pass


def _build_limiter(name: str, max_calls: int, window_seconds: int) -> FixedWindowLimiter:
    if settings.RATE_LIMIT_BACKEND.lower() == "redis":
        return RedisFixedWindowLimiter(name, max_calls, window_seconds)
    return FixedWindowLimiter(max_calls, window_seconds)


# 登录：同一 IP + 学号，5 分钟内最多 10 次
login_limiter = _build_limiter("login", 10, 300)

# 验证码：同一 IP + 手机号，5 分钟内最多 3 次
send_code_limiter = _build_limiter("send_code", 3, 300)
