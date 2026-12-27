import json
import logging
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List

logger = logging.getLogger(__name__)

class Settings(BaseSettings):
    # enable_decoding=False：复杂字段由下面的 validator 自行解析，
    # 让 CORS_ORIGINS 同时支持 JSON 数组和逗号分隔两种写法
    model_config = SettingsConfigDict(env_file=".env", extra="allow", enable_decoding=False)
    PROJECT_NAME: str = "智枢(SmartHub)"
    VERSION: str = "1.0.0"

    DATABASE_URL: str = "postgresql+asyncpg://postgres:password@localhost:5432/zhishu"
    REDIS_URL: str = "redis://localhost:6379/0"

    # ── LLM（项目唯一供应商：小米 MiMo，已移除 MiniMax / 火山方舟 / 讯飞星火）──
    MIMO_API_KEY: str = ""
    MIMO_BASE_URL: str = "https://api.xiaomimimo.com/v1"
    # 主模型（第一模型）
    MIMO_MODEL: str = "mimo-v2.6-flash"
    # 降级模型链：主模型失败（限流/超时/5xx）时按顺序尝试；逗号分隔，留空 = 不做模型切换，直接走本地降级
    MIMO_FALLBACK_MODELS: List[str] = []

    # 同时允许 localhost 与 127.0.0.1（浏览器把两者视为不同 Origin）
    CORS_ORIGINS: List[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    # 限流后端: "memory"（进程内，单 worker 有效）/ "redis"（多 worker/多实例共享）
    RATE_LIMIT_BACKEND: str = "memory"

    # JWT 签名密钥。生产环境 .env 必须设置；开发环境若无则用强随机密钥兜底
    JWT_SECRET: str = ""

    DEBUG: bool = False

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _parse_cors_origins(cls, v):
        if isinstance(v, str):
            v = v.strip()
            if not v:
                return []
            if v.startswith("["):
                return json.loads(v)
            return [item.strip() for item in v.split(",") if item.strip()]
        return v

    @field_validator("MIMO_FALLBACK_MODELS", mode="before")
    @classmethod
    def _parse_fallback_models(cls, v):
        """支持逗号分隔字符串或 JSON 数组；空串 -> []"""
        if isinstance(v, str):
            v = v.strip()
            if not v:
                return []
            if v.startswith("["):
                return json.loads(v)
            return [item.strip() for item in v.split(",") if item.strip()]
        return v


settings = Settings()

# JWT_SECRET 兜底：开发环境若无显式设置则生成强随机密钥（重启失效，仅用于本地启动）
if not settings.JWT_SECRET:
    import secrets as _secrets
    settings.JWT_SECRET = _secrets.token_hex(32)
    logger.warning(
        "[config] JWT_SECRET 未设置，已生成临时开发密钥（重启后失效）。"
        "生产部署必须在 .env 配置 JWT_SECRET。"
    )
