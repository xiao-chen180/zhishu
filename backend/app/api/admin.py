"""Admin API — 管理后台"""
import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, delete, func as sa_func, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, require_admin
from app.models.student import Student
from app.models.student_profile import StudentProfile

from app.models.chat_session import ChatSession
from app.models.chat_message import ChatMessage
from app.models.learning_record import LearningRecord
from app.models.learning_activity_log import LearningActivityLog
from app.models.evaluation_report import EvaluationReport
from app.models.document_chunk import DocumentChunk
from app.models.resource import Resource
from app.models.exercise import Exercise
from app.models.exercise_bank import ExerciseBank
from app.models.wrong_question import WrongQuestion
from app.models.study_plan import StudyPlan, StudyPlanStep, LearningPath
from app.core.agent_metrics import agent_metrics

logger = logging.getLogger(__name__)

router = APIRouter()


def _require_admin(user: Student):
    """兼容旧调用，委托给共享依赖"""
    require_admin(user)


# ====================================================================
# 仪表盘统计
# ====================================================================

@router.get("/stats")
async def get_stats(
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    _require_admin(user)

    # 以北京时间（UTC+8）作为“今日”分界，避免 0:00-8:00 统计错位
    cst = timezone(timedelta(hours=8))
    today_start = datetime.now(cst).replace(hour=0, minute=0, second=0, microsecond=0)

    # 并行执行所有计数查询

    [
        user_count,
        admin_count,
        chat_count,
        doc_count,
        exercise_count,
        today_active,
    ] = await asyncio.gather(
        db.execute(select(sa_func.count()).select_from(Student).where(Student.role == "student")),
        db.execute(select(sa_func.count()).select_from(Student).where(Student.role == "admin")),
        db.execute(select(sa_func.count()).select_from(ChatSession)),
        db.execute(select(sa_func.count()).select_from(DocumentChunk)),
        db.execute(select(sa_func.count()).select_from(ExerciseBank)),
        db.execute(
            select(sa_func.count(sa_func.distinct(LearningRecord.student_id)))
            .where(LearningRecord.created_at >= today_start)
        ),
    )

    user_count = user_count.scalar() or 0
    admin_count = admin_count.scalar() or 0
    chat_count = chat_count.scalar() or 0
    doc_count = doc_count.scalar() or 0
    exercise_count = exercise_count.scalar() or 0
    today_active = today_active.scalar() or 0

    return {
        # total_users 为全部账号（学生 + 管理员），“学生数”由前端 total_users - admin_count 得出
        "total_users": user_count + admin_count,
        "student_count": user_count,
        "admin_count": admin_count,
        "total_exercises": exercise_count,
        "total_chats": chat_count,
        "total_documents": doc_count,
        "today_active": today_active,
    }


# ====================================================================
# 7天趋势
# ====================================================================

@router.get("/trends")
async def get_trends(
    days: int = Query(7, ge=1, le=30),
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    _require_admin(user)

    # 按北京时间分天统计，避免 UTC 日期与本地日期错位
    cst = timezone(timedelta(hours=8))
    now = datetime.now(cst)
    day_start_base = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start_base + timedelta(days=days)
    local_day = sa_func.date(sa_func.timezone("Asia/Shanghai", Student.created_at))

    # 批量查询注册趋势
    reg_rows = (await db.execute(
        select(
            local_day.label("day"),
            sa_func.count().label("cnt"),
        )
        .where(Student.created_at >= day_start_base, Student.created_at < day_end)
        .group_by(local_day)
    )).all()
    reg_map = {str(r.day): r.cnt for r in reg_rows}

    labels = []
    registrations = []
    for i in range(days - 1, -1, -1):
        d = (now - timedelta(days=i)).replace(hour=0, minute=0, second=0, microsecond=0)
        day_str = d.strftime("%Y-%m-%d")
        labels.append(d.strftime("%m-%d"))
        registrations.append(reg_map.get(day_str, 0))

    return {
        "labels": labels,
        "registrations": registrations,
    }


# ====================================================================
# 用户管理
# ====================================================================

@router.get("/users")
async def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str | None = None,
    role: str | None = None,
    sort: str = Query("created_at", pattern="^(created_at|last_login)$"),
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    _require_admin(user)

    q = select(Student)
    count_q = select(sa_func.count()).select_from(Student)

    if search:
        ilike = f"%{search}%"
        q = q.where(Student.name.ilike(ilike) | Student.student_no.ilike(ilike))
        count_q = count_q.where(Student.name.ilike(ilike) | Student.student_no.ilike(ilike))
    if role:
        q = q.where(Student.role == role)
        count_q = count_q.where(Student.role == role)

    total = (await db.execute(count_q)).scalar() or 0
    order_col = Student.last_login.desc().nullslast() if sort == "last_login" else Student.created_at.desc()
    result = await db.execute(
        q.order_by(order_col, Student.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )
    students = result.scalars().all()

    # 批量查询每个学生的练习题数
    student_ids = [s.id for s in students]
    ex_counts: dict = {}
    if student_ids:
        ex_result = await db.execute(
            select(ExerciseBank.created_by, sa_func.count(ExerciseBank.id))
            .where(ExerciseBank.created_by.in_(student_ids))
            .group_by(ExerciseBank.created_by)
        )
        ex_counts = {row[0]: row[1] for row in ex_result.all()}

    items = []
    for student in students:
        items.append({
            "id": str(student.id),
            "student_no": student.student_no,
            "name": student.name,
            "email": student.email or "",
            "role": student.role or "student",
            "is_active": student.is_active if student.is_active is not None else True,
            "exercise_count": ex_counts.get(student.id, 0),
            "last_login": student.last_login.isoformat() if student.last_login else None,
            "created_at": student.created_at.isoformat() if student.created_at else None,
        })

    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/users/{student_id}")
async def get_user_detail(
    student_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    _require_admin(user)

    result = await db.execute(select(Student).where(Student.id == student_id))
    target = result.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")

    return {
        "id": str(target.id),
        "student_no": target.student_no,
        "name": target.name,
        "email": target.email or "",
        "role": target.role or "student",
        "is_active": target.is_active if target.is_active is not None else True,
        "last_login": target.last_login.isoformat() if target.last_login else None,
        "created_at": target.created_at.isoformat() if target.created_at else None,
    }


class UserUpdate(BaseModel):
    is_active: bool | None = None
    name: str | None = None


@router.put("/users/{student_id}")
async def update_user(
    student_id: uuid.UUID,
    req: UserUpdate,
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    _require_admin(user)

    result = await db.execute(select(Student).where(Student.id == student_id))
    target = result.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")

    if req.is_active is not None:
        target.is_active = req.is_active
    if req.name is not None:
        target.name = req.name

    await db.commit()
    return {"message": "更新成功"}


@router.delete("/users/{student_id}")
async def delete_user(
    student_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    """删除用户及其所有关联数据（事务内完成）"""
    _require_admin(user)

    # 1. 查找目标用户
    result = await db.execute(select(Student).where(Student.id == student_id))
    target = result.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")

    # 2. 安全检查
    if target.role == "admin":
        raise HTTPException(status_code=400, detail="不能删除管理员账号")
    if target.id == user.id:
        raise HTTPException(status_code=400, detail="不能删除自己的账号")

    # 3. 按依赖顺序级联删除（覆盖学生所有关联表，避免孤儿数据）
    # 3a. chat_messages（通过 chat_sessions 间接关联）+ chat_sessions
    sessions_subq = select(ChatSession.id).where(ChatSession.student_id == student_id)
    await db.execute(
        delete(ChatMessage).where(ChatMessage.session_id.in_(sessions_subq))
    )
    await db.execute(delete(ChatSession).where(ChatSession.student_id == student_id))
    # 3b. study_plan_steps（通过 study_plans 间接关联）+ study_plans + learning_path_plans
    plans_subq = select(StudyPlan.id).where(StudyPlan.student_id == student_id)
    await db.execute(delete(StudyPlanStep).where(StudyPlanStep.plan_id.in_(plans_subq)))
    await db.execute(delete(StudyPlan).where(StudyPlan.student_id == student_id))
    await db.execute(delete(LearningPath).where(LearningPath.student_id == student_id))
    # 3c. 学习记录 / 行为日志 / 评估报告 / 错题 / 资源 / 练习
    await db.execute(delete(LearningRecord).where(LearningRecord.student_id == student_id))
    await db.execute(delete(LearningActivityLog).where(LearningActivityLog.student_id == student_id))
    await db.execute(delete(EvaluationReport).where(EvaluationReport.student_id == student_id))
    await db.execute(delete(WrongQuestion).where(WrongQuestion.student_id == student_id))
    await db.execute(delete(Resource).where(Resource.student_id == student_id))
    await db.execute(delete(Exercise).where(Exercise.student_id == student_id))
    await db.execute(delete(ExerciseBank).where(ExerciseBank.created_by == student_id))
    # 3d. student_profiles（有 FK，必须在 student 之前删）
    await db.execute(delete(StudentProfile).where(StudentProfile.student_id == student_id))
    # 3e. 最后删 student
    await db.execute(delete(Student).where(Student.id == student_id))

    await db.commit()
    return {"message": f"已删除用户「{target.name}」及其所有关联数据"}





# ====================================================================
# 对话记录管理
# ====================================================================

@router.get("/chats")
async def list_chats(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    student_id: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    _require_admin(user)

    stu_sub = select(Student.id, Student.name).subquery()
    msg_sub = (
        select(ChatMessage.session_id, sa_func.count().label("message_count"))
        .group_by(ChatMessage.session_id)
    ).subquery()

    q = (
        select(
            ChatSession,
            sa_func.coalesce(stu_sub.c.name, "未知").label("student_name"),
            sa_func.coalesce(msg_sub.c.message_count, 0).label("message_count"),
        )
        .outerjoin(stu_sub, ChatSession.student_id == stu_sub.c.id)
        .outerjoin(msg_sub, ChatSession.id == msg_sub.c.session_id)
    )
    count_q = select(sa_func.count()).select_from(ChatSession)

    if student_id:
        q = q.where(ChatSession.student_id == student_id)
        count_q = count_q.where(ChatSession.student_id == student_id)

    total = (await db.execute(count_q)).scalar() or 0
    result = await db.execute(
        q.order_by(ChatSession.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )
    rows = result.all()

    items = []
    for r in rows:
        chat_obj = r[0]  # ChatSession object
        items.append({
            "id": str(chat_obj.id),
            "student_id": str(chat_obj.student_id),
            "student_name": r.student_name,
            "title": chat_obj.title or "",
            "message_count": r.message_count,
            "created_at": chat_obj.created_at.isoformat() if chat_obj.created_at else None,
        })

    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.delete("/chats/{session_id}")
async def delete_chat_session(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    """删除对话会话及其消息"""
    _require_admin(user)
    result = await db.execute(select(ChatSession).where(ChatSession.id == session_id))
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    await db.execute(delete(ChatMessage).where(ChatMessage.session_id == session_id))
    await db.execute(delete(ChatSession).where(ChatSession.id == session_id))
    await db.commit()
    return {"message": "已删除会话及其消息"}


@router.get("/chats/{session_id}/messages")
async def get_chat_messages(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    _require_admin(user)

    result = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at)
    )
    rows = result.scalars().all()

    items = []
    for r in rows:
        content = r.content or ""
        # assistant 消息是 JSON，尝试解析
        if r.role == "assistant":
            try:
                parsed = json.loads(content)
                if isinstance(parsed, dict):
                    if parsed.get("type") == "tutor":
                        content = parsed.get("data", {}).get("answer", content)
                    elif parsed.get("type") == "multi":
                        content = parsed.get("data", {}).get("final_response", content)
            except (json.JSONDecodeError, TypeError):
                pass
        items.append({
            "id": str(r.id),
            "role": r.role,
            "content": content[:2000],  # 截断避免过大
            "created_at": r.created_at.isoformat() if r.created_at else None,
        })

    return {"items": items}


# ====================================================================
# Agent 监控
# ====================================================================

# ====================================================================
# 知识库文档管理
# ====================================================================

@router.get("/documents")
async def list_documents(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    _require_admin(user)

    # 按 source_file 分组统计
    q = (
        select(
            sa_func.coalesce(DocumentChunk.source_file, "未知来源").label("source_file"),
            sa_func.count().label("chunk_count"),
        )
        .group_by(DocumentChunk.source_file)
    )
    count_q = select(sa_func.count(sa_func.distinct(DocumentChunk.source_file)))

    if search:
        ilike = f"%{search}%"
        q = q.where(DocumentChunk.source_file.ilike(ilike))
        count_q = count_q.where(DocumentChunk.source_file.ilike(ilike))

    total = (await db.execute(count_q)).scalar() or 0
    result = await db.execute(q.order_by(sa_func.count().desc()).offset((page - 1) * page_size).limit(page_size))
    rows = result.all()

    # 全部文档的总分块数（不受分页影响）
    chunks_q = select(sa_func.count()).select_from(DocumentChunk)
    if search:
        chunks_q = chunks_q.where(DocumentChunk.source_file.ilike(f"%{search}%"))
    total_chunks = (await db.execute(chunks_q)).scalar() or 0

    items = []
    for r in rows:
        items.append({
            "id": f"doc-{(page - 1) * page_size + len(items)}",
            "source_file": r.source_file,
            "chunk_count": r.chunk_count,
        })

    return {"items": items, "total": total, "total_chunks": total_chunks, "page": page, "page_size": page_size}


@router.delete("/documents")
async def delete_document(
    source_file: str = Query(..., min_length=1),
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    """按来源文件删除知识库文档（删除其全部分块）"""
    _require_admin(user)
    source_file = source_file.strip()
    result = await db.execute(
        delete(DocumentChunk).where(DocumentChunk.source_file == source_file)
    )
    if not result.rowcount:
        raise HTTPException(status_code=404, detail="文档不存在")
    await db.commit()
    return {"message": f"已删除文档「{source_file}」的 {result.rowcount} 个分块", "deleted_chunks": result.rowcount}


@router.get("/agents")
async def get_agents(
    user: Student = Depends(get_current_user),
):
    _require_admin(user)

    # 获取 Agent 指标
    agents = agent_metrics.get_all()

    # 获取系统资源
    cpu = 0.0
    mem_mb = 0.0
    try:
        import psutil
        cpu = psutil.cpu_percent(interval=0.1)
        proc = psutil.Process()
        mem_mb = proc.memory_info().rss / 1024 / 1024
    except Exception as e:
        logger.warning("psutil 获取系统资源失败: %s", e)

    return {
        "agents": agents,
        "system": {
            "cpu_percent": round(cpu, 1),
            "memory_mb": round(mem_mb, 1),
        },
    }
