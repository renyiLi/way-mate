"""工作台服务的纯函数测试：任务列表、请求校验、运行聚合。

不起 HTTP 服务，也不真正跑模型。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import workbench_server as ws  # noqa: E402


def make_tasks(tmp_path: Path, ids: list[str]) -> Path:
    for task_id in ids:
        folder = tmp_path / task_id
        folder.mkdir(parents=True)
        (folder / "task.json").write_text(
            json.dumps(
                {
                    "id": task_id,
                    "title": f"{task_id} 标题",
                    "tier": "easy",
                    "measured": {"passed": 5, "reps": 5},
                    "target_test": ["tests/test_x.py::test_a"],
                    "repo": "https://example.com/r",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return tmp_path


def test_list_tasks_reads_recipes(tmp_path: Path):
    tasks_dir = make_tasks(tmp_path, ["a-1", "b-2"])
    items = ws.list_tasks(tasks_dir)
    assert [item["id"] for item in items] == ["a-1", "b-2"]
    assert items[0]["title"] == "a-1 标题"
    assert items[0]["measured"] == {"passed": 5, "reps": 5}


def test_list_tasks_skips_broken_json(tmp_path: Path):
    tasks_dir = make_tasks(tmp_path, ["good"])
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "task.json").write_text("{ not json", encoding="utf-8")
    items = ws.list_tasks(tasks_dir)
    assert [item["id"] for item in items] == ["good"]


def test_validate_request_accepts_good_payload():
    params, error = ws.validate_request(
        {"task_id": "a-1", "backend": "direct", "provider": "deepseek", "model": "deepseek-chat"},
        {"a-1"},
    )
    assert error == ""
    assert params == {"task_id": "a-1", "backend": "direct", "provider": "deepseek", "model": "deepseek-chat"}


def test_validate_request_defaults_backend_and_provider():
    params, error = ws.validate_request({"task_id": "a-1", "model": "deepseek-chat"}, {"a-1"})
    assert error == ""
    assert params["backend"] == "direct"
    assert params["provider"] == "deepseek"


def test_validate_request_rejects_unknown_task():
    _, error = ws.validate_request({"task_id": "nope", "model": "m"}, {"a-1"})
    assert "任务不存在" in error


def test_validate_request_rejects_unknown_backend_and_provider():
    _, error = ws.validate_request({"task_id": "a-1", "backend": "shell", "model": "m"}, {"a-1"})
    assert "backend" in error
    _, error = ws.validate_request(
        {"task_id": "a-1", "provider": "openai", "model": "m"}, {"a-1"}
    )
    assert "provider" in error


def test_validate_request_requires_model():
    _, error = ws.validate_request({"task_id": "a-1"}, {"a-1"})
    assert "model" in error


def test_summarize_run_collects_gate_and_cost():
    events = [
        {"event": "run_start", "run_id": "r1", "task_id": "a-1", "model": "deepseek-chat"},
        {
            "event": "gate_report",
            "report": {
                "all_green": False,
                "results": [
                    {"name": "tests", "ok": False, "detail": "失败 1"},
                    {"name": "lint", "ok": True, "detail": "新增 0"},
                ],
            },
        },
        {
            "event": "run_end",
            "outcome": "rejected",
            "reason": "测试未通过",
            "tokens": 12345,
            "calls": 1,
            "duration_ms": 900,
        },
    ]
    summary = ws.summarize_run(events)
    assert summary["run_id"] == "r1"
    assert summary["task_id"] == "a-1"
    assert summary["outcome"] == "rejected"
    assert summary["tokens"] == 12345
    assert [g["name"] for g in summary["gates"]] == ["tests", "lint"]
    assert summary["gates"][0]["ok"] is False


def test_load_run_returns_none_for_unknown(tmp_path: Path):
    audit = tmp_path / "audit.jsonl"
    audit.write_text('{"event":"run_start","run_id":"r1"}\n', encoding="utf-8")
    assert ws.load_run("r2", audit) is None
    assert ws.load_run("r1", audit)["run_id"] == "r1"
