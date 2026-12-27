"""7-dimension profile definitions — shared across agents."""

# 7 个学习画像维度
DIMENSIONS = [
    "comprehension",
    "memory",
    "application",
    "imagination",
    "focus",
    "knowledge_base",
    "learning_goal",
]

# 维度中文名
DIM_CN = {
    "comprehension": "理解力",
    "memory": "记忆力",
    "application": "应用转化",
    "imagination": "想象力",
    "focus": "专注力",
    "knowledge_base": "知识基础",
    "learning_goal": "学习目标",
}

# 维度详细说明
DIMENSION_DETAILS = """
- 理解力 (comprehension): 学习新概念的速度——需要反复讲才能懂，还是能自己快速理解
- 记忆力 (memory): 知识的保持能力——容易忘，还是能长期记住
- 应用转化 (application): 学了会不会用——能主动把知识用到实际问题中吗
- 想象力 (imagination): 会不会换角度思考——习惯固定套路，还是常想出新办法
- 专注力 (focus): 能专心学多久——容易分心，还是能长时间沉浸
- 知识基础 (knowledge_base): 先修知识掌握程度——基础扎实还是需要补课
- 学习目标 (learning_goal): 学习目的——考研/工作/竞赛/兴趣爱好"""

# 维度相关关键词，用于客观置信度计算
DIMENSION_KEYWORDS = {
    "comprehension": ["理解", "懂", "明白", "学会", "搞懂", "领悟", "清楚"],
    "memory": ["记住", "忘记", "记得", "印象", "背", "记忆", "忘", "回忆", "想起"],
    "application": ["用", "实践", "应用", "做", "动手", "操作", "项目", "实战", "用到"],
    "imagination": ["想", "创意", "新方法", "类比", "比喻", "创新", "换个角度", "联想"],
    "focus": ["专注", "分心", "专心", "沉浸", "心流", "集中", "走神", "刷手机", "坐不住"],
    "knowledge_base": ["基础", "先修", "学过", "了解", "掌握", "水平", "程度", "入门", "零基础"],
    "learning_goal": ["考研", "工作", "竞赛", "兴趣", "目标", "计划", "未来", "方向", "目的"],
}

# 初始分数
INITIAL_SCORE = 50
INITIAL_CONFIDENCE = 0.2
CONFIDENCE_THRESHOLD = 0.7


# ── 维度键规范化（防止 LLM 返回中文/别名键造成中英混杂）──
# 值统一为 {"score": float, "confidence": float}
_DIM_ALIASES: dict[str, str] = {}
for _k, _cn in DIM_CN.items():
    _DIM_ALIASES[_k] = _k
    _DIM_ALIASES[_cn] = _k
_DIM_ALIASES.update({
    "理解": "comprehension",
    "理解能力": "comprehension",
    "学习理解": "comprehension",
    "记忆": "memory",
    "记忆能力": "memory",
    "应用": "application",
    "应用能力": "application",
    "知识应用": "application",
    "想象": "imagination",
    "想象能力": "imagination",
    "专注": "focus",
    "专注能力": "focus",
    "注意力": "focus",
    "基础": "knowledge_base",
    "知识储备": "knowledge_base",
    "基础知识": "knowledge_base",
    "目标": "learning_goal",
    "学习目标": "learning_goal",
    "学习动机": "learning_goal",
})


def normalize_dim_key(key) -> str | None:
    """把任意维度写法映射到 7 个标准英文 key；无法识别返回 None"""
    if not isinstance(key, str):
        return None
    k = key.strip()
    if not k:
        return None
    if k in DIMENSIONS:
        return k
    if k in _DIM_ALIASES:
        return _DIM_ALIASES[k]
    low = k.lower().replace("-", "_").replace(" ", "_")
    if low in DIMENSIONS:
        return low
    if low in _DIM_ALIASES:
        return _DIM_ALIASES[low]
    return None


def _coerce_dim_value(value) -> dict | None:
    """把维度值标准化为 {score: float, confidence: float}"""
    if isinstance(value, dict):
        try:
            score = float(value.get("score", 50))
        except (TypeError, ValueError):
            return None
        try:
            confidence = float(value.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        return {"score": max(0.0, min(100.0, score)), "confidence": max(0.0, min(1.0, confidence))}
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return {"score": max(0.0, min(100.0, float(value))), "confidence": 0.2}
    return None


def normalize_dimensions(dims) -> dict:
    """把画像 dimensions 字典规范化为只有 7 个标准英文 key 的结构。

    - 中文/别名键映射到标准 key；无法识别的键丢弃
    - 标准英文键优先；别名键仅在标准键缺失时补位（避免重复叠加）
    - 值统一为 {"score", "confidence"}
    """
    if not isinstance(dims, dict):
        return {}
    out: dict[str, dict] = {}
    # 第一遍：标准英文 key
    for raw_key, value in dims.items():
        if not isinstance(raw_key, str) or raw_key.strip() not in DIMENSIONS:
            continue
        coerced = _coerce_dim_value(value)
        if coerced is not None:
            out[raw_key.strip()] = coerced
    # 第二遍：中文/别名键补位
    for raw_key, value in dims.items():
        if isinstance(raw_key, str) and raw_key.strip() in DIMENSIONS:
            continue
        canon = normalize_dim_key(raw_key)
        if not canon or canon in out:
            continue
        coerced = _coerce_dim_value(value)
        if coerced is not None:
            out[canon] = coerced
    return out
