"""仪表盘真实统计与管理端知识点选项的回归测试。"""

from types import SimpleNamespace

from app.api.dashboard import _path_node_stats, _summarize_paths
from app.api.admin_exercises import _serialize_kp_rows


def test_path_node_stats_handles_valid_nodes():
    nodes = [
        {"id": "n1", "status": "completed"},
        {"id": "n2", "status": "pending"},
        {"id": "n3"},
        "bad-node",
    ]
    assert _path_node_stats(nodes) == (1, 4)


def test_path_node_stats_handles_json_string_and_invalid():
    assert _path_node_stats('[{"status": "completed"}, {"status": "completed"}]') == (2, 2)
    assert _path_node_stats("not-json") == (0, 0)
    assert _path_node_stats(None) == (0, 0)
    assert _path_node_stats({"a": 1}) == (0, 0)


def test_summarize_paths_aggregates_multiple_paths():
    paths = [
        SimpleNamespace(nodes=[{"status": "completed"}, {"status": "pending"}]),
        SimpleNamespace(nodes=[{"status": "completed"}, {"status": "completed"}, {"status": "pending"}]),
        SimpleNamespace(nodes=None),
    ]
    assert _summarize_paths(paths) == (3, 5)
    assert _summarize_paths([]) == (0, 0)


def test_serialize_kp_rows_returns_name_and_count():
    rows = [("栈", 3), ("队列", 1), (None, 5), ("", 2)]
    assert _serialize_kp_rows(rows) == [{"name": "栈", "count": 3}, {"name": "队列", "count": 1}]


def test_page_activity_keys_excluded_from_knowledge_points():
    from app.api.dashboard import PAGE_ACTIVITY_KEYS

    for key in ("chat", "exercise", "plan", "evaluation", "study_focus", "feedback"):
        assert key in PAGE_ACTIVITY_KEYS
    # 真实知识点不应出现在排除列表里
    assert "栈" not in PAGE_ACTIVITY_KEYS
    assert "梯度下降" not in PAGE_ACTIVITY_KEYS
