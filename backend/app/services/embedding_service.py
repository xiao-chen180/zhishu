"""向量化服务 — Embedding 生成

项目已移除 MiniMax，目前未接入可用的 Embedding 供应商，RAG 向量检索处于禁用状态。
调用方（chat / tutor）会捕获异常并降级为无检索模式，不影响正常对话。
"""

import logging

logger = logging.getLogger(__name__)


class EmbeddingUnavailableError(RuntimeError):
    """Embedding 服务未配置 / 不可用"""


class EmbeddingService:
    """Embedding 向量化服务（RAG 禁用占位）"""

    def __init__(self, api_key: str = "", base_url: str = "", model: str = ""):
        self.api_key = api_key
        self.base_url = base_url
        self.model = model
        self.enabled = bool(api_key and base_url)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """未配置 Embedding 供应商时抛出 EmbeddingUnavailableError，由调用方降级"""
        raise EmbeddingUnavailableError("RAG 向量检索未启用：未配置 Embedding 服务")

    async def embed_single(self, text: str) -> list[float]:
        results = await self.embed([text])
        return results[0]

    async def close(self):
        return None


embedding_service = EmbeddingService()
