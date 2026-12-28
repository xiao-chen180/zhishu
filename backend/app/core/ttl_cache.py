"""轻量级进程内 TTL 缓存

用于缓存幂等、昂贵的 LLM 生成结果（如学习指引），避免同一知识点反复调用大模型。

特点：
- 无需外部依赖（不依赖 Redis，避免同步客户端阻塞事件循环）
- 支持过期时间与容量上限（超过容量按 LRU 淘汰）
- 多 worker 部署时各 worker 各自一份缓存，可接受（生成结果幂等）
"""

import threading
import time
from typing import Any, Callable, Optional


class TTLCache:
    """带 TTL 与容量上限的线程安全缓存（近似 LRU）"""

    def __init__(self, maxsize: int = 512, default_ttl: float = 3600.0):
        self._maxsize = maxsize
        self._default_ttl = default_ttl
        self._data: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            expires_at, value = item
            if time.monotonic() >= expires_at:
                del self._data[key]
                return None
            # 命中后移到末尾，近似 LRU
            self._data.pop(key)
            self._data[key] = item
            return value

    def set(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        ttl = self._default_ttl if ttl is None else ttl
        expires_at = time.monotonic() + ttl
        with self._lock:
            self._data[key] = (expires_at, value)
            self._evict_if_needed()

    def _evict_if_needed(self) -> None:
        while len(self._data) > self._maxsize:
            # 淘汰最久未访问的（dict 插入序近似）
            oldest_key = next(iter(self._data))
            del self._data[oldest_key]

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)


async def cache_or_compute(
    cache: TTLCache,
    key: str,
    compute: Callable[[], Any],
    ttl: Optional[float] = None,
) -> Any:
    """命中缓存则直接返回，否则执行 compute 并写入缓存。

    Args:
        cache: TTLCache 实例
        key: 缓存键
        compute: 异步或同步的无参可调用，返回要缓存的值
        ttl: 过期时间（秒），默认使用 cache 的 default_ttl
    """
    cached = cache.get(key)
    if cached is not None:
        return cached

    result = compute()
    if hasattr(result, "__await__"):
        result = await result
    cache.set(key, result, ttl=ttl)
    return result


# 学习指引缓存：默认 24 小时，容量 512
learning_guide_cache = TTLCache(maxsize=512, default_ttl=24 * 3600.0)
