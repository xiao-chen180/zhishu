"""本轮优化回归：审核并行化、热点索引命名、聊天历史上限等。"""

import asyncio
import importlib

review_module = importlib.import_module("app.agents.review_agent")
ReviewAgent = review_module.ReviewAgent
from app.api.chat import HISTORY_LIMIT
from app.core.database import HOT_QUERY_INDEXES
from app.services.anti_hallucination import ValidationResult


def _review_json(score: int = 90) -> str:
    dim = '{"score": %d, "issues": [], "suggestions": []}' % score
    return (
        '{"content_quality": %s, "knowledge_accuracy": %s, "format_check": %s, '
        '"subject_match": %s, "learning_suggestions": %s, "summary": "ok"}'
        % (dim, dim, dim, dim, dim)
    )


async def test_review_runs_validation_and_llm_concurrently(monkeypatch):
    """防幻觉验证与五维审核必须并发执行（顺序执行会在屏障处超时）"""
    both_started = asyncio.Event()
    entered = {"n": 0}

    async def barrier():
        entered["n"] += 1
        if entered["n"] == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=2)

    class FakeLLM:
        async def chat(self, **kwargs):
            await barrier()
            return {"content": _review_json(90), "model": "fake", "usage": {}}

    async def fake_validate(**kwargs):
        await barrier()
        return ValidationResult(passed=True, issues=[], confidence=1.0)

    monkeypatch.setattr(review_module, "get_llm_client", lambda: FakeLLM())
    monkeypatch.setattr(review_module.anti_hallucination, "validate", fake_validate)

    result = await ReviewAgent().review(
        content={"knowledge": "栈是一种后进先出的数据结构"},
        knowledge_point="栈",
    )
    assert entered["n"] == 2
    assert result["passed"] is True
    assert result["overall_score"] == 90
    assert result["dimensions"]["knowledge_accuracy"].get("hallucination_confidence") == 1.0


async def test_review_merges_hallucination_issues_into_accuracy(monkeypatch):
    class FakeLLM:
        async def chat(self, **kwargs):
            return {"content": _review_json(90), "model": "fake", "usage": {}}

    async def fake_validate(**kwargs):
        return ValidationResult(passed=False, issues=["可能夸大"], confidence=0.5)

    monkeypatch.setattr(review_module, "get_llm_client", lambda: FakeLLM())
    monkeypatch.setattr(review_module.anti_hallucination, "validate", fake_validate)

    result = await ReviewAgent().review(
        content={"knowledge": "内容"},
        knowledge_point="栈",
    )
    ka = result["dimensions"]["knowledge_accuracy"]
    assert "[防幻觉] 可能夸大" in ka["issues"]
    # 90 - (1-0.5)*30 = 75
    assert ka["score"] == 75


def test_hot_query_index_names_fit_postgres_identifier_limit():
    """索引名不超过 PostgreSQL 63 字节上限，且不重复"""
    names = []
    for stmt in HOT_QUERY_INDEXES:
        name = stmt.split("IF NOT EXISTS", 1)[1].strip().split()[0]
        names.append(name)
        assert len(name.encode("utf-8")) <= 63
    assert len(names) == len(set(names))


def test_chat_history_limit_is_bounded():
    assert 0 < HISTORY_LIMIT <= 50


def test_learning_package_route_not_shadowed_by_resource_id():
    """GET /resource/learning-package 必须先于 GET /resource/{resource_id} 注册，否则会被当成资源 ID"""
    from app.api.resource import router

    paths = [getattr(r, "path", "") for r in router.routes]
    assert "/learning-package" in paths and "/{resource_id}" in paths
    assert paths.index("/learning-package") < paths.index("/{resource_id}")
    assert paths.index("/count") < paths.index("/{resource_id}")
