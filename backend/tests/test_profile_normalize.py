"""画像维度规范化测试（防止中英混杂键 / 非法值）"""

from app.core.profile_dimensions import normalize_dim_key, normalize_dimensions


def test_normalize_dim_key_maps_chinese_and_aliases():
    assert normalize_dim_key("comprehension") == "comprehension"
    assert normalize_dim_key("理解力") == "comprehension"
    assert normalize_dim_key("理解") == "comprehension"
    assert normalize_dim_key("学习目标") == "learning_goal"
    assert normalize_dim_key("Knowledge_Base") == "knowledge_base"
    assert normalize_dim_key("不存在的维度") is None
    assert normalize_dim_key(None) is None


def test_normalize_dimensions_prefers_canonical_and_drops_unknown():
    raw = {
        "comprehension": {"score": 60, "confidence": 0.5},
        "理解力": {"score": 77, "confidence": 0.9},  # 重复别名应被忽略
        "memory": 55,  # 纯数字值转成 dict
        "学习目标": {"score": 66, "confidence": 0.3},
        "unknown_key": 10,
    }
    out = normalize_dimensions(raw)
    assert set(out.keys()) == {"comprehension", "memory", "learning_goal"}
    assert out["comprehension"] == {"score": 60.0, "confidence": 0.5}
    assert out["memory"] == {"score": 55.0, "confidence": 0.2}
    assert out["learning_goal"]["score"] == 66.0


def test_normalize_dimensions_handles_garbage():
    assert normalize_dimensions(None) == {}
    assert normalize_dimensions("bad") == {}
    assert normalize_dimensions({"memory": "not-a-number"}) == {}
