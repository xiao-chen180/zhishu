"""题型规范与 CORS 默认值回归测试。"""

from app.core.config import Settings
from app.services.exercise_sanitize import normalize_exercise_type, sanitize_exercises


def test_cors_default_allows_localhost_and_loopback():
    default = Settings.model_fields["CORS_ORIGINS"].default
    assert "http://localhost:3000" in default
    assert "http://127.0.0.1:3000" in default


def test_cors_accepts_json_array_and_csv():
    s1 = Settings(CORS_ORIGINS='["http://localhost:3000","http://127.0.0.1:3000"]')
    assert s1.CORS_ORIGINS == ["http://localhost:3000", "http://127.0.0.1:3000"]
    s2 = Settings(CORS_ORIGINS="http://localhost:3000, http://127.0.0.1:3000")
    assert s2.CORS_ORIGINS == ["http://localhost:3000", "http://127.0.0.1:3000"]


def test_sanitize_exercises_only_keeps_choice_and_short_answer():
    raw = [
        {"type": "choice", "question": "Q1", "options": ["A", "B"], "answer": "A", "difficulty": 40},
        {"type": "judge", "question": "Q2", "answer": "正确", "explanation": "e"},
        {"type": "coding", "question": "Q3", "answer": "code"},
        {"type": "choice", "question": "Q4", "options": ["only"], "answer": "A"},
        {"type": "short_answer", "question": "Q5", "options": ["ignored"], "answer": "ans"},
        {"type": "choice", "question": "  "},
    ]
    result = sanitize_exercises(raw, kp="kp")
    assert [r["type"] for r in result] == ["choice", "short_answer", "short_answer", "short_answer", "short_answer"]
    assert result[0]["options"] == ["A", "B"]
    assert result[1]["options"] == []
    assert result[3]["type"] == "short_answer" and result[3]["options"] == []
    assert result[4]["options"] == []
    assert all(r["knowledge_point"] == "kp" for r in result)


def test_normalize_exercise_type():
    assert normalize_exercise_type("choice") == "choice"
    assert normalize_exercise_type("CHOICE") == "choice"
    assert normalize_exercise_type("judge") == "short_answer"
    assert normalize_exercise_type("coding") == "short_answer"
    assert normalize_exercise_type(None) == "short_answer"
