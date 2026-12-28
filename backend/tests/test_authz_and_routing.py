"""本轮修复回归：学习计划越权/幂等、未鉴权接口、路由与入参边界。"""

import uuid

import pytest
from httpx import AsyncClient, ASGITransport
from pydantic import ValidationError

from app.main import app
from app.core.dependencies import get_current_user
from app.api import study_plan as study_plan_api
from app.api.chat import _quick_route as chat_quick_route
from app.agents.master_agent import _quick_route as master_quick_route
from app.api.resource import ExerciseGenerateRequest, LearningPackageRequest
from app.models.student import Student
from app.services.study_plan_service import StudyPlanService


class _FakeUser:
    def __init__(self):
        self.id = uuid.uuid4()
        self.role = "student"
        self.student_no = "qa"


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
def fake_user():
    user = _FakeUser()
    app.dependency_overrides[get_current_user] = lambda: user
    yield user
    app.dependency_overrides.pop(get_current_user, None)


# ---------------------------------------------------------------- 鉴权

@pytest.mark.asyncio
async def test_learning_guide_requires_auth(client):
    """学习指引会调用 LLM，未登录必须拒绝，避免匿名刷额度"""
    r = await client.post(
        "/api/v1/study-plan/learning-guide",
        json={"knowledge_point": "栈"},
    )
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_exercise_generate_rejects_other_student(client, fake_user):
    other = str(uuid.uuid4())
    r = await client.post(
        "/api/v1/resource/exercises/generate",
        json={"student_id": other, "knowledge_point": "栈", "count": 3},
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_exercise_generate_stream_rejects_other_student(client, fake_user):
    other = str(uuid.uuid4())
    r = await client.post(
        "/api/v1/resource/exercises/generate/stream",
        json={"student_id": other, "knowledge_point": "栈", "count": 3},
    )
    assert r.status_code == 403


# ---------------------------------------------------------------- 学习计划归属

@pytest.mark.asyncio
async def test_get_plan_passes_current_student_and_returns_404(client, fake_user, monkeypatch):
    captured = {}

    async def fake_get(db, plan_id, student_id=None):
        captured["student_id"] = student_id
        return None

    monkeypatch.setattr(study_plan_api.study_plan_service, "get_study_plan", fake_get)
    r = await client.get(f"/api/v1/study-plan/{uuid.uuid4()}")
    assert r.status_code == 404
    assert captured["student_id"] == str(fake_user.id)


@pytest.mark.asyncio
async def test_complete_step_passes_student_and_maps_value_error(client, fake_user, monkeypatch):
    captured = {}

    async def fake_complete(db, plan_id, step_id, student_id=None):
        captured["student_id"] = student_id
        raise ValueError("学习步骤不存在")

    monkeypatch.setattr(study_plan_api.study_plan_service, "complete_step", fake_complete)
    r = await client.post(
        f"/api/v1/study-plan/{uuid.uuid4()}/complete-step",
        json={"step_id": str(uuid.uuid4())},
    )
    assert r.status_code == 404
    assert captured["student_id"] == str(fake_user.id)


# ---------------------------------------------------------------- 服务层逻辑

class _FakeDb:
    """仅用于验证参数校验分支（不触发真实 SQL）"""

    def __init__(self, execute_results):
        self._results = list(execute_results)
        self.rollbacks = 0

    async def execute(self, stmt):
        return self._results.pop(0)

    async def rollback(self):
        self.rollbacks += 1


class _ScalarResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value

    def scalar(self):
        return self._value


@pytest.mark.asyncio
async def test_complete_step_binds_step_to_plan():
    """步骤不属于该计划时必须拒绝（不能凭 step_id 改别人的步骤）"""
    service = StudyPlanService()

    class _Plan:
        id = uuid.uuid4()
        total_steps = 3
        completed_steps = 0
        status = "learning"

    plan = _Plan()
    db = _FakeDb([_ScalarResult(plan), _ScalarResult(None)])
    with pytest.raises(ValueError, match="学习步骤不存在"):
        await service.complete_step(
            db=db,
            plan_id=str(plan.id),
            step_id=str(uuid.uuid4()),
            student_id=str(uuid.uuid4()),
        )
    assert db.rollbacks == 1


# ---------------------------------------------------------------- 意图路由

def test_short_question_with_explain_word_routes_to_tutor():
    """“用一句话解释什么是栈”应是即时问答，而不是几十秒的整篇文档生成"""
    for fn in (chat_quick_route, master_quick_route):
        assert fn("用一句话解释什么是栈") == "tutor"
        assert fn("讲解一下什么是栈？") == "tutor"
        # 明确要资料仍走文档生成
        assert fn("给我一份讲解栈的学习材料") == "document"
        assert fn("讲解一下计算程序") == "document"


def test_plan_request_beats_question_word():
    assert master_quick_route("怎么规划学习路径") == "path"


# ---------------------------------------------------------------- 入参边界

def test_exercise_request_count_bounds():
    req = ExerciseGenerateRequest(student_id=str(uuid.uuid4()), knowledge_point="栈", count=30)
    assert req.count == 30
    with pytest.raises(ValidationError):
        ExerciseGenerateRequest(student_id=str(uuid.uuid4()), knowledge_point="栈", count=31)
    with pytest.raises(ValidationError):
        ExerciseGenerateRequest(student_id=str(uuid.uuid4()), knowledge_point="栈", count=0)


def test_learning_package_phase_must_be_known():
    with pytest.raises(ValidationError):
        LearningPackageRequest(student_id=str(uuid.uuid4()), knowledge_point="栈", phase="unknown")
    req = LearningPackageRequest(student_id=str(uuid.uuid4()), knowledge_point="栈", phase="learn")
    assert req.force is False


def test_fallback_questions_do_not_hardcode_ai_course():
    from app.services.chat_recommendation_service import FALLBACK_QUESTIONS
    text = " ".join(q["text"] for q in FALLBACK_QUESTIONS)
    for word in ("A*", "CNN", "监督学习", "搜索算法"):
        assert word not in text
