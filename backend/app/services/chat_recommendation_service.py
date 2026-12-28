"""对话页推荐服务 — 基于画像/评估/对话/题库/学习路径/资源的多维问题推荐"""

import uuid
import logging
from datetime import datetime, timedelta, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc
from app.models.student_profile import StudentProfile
from app.models.learning_record import LearningRecord
from app.models.chat_session import ChatSession
from app.models.chat_message import ChatMessage
from app.models.resource import Resource
from app.models.study_plan import LearningPath

logger = logging.getLogger(__name__)

# 兜底问题：不绑定具体学科，新用户也能得到可操作的建议
FALLBACK_QUESTIONS = [
    {"text": "画一张思维导图梳理最近学的知识点", "tag": "梳理", "tagClass": "tag-info", "reason": "用知识结构图建立体系"},
    {"text": "出 5 道最近知识点的练习题", "tag": "练习", "tagClass": "tag-warm", "reason": "用练习检验掌握情况"},
    {"text": "给我一份最近知识点的学习材料", "tag": "资料", "tagClass": "tag-green", "reason": "系统学习核心内容"},
    {"text": "帮我制定一份学习计划", "tag": "路径", "tagClass": "tag-dark", "reason": "按计划推进学习进度"},
]

QUESTION_TEMPLATES = {
    "profile": [
        ("讲解{topic}的核心概念", "薄弱", "tag-warm"),
        ("梳理{topic}的知识框架", "薄弱", "tag-warm"),
    ],
    "evaluation": [
        ("做几道{topic}的练习题巩固", "练习", "tag-warm"),
        ("分析{topic}的常见易错点", "练习", "tag-warm"),
    ],
    "chat": [
        ("继续深入{topic}的应用场景", "进阶", "tag-info"),
        ("{topic}与已学知识的关联", "拓展", "tag-green"),
    ],
    "tiku": [
        ("针对{topic}的易错题专项训练", "易错", "tag-warm"),
        ("总结{topic}的答题技巧", "技巧", "tag-info"),
    ],
    "path": [
        ("按学习计划推进{topic}", "路径", "tag-dark"),
        ("预习{topic}的预备知识", "路径", "tag-dark"),
    ],
    "resource": [
        ("继续学习{topic}的重点内容", "继续", "tag-info"),
        ("针对{topic}做几道巩固练习", "练习", "tag-warm"),
    ],
}

SOURCE_LABELS = {
    "profile": "画像薄弱项建议加强",
    "evaluation": "评估报告显示掌握不足",
    "chat": "近期对话提及，建议深入",
    "tiku": "练习正确率偏低",
    "path": "学习路径当前阶段",
    "resource": "最近生成的学习资源",
}


class ChatRecommendationService:
    """对话页推荐服务"""

    async def get_recommendations(
        self,
        db: AsyncSession,
        student_id: str,
        session_id: str | None = None,
        count: int = 4,
    ) -> list[dict]:
        sid = uuid.UUID(student_id)
        scored = await self._collect_and_score(db, sid, session_id)

        # 去重（相同 text 只保留第一个）
        seen = set()
        deduped = []
        for q in scored:
            if q["text"] not in seen:
                seen.add(q["text"])
                deduped.append(q)

        result = deduped[:count]
        # 不足 count 条时用 fallback 补
        if len(result) < count:
            fallback_texts = {q["text"] for q in result}
            for fb in FALLBACK_QUESTIONS:
                if len(result) >= count:
                    break
                if fb["text"] not in fallback_texts:
                    result.append(dict(fb))
                    fallback_texts.add(fb["text"])
        return result

    @staticmethod
    def _record(
        candidates: dict[str, float],
        sources: dict[str, str],
        kp: str | None,
        score: float,
        source: str,
    ) -> None:
        """登记候选知识点；分数更高时覆盖来源，同分保留先匹配到的来源"""
        if not isinstance(kp, str):
            return
        kp = kp.strip()
        if not kp or len(kp) > 30:
            return
        if score > candidates.get(kp, 0):
            candidates[kp] = score
            sources[kp] = source

    async def _collect_and_score(
        self, db: AsyncSession, sid: uuid.UUID, session_id: str | None
    ) -> list[dict]:
        """从画像/评估/资源/对话/题库/路径收集候选知识点并打分"""
        candidates: dict[str, float] = {}
        sources: dict[str, str] = {}
        thirty_days_ago = datetime.now(timezone.utc) - timedelta(days=30)

        # 1. 画像薄弱项 (weight 0.30)
        profile_result = await db.execute(
            select(StudentProfile).where(StudentProfile.student_id == sid).limit(1)
        )
        profile = profile_result.scalar_one_or_none()
        if profile and profile.dimensions:
            dims = profile.dimensions if isinstance(profile.dimensions, dict) else {}
            weak_topics = dims.get("weak_topics", [])
            if isinstance(weak_topics, list):
                for topic in weak_topics:
                    self._record(candidates, sources, topic, 0.30, "profile")

        # 2. 评估掌握度 (weight 0.25) — learning_records 平均分低的 KPs
        lr_result = await db.execute(
            select(
                LearningRecord.knowledge_point,
                func.avg(LearningRecord.score).label("avg_score"),
            )
            .where(
                LearningRecord.student_id == sid,
                LearningRecord.knowledge_point.isnot(None),
                LearningRecord.score.isnot(None),
            )
            .group_by(LearningRecord.knowledge_point)
        )
        for row in lr_result.all():
            kp, avg = row.knowledge_point, row.avg_score
            if kp and avg is not None and avg < 60:
                self._record(candidates, sources, kp, 0.25 * (1 - avg / 100), "evaluation")

        # 3. 最近生成/学习的资源 (weight 0.22)
        resource_result = await db.execute(
            select(Resource.knowledge_point)
            .where(
                Resource.student_id == sid,
                Resource.knowledge_point.isnot(None),
                Resource.created_at >= thirty_days_ago,
            )
            .order_by(desc(Resource.created_at))
            .limit(30)
        )
        for (kp,) in resource_result.all():
            self._record(candidates, sources, kp, 0.22, "resource")

        # 4. 近期对话上下文 (weight 0.18)
        chat_result = await db.execute(
            select(ChatMessage.content, ChatMessage.created_at)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatSession.student_id == sid)
            .order_by(desc(ChatMessage.created_at))
            .limit(200)
        )
        chat_kp_count: dict[str, int] = {}
        for content, created_at in chat_result.all():
            if created_at and created_at < thirty_days_ago:
                continue
            if not content:
                continue
            # 已收集的 KP 在对话中出现，或从对话文本中提取出的 KP
            for kp in list(candidates.keys()) + self._extract_kps_from_text(content):
                if kp and kp in content:
                    chat_kp_count[kp] = chat_kp_count.get(kp, 0) + 1
        for kp, cnt in chat_kp_count.items():
            if cnt >= 2:
                self._record(candidates, sources, kp, 0.18, "chat")

        # 5. 题库正确率缺口 (weight 0.15)
        ex_result = await db.execute(
            select(
                LearningRecord.knowledge_point,
                func.avg(LearningRecord.score).label("avg_score"),
            )
            .where(
                LearningRecord.student_id == sid,
                LearningRecord.knowledge_point.isnot(None),
                LearningRecord.action == "exercise",
                LearningRecord.score.isnot(None),
            )
            .group_by(LearningRecord.knowledge_point)
        )
        for row in ex_result.all():
            kp, avg = row.knowledge_point, row.avg_score
            if kp and avg is not None and avg < 60:
                self._record(candidates, sources, kp, 0.15 * (1 - avg / 100), "tiku")

        # 6. 学习路径当前/待学节点 (weight 0.12)
        path_result = await db.execute(
            select(LearningPath)
            .where(LearningPath.student_id == sid, LearningPath.status == "active")
            .order_by(desc(LearningPath.created_at))
            .limit(1)
        )
        path = path_result.scalar_one_or_none()
        if path and isinstance(path.nodes, list):
            nodes = [
                n for n in path.nodes
                if isinstance(n, dict) and n.get("knowledge_point")
            ]
            nodes.sort(key=lambda n: n.get("order", 0))
            current_nodes = [n for n in nodes if n.get("status") == "current"][:1]
            pending_nodes = [n for n in nodes if n.get("status") == "pending"][:2]
            for node in current_nodes + pending_nodes:
                self._record(candidates, sources, node.get("knowledge_point"), 0.12, "path")

        if not candidates:
            return []

        # 排序并生成问题
        sorted_kps = sorted(candidates.items(), key=lambda x: x[1], reverse=True)
        questions = []
        for kp, _score in sorted_kps:
            source = sources.get(kp, "chat")
            templates = QUESTION_TEMPLATES.get(source, QUESTION_TEMPLATES["profile"])
            for tmpl_text, tag, tag_class in templates:
                text = tmpl_text.replace("{topic}", kp)
                questions.append({
                    "text": text,
                    "tag": tag,
                    "tagClass": tag_class,
                    "reason": f"{kp} — {self._source_label(source)}",
                })
        return questions

    def _source_label(self, source: str) -> str:
        return SOURCE_LABELS.get(source, "个性化推荐")

    def _extract_kps_from_text(self, text: str) -> list[str]:
        """从聊天文本中提取可能的知识点关键词"""
        import re
        # 常见的知识点关键词模式
        patterns = [
            r"(?:讲解|学习|关于|了解|掌握|复习|练习)\s*[：:]\s*([^，。！？\n]{2,30})",
            r"([^，。！？\n]{2,30})(?:的(?:原理|概念|应用|算法|方法|步骤|特点|区别|优缺点))",
        ]
        kps = []
        for p in patterns:
            for m in re.finditer(p, text):
                kp = m.group(1).strip()
                if 2 <= len(kp) <= 30:
                    kps.append(kp)
        return kps


chat_recommendation_service = ChatRecommendationService()
