"""LLM 统一工厂 — 项目唯一 LLM 供应商为小米 MiMo

- chat(messages, system, max_tokens, temperature) → dict
- chat_stream(messages, system, max_tokens, temperature) → AsyncGenerator[str]

降级设置:
- 模型降级：MIMO_MODEL（主）→ MIMO_FALLBACK_MODELS（按顺序尝试）
- 业务降级：全部模型失败时抛出 LLMUnavailableError（用户可见统一文案），
  各业务服务回退到本地规则/模板（学习路径模板、评估报告规则引擎、行为分析规则）。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.core.config import settings
from app.services.mimo_client import LLMUnavailableError, MiMoClient

if TYPE_CHECKING:
    from typing import AsyncGenerator

logger = logging.getLogger(__name__)

# 全局单例
_client: MiMoClient | None = None


def get_llm_client() -> MiMoClient:
    """获取 MiMo 客户端（单例）"""
    global _client
    if _client is not None:
        return _client

    _client = MiMoClient(
        api_key=settings.MIMO_API_KEY,
        base_url=settings.MIMO_BASE_URL,
        model=settings.MIMO_MODEL,
        fallback_models=settings.MIMO_FALLBACK_MODELS,
    )
    logger.info(
        "LLM provider: mimo model=%s fallback=%s (%s)",
        settings.MIMO_MODEL,
        settings.MIMO_FALLBACK_MODELS or "无（直接本地降级）",
        settings.MIMO_BASE_URL,
    )
    return _client


def reset_llm_client() -> None:
    """重置单例（测试 / 运行期改配置后使用）"""
    global _client
    _client = None


__all__ = ["get_llm_client", "reset_llm_client", "MiMoClient", "LLMUnavailableError"]
