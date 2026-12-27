"""效果评估 API — F5"""

import uuid
from datetime import date, datetime, timedelta, timezone
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, field_validator
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func as sa_func
from fastapi import HTTPException
from app.core.database import get_db
from app.core.dependencies import valid_student_id, get_current_user
from app.core.validators import _validate_uuid_optional
from app.models.student import Student
from app.models.evaluation_report import EvaluationReport
from app.models.learning_record import LearningRecord
from app.core.action_types import ACTION_MAP
from app.services.evaluation_service import evaluation_service

router = APIRouter()


class RecordActionRequest(BaseModel):
    student_id: str
    action: str  # view/complete/exercise/chat/generate
    resource_type: str | None = None
    resource_id: str | None = None
    knowledge_point: str | None = None
    score: float | None = None
    duration_seconds: int | None = None
    detail: dict | None = None
    course_id: str | None = None

    @field_validator("student_id", "course_id")
    @classmethod
    def _validate_uuid(cls, v: str | None) -> str | None:
        return _validate_uuid_optional(v)


@router.post("/record")
async def record_action(req: RecordActionRequest, db: AsyncSession = Depends(get_db), user: Student = Depends(get_current_user)):
    """记录学习行为"""
    if str(user.id) != req.student_id:
        raise HTTPException(status_code=403, detail="只能操作自己的学习数据")
    record = await evaluation_service.record_action(
        db=db,
        student_id=req.student_id,
        action=req.action,
        resource_type=req.resource_type,
        resource_id=req.resource_id,
        knowledge_point=req.knowledge_point,
        score=req.score,
        duration_seconds=req.duration_seconds,
        detail=req.detail,
        course_id=req.course_id,
    )
    return {"record_id": str(record.id), "status": "recorded"}


@router.get("/records/{student_id}")
async def list_learning_records(
    student_id: uuid.UUID = Depends(valid_student_id),
    days: int = Query(30, ge=0, le=3650),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    """学习记录明细（分页）— 供学习评估页「学习记录明细」使用

    days=0 表示全部时间；默认最近 30 天。
    """
    if user.id != student_id:
        raise HTTPException(status_code=403, detail="只能查看自己的数据")

    filters = [LearningRecord.student_id == student_id]
    if days > 0:
        filters.append(LearningRecord.created_at >= datetime.now(timezone.utc) - timedelta(days=days))

    total = (await db.execute(
        select(sa_func.count()).select_from(LearningRecord).where(*filters)
    )).scalar() or 0

    rows = (await db.execute(
        select(LearningRecord)
        .where(*filters)
        .order_by(LearningRecord.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )).scalars().all()

    items = []
    for r in rows:
        meta = ACTION_MAP.get(r.action)
        if not meta:
            # 未知 action 兜底，绝不把英文 action 直接展示给用户
            action_lower = (r.action or "").lower()
            if "study" in action_lower or "focus" in action_lower:
                meta = {"type": "study", "title": "学习活动", "color": "#6366F1"}
            elif "exercise" in action_lower or "quiz" in action_lower:
                meta = {"type": "exercise", "title": "做练习题", "color": "#F59E0B"}
            elif "chat" in action_lower:
                meta = {"type": "chat", "title": "智能对话", "color": "#8a9ba8"}
            else:
                meta = {"type": "resource", "title": "学习活动", "color": "#78716C"}
        kp = r.knowledge_point if (r.knowledge_point and not r.knowledge_point.isascii()) else None
        items.append({
            "id": str(r.id),
            "action": r.action,
            "action_type": meta["type"],
            "title": meta["title"],
            "color": meta["color"],
            "knowledge_point": kp,
            "score": r.score,
            "duration_seconds": r.duration_seconds,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        })

    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/stats/{student_id}")
async def get_statistics(
    student_id: uuid.UUID = Depends(valid_student_id),
    days: int = 30,
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    """获取学习统计"""
    if user.id != student_id:
        raise HTTPException(status_code=403, detail="只能查看自己的数据")
    stats = await evaluation_service.get_statistics(db, str(student_id), days)
    return stats


@router.get("/report/{student_id}")
async def get_evaluation_report(
    student_id: uuid.UUID = Depends(valid_student_id),
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    """获取学习评估报告"""
    if user.id != student_id:
        raise HTTPException(status_code=403, detail="只能查看自己的数据")
    report = await evaluation_service.get_evaluation_report(db, str(student_id))
    return report


@router.post("/report/{student_id}/regenerate")
async def regenerate_evaluation_report(
    student_id: uuid.UUID = Depends(valid_student_id),
    db: AsyncSession = Depends(get_db),
    user: Student = Depends(get_current_user),
):
    """重新生成学习评估报告"""
    if user.id != student_id:
        raise HTTPException(status_code=403, detail="只能操作自己的数据")

    # 删除今日旧缓存
    today = date.today()
    existing = await db.execute(
        select(EvaluationReport).where(
            EvaluationReport.student_id == student_id,
            EvaluationReport.report_date == today,
        ).limit(1)
    )
    old = existing.scalar_one_or_none()
    if old:
        await db.delete(old)
        await db.commit()

    # 重新生成
    report = await evaluation_service.get_evaluation_report(db, str(student_id))
    return report
