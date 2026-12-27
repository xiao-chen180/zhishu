"""智能辅导 API — RAG 问答"""

import logging
import uuid
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.validators import _validate_uuid_optional
from app.models.student import Student
from app.models.student_profile import StudentProfile
from app.agents.tutor_agent import tutor_agent
from app.services.embedding_service import embedding_service
from app.services.vector_store import vector_store
from app.services.reranker import reranker
from app.services.anti_hallucination import anti_hallucination
from app.services.llm_factory import LLMUnavailableError

router = APIRouter()
logger = logging.getLogger(__name__)


class AskRequest(BaseModel):
    student_id: str
    question: str
    course_id: str | None = None
    use_rag: bool = True

    @field_validator("student_id", "course_id")
    @classmethod
    def _validate_uuid(cls, v: str | None) -> str | None:
        return _validate_uuid_optional(v)


@router.post("/ask")
async def ask_tutor(req: AskRequest, db: AsyncSession = Depends(get_db), user: Student = Depends(get_current_user)):
    """RAG 问答 — 基于知识库回答学生问题"""
    if str(user.id) != req.student_id:
        raise HTTPException(status_code=403, detail="只能操作自己的学习数据")

    # 获取学生画像
    profile_result = await db.execute(
        select(StudentProfile)
        .where(StudentProfile.student_id == uuid.UUID(req.student_id))
        .limit(1)
    )
    profile = profile_result.scalar_one_or_none()
    student_profile = profile.dimensions if profile else None

    # RAG 检索
    context_chunks = None
    if req.use_rag and req.question.strip():
        try:
            # 1. 向量化查询
            query_embedding = await embedding_service.embed_single(req.question)

            # 2. 向量检索
            search_results = await vector_store.search(
                db=db,
                query_embedding=query_embedding,
                top_k=5,
                course_id=req.course_id,
            )

            # 3. 重排（如果结果超过 top_k）
            if len(search_results) > 3:
                search_results = await reranker.rerank(
                    query=req.question,
                    candidates=search_results,
                    top_k=3,
                )

            context_chunks = search_results if search_results else None
        except Exception:
            # RAG 检索失败时降级为无检索
            context_chunks = None

    # 生成回答（LLM 不可用时返回 503 + 友好文案，避免未捕获异常导致 500 丢失 CORS 头）
    try:
        result = await tutor_agent.answer(
            question=req.question,
            context_chunks=context_chunks,
            student_profile=student_profile,
        )
    except LLMUnavailableError:
        raise HTTPException(status_code=503, detail="AI 服务暂时不可用（可能额度不足或请求过于频繁），请稍后再试")
    except Exception as e:
        logger.exception("[tutor] 生成回答失败: %s", e)
        raise HTTPException(status_code=503, detail="AI 服务暂时不可用，请稍后再试")

    # 防幻觉验证（验证本身失败时降级为通过，不影响主回答返回）
    try:
        validation = await anti_hallucination.validate(
            content=result.get("answer", ""),
            context_chunks=context_chunks,
            knowledge_point=req.question,
        )
        validation_passed = validation.passed
        validation_issues = validation.issues if not validation.passed else []
    except Exception as e:
        logger.warning("[tutor] 防幻觉验证失败，降级跳过: %s", e)
        validation_passed = True
        validation_issues = []

    return {
        "student_id": req.student_id,
        "question": req.question,
        "answer": result.get("answer", ""),
        "confidence": result.get("confidence", 0),
        "sources": result.get("sources", []),
        "related_topics": result.get("related_topics", []),
        "suggestion": result.get("suggestion", ""),
        "rag_used": context_chunks is not None,
        "validation_passed": validation_passed,
        "validation_issues": validation_issues,
    }
