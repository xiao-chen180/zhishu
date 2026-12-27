"""练习题题型统一规范。

产品约定：题库与练习只包含两类题型——
- choice：选择题
- short_answer：简答题

历史数据或大模型偶发返回的 judge / coding 等题型，在入库与返回前统一规整为
简答题（保留题干、答案与解析），避免前端筛选出现产品未声明的题型。
"""

from typing import Any

ALLOWED_EXERCISE_TYPES = ("choice", "short_answer")


def normalize_exercise_type(raw: Any) -> str:
    """把任意题型值规整为 choice / short_answer 之一。"""
    value = str(raw or "").strip().lower()
    if value == "choice":
        return "choice"
    # short_answer 以及历史 judge / coding / fill 等均按简答题处理
    return "short_answer"


def sanitize_exercises(exercises: Any, kp: str = "") -> list[dict]:
    """规整题目字段：只保留 choice / short_answer，过滤空题与无效结构。"""
    out: list[dict] = []
    for ex in exercises if isinstance(exercises, list) else []:
        if not isinstance(ex, dict):
            continue
        q = str(ex.get("question") or "").strip()
        if not q:
            continue
        ex_type = str(ex.get("type") or ex.get("exercise_type") or "choice").strip().lower()
        if ex_type not in ALLOWED_EXERCISE_TYPES:
            ex_type = "short_answer"
        options = ex.get("options") if isinstance(ex.get("options"), list) else []
        if ex_type == "choice":
            options = [str(o).strip() for o in options if str(o).strip()]
            if len(options) < 2:
                ex_type = "short_answer"
        if ex_type != "choice":
            options = []
        answer = ex.get("answer")
        if isinstance(answer, list):
            answer = "；".join(str(a) for a in answer)
        try:
            difficulty = max(0, min(100, int(float(ex.get("difficulty", 50)))))
        except (TypeError, ValueError):
            difficulty = 50
        out.append({
            "type": ex_type,
            "question": q,
            "options": options,
            "answer": str(answer or "").strip(),
            "explanation": str(ex.get("explanation") or "").strip(),
            "difficulty": difficulty,
            "knowledge_point": str(ex.get("knowledge_point") or kp or "").strip() or kp,
        })
    return out
