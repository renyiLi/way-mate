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


def test_parse_seat_accepts_provider_model():
    seat, error = ws.parse_seat("ark/deepseek-v4-1-flash-261017", "reviewer")
    assert error == ""
    assert seat == ("ark", "deepseek-v4-1-flash-261017")


def test_parse_seat_rejects_bad_formats():
    for value in ("", "no-slash", "openai/gpt", "/model", "ark/"):
        seat, error = ws.parse_seat(value, "reviewer")
        assert seat is None, value
        assert error, value


def test_validate_protocol_requires_reviewer():
    _, error = ws.validate_request(
        {"task_id": "a-1", "backend": "protocol", "model": "deepseek-chat"}, {"a-1"}
    )
    assert "reviewer" in error


def test_validate_protocol_dual_defaults_proposer_b_to_proposer():
    params, error = ws.validate_request(
        {
            "task_id": "a-1",
            "backend": "protocol",
            "protocol": "3p.dual",
            "provider": "deepseek",
            "model": "deepseek-chat",
            "reviewer": "ark/flash",
        },
        {"a-1"},
    )
    assert error == ""
    assert params["proposer_b"] == ("deepseek", "deepseek-chat")
    assert params["arbiter"] == ("ark", "flash")  # 缺省沿用 reviewer


def test_validate_protocol_rejects_bad_rounds():
    for rounds in (0, 5, "x"):
        _, error = ws.validate_request(
            {
                "task_id": "a-1",
                "backend": "protocol",
                "model": "deepseek-chat",
                "reviewer": "ark/flash",
                "rounds": rounds,
            },
            {"a-1"},
        )
        assert "rounds" in error


def test_validate_runtime_carries_budget():
    params, error = ws.validate_request(
        {"task_id": "a-1", "backend": "runtime", "model": "deepseek-chat"}, {"a-1"}
    )
    assert error == ""
    assert params["budget"] == 20


def test_build_command_direct_has_no_prepare():
    command = ws.build_command(
        {"task_id": "a-1", "backend": "direct", "provider": "deepseek", "model": "deepseek-chat"}
    )
    assert command[1].endswith("run_once.py")
    assert "--no-prepare" in command
    assert "--provider" in command and "deepseek-chat" in command


def test_build_command_runtime_has_budget_and_no_no_prepare():
    """run_runtime 不接受 --no-prepare；给错会直接 argparse 报错。"""
    command = ws.build_command(
        {
            "task_id": "a-1",
            "backend": "runtime",
            "provider": "deepseek",
            "model": "deepseek-chat",
            "budget": 25,
        }
    )
    assert command[1].endswith("run_runtime.py")
    assert "--no-prepare" not in command
    assert command[command.index("--budget") + 1] == "25"


def test_build_command_protocol_uses_seat_flags():
    command = ws.build_command(
        {
            "task_id": "a-1",
            "backend": "protocol",
            "provider": "deepseek",
            "model": "deepseek-chat",
            "reviewer": ("ark", "flash"),
            "arbiter": ("ark", "flash"),
            "proposer_b": ("deepseek", "deepseek-chat"),
            "rounds": 2,
            "protocol": "3p.dual",
        }
    )
    assert command[1].endswith("run_protocol.py")
    assert "--provider" not in command and "--model" not in command
    assert command[command.index("--proposer") + 1] == "deepseek/deepseek-chat"
    assert command[command.index("--reviewer") + 1] == "ark/flash"
    assert "--proposer-b" in command
    assert command[command.index("--rounds") + 1] == "2"


def test_latest_run_id_compares_utc_not_local(tmp_path: Path):
    """审计 ts 是 UTC、页面 started_at 是本地时间，混着比会全错。"""
    audit = tmp_path / "audit.jsonl"
    audit.write_text(
        json.dumps(
            {"event": "run_start", "run_id": "r-early", "ts": "2026-11-29T07:49:00.000+00:00"},
            ensure_ascii=False,
        )
        + "\n"
        + json.dumps(
            {"event": "run_start", "run_id": "r-late", "ts": "2026-11-29T07:52:00.000+00:00"},
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    bench = ws.Workbench(root=tmp_path, audit=audit)
    assert bench._latest_run_id("2026-11-29T07:48:00Z") == "r-late"
    assert bench._latest_run_id("2026-11-29T07:50:00Z") == "r-late"
    assert bench._latest_run_id("2026-11-29T08:00:00Z") is None


def test_job_exposes_outcome_field():
    """rejected 不是作业崩溃，job 要能区分交付结论与进程退出码。"""
    job = ws.Job(job_id="job-1", task_id="a-1", backend="direct", provider="deepseek", model="m")
    assert job.to_dict()["outcome"] is None
    job.returncode = 1
    job.status = "failed"
    job.outcome = "rejected"
    payload = job.to_dict()
    assert payload["outcome"] == "rejected"
    assert payload["returncode"] == 1


def test_summarize_run_falls_back_to_runtime_run_cost():
    """旧的多步运行只有 runtime_run，没有 run_end，成本要能兜底取到。"""
    events = [
        {"event": "run_start", "run_id": "r9", "task_id": "a-1"},
        {"event": "runtime_run", "tokens": 2722, "calls": 3, "stop_reason": "budget"},
    ]
    summary = ws.summarize_run(events)
    assert summary["tokens"] == 2722
    assert summary["calls"] == 3
    assert summary["outcome"] == ""  # 没有 run_end 就不编结论


def _write_audit(path: Path, rows: list[dict]) -> Path:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    return path


def test_load_index_groups_by_run(tmp_path: Path):
    audit = _write_audit(
        tmp_path / "audit.jsonl",
        [
            {"event": "run_start", "run_id": "r1", "task_id": "a-1"},
            {"event": "run_end", "run_id": "r1", "outcome": "accepted"},
            {"event": "run_start", "run_id": "r2", "task_id": "b-2"},
        ],
    )
    index = ws.load_index(audit)
    assert set(index) == {"r1", "r2"}
    assert len(index["r1"]) == 2


def test_list_runs_sorted_filtered_and_limited(tmp_path: Path):
    audit = _write_audit(
        tmp_path / "audit.jsonl",
        [
            {"event": "run_start", "run_id": "20261201T090000-aaaaaa", "task_id": "a-1", "model": "deepseek-chat"},
            {"event": "run_end", "run_id": "20261201T090000-aaaaaa", "outcome": "accepted"},
            {"event": "run_start", "run_id": "20261201T100000-bbbbbb", "task_id": "b-2", "model": "kimi"},
            {"event": "run_end", "run_id": "20261201T100000-bbbbbb", "outcome": "rejected"},
            {"event": "run_start", "run_id": "20261201T110000-cccccc", "task_id": "a-1", "model": "kimi"},
        ],
    )
    all_runs = ws.list_runs(audit=audit)
    assert all_runs["total"] == 3
    assert [r["run_id"] for r in all_runs["runs"]][0] == "20261201T110000-cccccc"

    rejected = ws.list_runs(outcome="rejected", audit=audit)
    assert [r["run_id"] for r in rejected["runs"]] == ["20261201T100000-bbbbbb"]

    # 没有 run_end 的运行归入「未记录」，不伪装成通过
    missing = ws.list_runs(outcome="未记录", audit=audit)
    assert [r["run_id"] for r in missing["runs"]] == ["20261201T110000-cccccc"]

    by_text = ws.list_runs(text="kimi", audit=audit)
    assert by_text["total"] == 2

    limited = ws.list_runs(limit=1, audit=audit)
    assert len(limited["runs"]) == 1 and limited["total"] == 3


def test_load_task_returns_recipe_and_contract(tmp_path: Path):
    folder = tmp_path / "a-1"
    folder.mkdir()
    (folder / "task.json").write_text(json.dumps({"id": "a-1", "title": "t"}), encoding="utf-8")
    (folder / "contract.yaml").write_text("task_id: a-1\n", encoding="utf-8")
    detail = ws.load_task("a-1", tmp_path)
    assert detail["task"]["id"] == "a-1"
    assert "task_id: a-1" in detail["contract_yaml"]
    assert ws.load_task("nope", tmp_path) is None


def test_list_runs_sorts_by_time_not_id(tmp_path: Path):
    """早期 fixture 的 run_id 形如 run-xxxx，字典序会排到 2026… 前面。"""
    audit = _write_audit(
        tmp_path / "audit.jsonl",
        [
            {"event": "run_start", "run_id": "run-abcdef1234", "ts": "2026-11-22T17:02:03+00:00"},
            {"event": "run_start", "run_id": "20261201T110000-cccccc", "ts": "2026-12-01T11:00:00+00:00"},
        ],
    )
    runs = ws.list_runs(audit=audit)
    assert [r["run_id"] for r in runs["runs"]] == [
        "20261201T110000-cccccc",
        "run-abcdef1234",
    ]
