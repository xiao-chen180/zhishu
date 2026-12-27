"""小米 MiMo 客户端 (OpenAI 兼容格式) — 项目唯一 LLM 供应商

MiMo 使用 OpenAI 兼容 API: /chat/completions
认证方式: api-key 头（官方平台 api.xiaomimimo.com 同时兼容 Authorization: Bearer）
模型 id 全小写: mimo-v2.6-flash（主）/ mimo-v2.6-pro / mimo-v2.6-pro-ultraspeed

降级策略（三级）:
1. 主模型 MIMO_MODEL 调用失败（限流 / 超时 / 5xx / 模型不可用）→ 依次尝试 MIMO_FALLBACK_MODELS
2. 整条模型链都失败 → 抛出 LLMUnavailableError（对用户友好的统一文案，不暴露供应商原始报错）
3. 各业务服务（学习路径 / 评估报告 / 行为分析等）捕获后回退到本地规则 / 模板
   鉴权失败（401/403）不重试：换个模型也不会好，直接进入降级
"""

from typing import AsyncGenerator
import httpx
import json
import logging

logger = logging.getLogger(__name__)


class LLMUnavailableError(RuntimeError):
    """LLM 不可用（已尝试全部降级模型）— 文案可直接展示给用户"""

    def __init__(self, message: str = "AI 服务暂时不可用，请稍后再试"):
        super().__init__(message)


def _brief_error(exc: Exception) -> str:
    """截取异常摘要用于日志（不进入用户可见文案）"""
    if isinstance(exc, httpx.HTTPStatusError):
        body = ""
        try:
            body = exc.response.text[:200]
        except Exception:
            pass
        return f"HTTP {exc.response.status_code} {body}".strip()
    return f"{type(exc).__name__}: {str(exc)[:200]}"


class MiMoClient:
    """小米 MiMo API 客户端（带模型链降级）"""

    # 鉴权类错误换模型也无济于事，直接失败进入本地降级
    _NO_RETRY_STATUS = {401, 403}

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.xiaomimimo.com/v1",
        model: str = "mimo-v2.6-flash",
        fallback_models: list[str] | None = None,
        timeout: float = 120.0,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.fallback_models = [m.strip() for m in (fallback_models or []) if m and m.strip() and m.strip() != model]
        self.timeout = timeout
        self._http_client: httpx.AsyncClient | None = None

    @property
    def model_chain(self) -> list[str]:
        """模型尝试顺序：主模型 → 降级模型"""
        return [self.model] + self.fallback_models

    async def _get_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=self.timeout)
        return self._http_client

    async def close(self):
        if self._http_client and not self._http_client.is_closed:
            await self._http_client.aclose()

    def _headers(self) -> dict:
        return {
            "api-key": self.api_key,
            "Content-Type": "application/json",
        }

    @staticmethod
    def _build_messages(messages: list[dict], system: str) -> list[dict]:
        all_messages = []
        if system:
            all_messages.append({"role": "system", "content": system})
        all_messages.extend(messages)
        return all_messages

    def _handle_http_error(self, exc: httpx.HTTPStatusError, model: str) -> bool:
        """返回 True 表示可继续尝试下一个降级模型"""
        status = exc.response.status_code
        logger.warning("[MiMo] 模型 %s 返回 HTTP %s: %s", model, status, _brief_error(exc))
        return status not in self._NO_RETRY_STATUS

    async def _chat_once(self, model: str, all_messages: list[dict], max_tokens: int, temperature: float) -> str:
        client = await self._get_client()
        payload = {
            "model": model,
            "messages": all_messages,
            "max_completion_tokens": max_tokens,
            "temperature": temperature,
            "thinking": {"type": "disabled"},
        }
        resp = await client.post(
            f"{self.base_url}/chat/completions",
            headers=self._headers(),
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices", [])
        if not choices:
            raise ValueError(f"MiMo API 返回空 choices: {str(data)[:200]}")
        return choices[0]["message"]["content"]

    async def chat(
        self,
        messages: list[dict],
        system: str = "",
        model: str = "",
        max_tokens: int = 4096,
        temperature: float = 0.7,
    ) -> dict:
        """同步对话，返回 {content: str, model: str, usage: dict}"""
        all_messages = self._build_messages(messages, system)
        chain = [model] + [m for m in self.model_chain if m != model] if model else self.model_chain

        last_exc: Exception | None = None
        for idx, current_model in enumerate(chain):
            try:
                content = await self._chat_once(current_model, all_messages, max_tokens, temperature)
                if idx > 0:
                    logger.info("[MiMo] 主模型不可用，已降级到模型 %s", current_model)
                return {"content": content, "model": current_model, "usage": {}}
            except httpx.HTTPStatusError as e:
                last_exc = e
                if not self._handle_http_error(e, current_model):
                    break
            except Exception as e:  # 超时 / 网络错误 / 空 choices / 解析失败
                last_exc = e
                logger.warning("[MiMo] 模型 %s 调用失败: %s", current_model, _brief_error(e))

        logger.error("[MiMo] 全部模型不可用（已尝试 %s）: %s", chain, _brief_error(last_exc) if last_exc else "unknown")
        raise LLMUnavailableError() from last_exc

    async def _stream_once(
        self,
        model: str,
        all_messages: list[dict],
        max_tokens: int,
        temperature: float,
    ) -> AsyncGenerator[str, None]:
        """单模型流式调用，逐块 yield content"""
        client = await self._get_client()
        payload = {
            "model": model,
            "messages": all_messages,
            "max_completion_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
            "thinking": {"type": "disabled"},
        }
        async with client.stream(
            "POST",
            f"{self.base_url}/chat/completions",
            headers=self._headers(),
            json=payload,
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data_str = line[6:]
                if data_str.strip() == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices", [])
                if not choices:
                    continue
                delta = choices[0].get("delta", {})
                content = delta.get("content")
                if content:
                    yield content

    async def chat_stream(
        self,
        messages: list[dict],
        system: str = "",
        model: str = "",
        max_tokens: int = 4096,
        temperature: float = 0.7,
    ) -> AsyncGenerator[str, None]:
        """流式对话，逐块 yield content；首 token 之前失败会切换降级模型"""
        all_messages = self._build_messages(messages, system)
        chain = [model] + [m for m in self.model_chain if m != model] if model else self.model_chain

        last_exc: Exception | None = None
        for idx, current_model in enumerate(chain):
            yielded = False
            try:
                async for content in self._stream_once(current_model, all_messages, max_tokens, temperature):
                    if idx > 0 and not yielded:
                        logger.info("[MiMo] 主模型不可用，流式已降级到模型 %s", current_model)
                    yielded = True
                    yield content
                return
            except httpx.HTTPStatusError as e:
                last_exc = e
                no_retry = not self._handle_http_error(e, current_model)
                if yielded:
                    # 已开始输出，无法安全重试（会重复内容）
                    logger.error("[MiMo] 模型 %s 流式中途失败: %s", current_model, _brief_error(e))
                    raise LLMUnavailableError() from e
                if no_retry:
                    break
            except Exception as e:
                last_exc = e
                if yielded:
                    logger.error("[MiMo] 模型 %s 流式中途失败: %s", current_model, _brief_error(e))
                    raise LLMUnavailableError() from e
                logger.warning("[MiMo] 模型 %s 流式调用失败: %s", current_model, _brief_error(e))

        logger.error("[MiMo] 全部模型不可用（已尝试 %s）: %s", chain, _brief_error(last_exc) if last_exc else "unknown")
        raise LLMUnavailableError() from last_exc
