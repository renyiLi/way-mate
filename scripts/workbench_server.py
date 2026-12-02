"""本地工作台服务：把"看一眼"变成"点一下跑一次"。

    python scripts/workbench_server.py --port 8100
    浏览器打开 http://127.0.0.1:8100/web/

设计约束（都是为安全与可预测）：

- **只绑 127.0.0.1**，不对外网开放；
- 只调用白名单里的入口脚本，不接受任意命令；
- `task_id` 必须在 `tasks/` 下真实存在，`model` 必须有能力表；
- **同一时刻只允许一个运行**，并发请求返回 409；
- 静态页面也由本服务提供，因此没有跨域问题。

它是演示层，不属于论文的实验范围；论文里的"不实现 HTTP 服务"指的是 `src/dbw` 判定内核。
"""

from __future__ import annotations

import argparse
import functools
import json
import re
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from dataclasses import dataclass, field
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "tasks"
RUNS = ROOT / "runs"
AUDIT = RUNS / "audit.jsonl"

BACKENDS = {
    "direct": "scripts/run_once.py",
    "runtime": "scripts/run_runtime.py",
    "protocol": "scripts/run_protocol.py",
}
PROTOCOLS = ("2p.single", "3p.single", "3p.dual")
PROVIDERS = {"deepseek", "ark"}
DEFAULT_PROTOCOL_LIMITS = {"timeout": 300.0, "max_tokens": 16384, "budget_tokens": 500000}
RUN_ID_RE = re.compile(r"run ([0-9]{8}T[0-9]{6}-[0-9a-f]{6})")


# ------------------------------------------------------------------ 纯函数


def list_tasks(tasks_dir: Path = TASKS) -> list[dict[str, Any]]:
    """列出任务配方里页面需要的字段；坏 JSON 跳过而不炸整个列表。"""
    items: list[dict[str, Any]] = []
    for path in sorted(tasks_dir.glob("*/task.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        items.append(
            {
                "id": data.get("id", path.parent.name),
                "title": data.get("title", ""),
                "tier": data.get("tier", ""),
                "measured": data.get("measured"),
                "target_test": data.get("target_test"),
                "repo": data.get("repo", ""),
            }
        )
    return items


def parse_seat(value: Any, field: str) -> tuple[tuple[str, str] | None, str]:
    """把 "provider/model" 解析成二元组；格式不对给一句人话。"""
    text = str(value or "").strip()
    if not text:
        return None, f"{field} 不能为空（格式 provider/model，如 ark/deepseek-v4-1-flash-261017）"
    provider, _, model = text.partition("/")
    provider, model = provider.strip(), model.strip()
    if not provider or not model:
        return None, f"{field} 格式应为 provider/model，实际收到 {text!r}"
    if provider not in PROVIDERS:
        return None, f"{field} 的 provider 只能是 {' / '.join(sorted(PROVIDERS))}"
    return (provider, model), ""


def validate_request(payload: Any, available: set[str]) -> tuple[dict[str, Any] | None, str]:
    """校验起运行请求。返回 (规范化参数, 错误信息)，二者必有其一为空。

    单轮/多步用 provider + model；协议用 proposer/reviewer（+ arbiter / proposer_b）。
    协议模式下 `reviewer` 必填——不替用户猜一个默认座位。
    """
    if not isinstance(payload, dict):
        return None, "请求体必须是 JSON 对象"

    task_id = str(payload.get("task_id", "")).strip()
    if task_id not in available:
        return None, f"任务不存在：{task_id or '（空）'}"

    backend = str(payload.get("backend", "direct")).strip() or "direct"
    if backend not in BACKENDS:
        return None, f"backend 只能是 {' / '.join(sorted(BACKENDS))}"

    provider = str(payload.get("provider", "deepseek")).strip() or "deepseek"
    if provider not in PROVIDERS:
        return None, f"provider 只能是 {' / '.join(sorted(PROVIDERS))}"

    model = str(payload.get("model", "")).strip()
    if not model:
        return None, "缺少 model"

    params: dict[str, Any] = {
        "task_id": task_id,
        "backend": backend,
        "provider": provider,
        "model": model,
    }
    if backend == "runtime":
        try:
            budget = int(payload.get("budget", 20))
        except (TypeError, ValueError):
            return None, "budget 必须是整数"
        if not 3 <= budget <= 40:
            return None, "budget 只能在 3–40 之间"
        params["budget"] = budget
        return params, ""
    if backend != "protocol":
        return params, ""

    protocol = str(payload.get("protocol", "2p.single")).strip() or "2p.single"
    if protocol not in PROTOCOLS:
        return None, f"protocol 只能是 {' / '.join(PROTOCOLS)}"
    params["protocol"] = protocol

    reviewer, error = parse_seat(payload.get("reviewer"), "reviewer")
    if reviewer is None:
        return None, error
    params["reviewer"] = reviewer

    if protocol.startswith("3p"):
        arbiter_raw = payload.get("arbiter") or payload.get("reviewer")
        arbiter, error = parse_seat(arbiter_raw, "arbiter")
        if arbiter is None:
            return None, error
        params["arbiter"] = arbiter

    if protocol == "3p.dual":
        proposer_b_raw = payload.get("proposer_b") or f"{provider}/{model}"
        proposer_b, error = parse_seat(proposer_b_raw, "proposer_b")
        if proposer_b is None:
            return None, error
        params["proposer_b"] = proposer_b

    try:
        rounds = int(payload.get("rounds", 2))
    except (TypeError, ValueError):
        return None, "rounds 必须是整数"
    if not 1 <= rounds <= 4:
        return None, "rounds 只能在 1–4 之间"
    params["rounds"] = rounds
    return params, ""


def build_command(params: dict[str, Any]) -> list[str]:
    """把规范化参数拼成命令行。纯函数，便于单测。

    三个入口的开关并不一致，必须分别拼：
    - run_once 有 --no-prepare；
    - run_runtime 没有 --no-prepare，用 --budget 限步数；
    - run_protocol 用 --proposer/--reviewer 等座位参数，没有 --provider/--model。
    """
    backend = str(params["backend"])
    command = [sys.executable, BACKENDS[backend], "--task", f"tasks/{params['task_id']}"]

    if backend == "protocol":
        command += [
            "--proposer",
            f"{params['provider']}/{params['model']}",
            "--reviewer",
            f"{params['reviewer'][0]}/{params['reviewer'][1]}",
        ]
        if "arbiter" in params:
            command += ["--arbiter", f"{params['arbiter'][0]}/{params['arbiter'][1]}"]
        if "proposer_b" in params:
            command += ["--proposer-b", f"{params['proposer_b'][0]}/{params['proposer_b'][1]}"]
        limits = DEFAULT_PROTOCOL_LIMITS
        command += [
            "--rounds",
            str(params.get("rounds", 2)),
            "--timeout",
            str(limits["timeout"]),
            "--max-tokens",
            str(limits["max_tokens"]),
            "--budget-tokens",
            str(limits["budget_tokens"]),
        ]
        return command

    command += ["--provider", str(params["provider"]), "--model", str(params["model"])]
    if backend == "direct":
        command.append("--no-prepare")
    else:  # runtime
        command += ["--budget", str(params.get("budget", 20))]
    return command


def summarize_run(events: list[dict[str, Any]]) -> dict[str, Any]:
    """把一次运行的审计事件聚合成页面要的形状。缺什么就留空，不猜。"""
    summary: dict[str, Any] = {
        "run_id": "",
        "started_at": "",
        "task_id": "",
        "model": "",
        "outcome": "",
        "reason": "",
        "tokens": None,
        "calls": None,
        "duration_ms": None,
        "gates": [],
        "events": len(events),
    }
    for event in events:
        kind = event.get("event")
        summary["run_id"] = summary["run_id"] or str(event.get("run_id", ""))
        if kind == "run_start":
            summary["started_at"] = event.get("ts") or summary["started_at"]
            summary["task_id"] = event.get("task_id") or summary["task_id"]
            summary["model"] = event.get("model") or summary["model"]
        elif kind == "runtime_run":
            # 旧的多步运行没有 run_end：成本从 runtime_run 兜底取，别显示成缺失。
            if summary["tokens"] is None:
                summary["tokens"] = event.get("tokens")
            if summary["calls"] is None:
                summary["calls"] = event.get("calls")
        elif kind == "gate_report":
            report = event.get("report") or {}
            summary["gates"] = [
                {"name": item.get("name"), "ok": item.get("ok"), "detail": item.get("detail")}
                for item in report.get("results", [])
            ]
        elif kind == "run_end":
            summary["outcome"] = event.get("outcome") or summary["outcome"]
            summary["reason"] = event.get("reason") or summary["reason"]
            summary["tokens"] = event.get("tokens", summary["tokens"])
            summary["calls"] = event.get("calls", summary["calls"])
            summary["duration_ms"] = event.get("duration_ms", summary["duration_ms"])
    return summary


def load_index(audit: Path = AUDIT) -> dict[str, list[dict[str, Any]]]:
    """把审计按 run_id 分组。文件不大（2000 余行，约 50 ms），直接读，不做缓存。"""
    index: dict[str, list[dict[str, Any]]] = {}
    if not audit.is_file():
        return index
    for line in audit.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        run_id = event.get("run_id")
        if run_id:
            index.setdefault(str(run_id), []).append(event)
    return index


def list_runs(
    limit: int = 50,
    outcome: str = "",
    text: str = "",
    audit: Path = AUDIT,
) -> dict[str, Any]:
    """运行列表：按 run_id 倒序（自带时间戳），支持结果筛选与关键字。"""
    summaries = [summarize_run(events) for events in load_index(audit).values()]
    if outcome and outcome != "all":
        summaries = [s for s in summaries if (s["outcome"] or "未记录") == outcome]
    if text:
        needle = text.lower()
        summaries = [
            s
            for s in summaries
            if needle in s["run_id"].lower()
            or needle in s["task_id"].lower()
            or needle in s["model"].lower()
        ]
    # 按开始时间倒序。早期 fixture 的 run_id 形如 run-xxxxxxxx，
    # 直接比 run_id 会把它排到 2026… 前面——那是错的。
    summaries.sort(key=lambda s: (s["started_at"] or "", s["run_id"]), reverse=True)
    return {"total": len(summaries), "runs": summaries[:limit]}


def load_task(task_id: str, tasks_dir: Path = TASKS) -> dict[str, Any] | None:
    """任务详情：配方 + 契约原文。任务不存在返回 None。"""
    folder = tasks_dir / task_id
    recipe_path = folder / "task.json"
    if not recipe_path.is_file():
        return None
    try:
        recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    contract_path = folder / "contract.yaml"
    return {
        "task": recipe,
        "contract_yaml": contract_path.read_text(encoding="utf-8")
        if contract_path.is_file()
        else "",
    }


def load_run(run_id: str, audit: Path = AUDIT) -> dict[str, Any] | None:
    """按 run_id 取出一次运行的摘要；找不到返回 None。"""
    if not audit.is_file() or not run_id:
        return None
    events = []
    for line in audit.read_text(encoding="utf-8").splitlines():
        if not line.strip() or run_id not in line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("run_id") == run_id:
            events.append(event)
    return summarize_run(events) if events else None


def capabilities_present(provider: str, model: str, runs_dir: Path = RUNS) -> bool:
    return (runs_dir / f"capabilities.{provider}.{model}.json").is_file()


# ------------------------------------------------------------------ 作业


@dataclass
class Job:
    job_id: str
    task_id: str
    backend: str
    provider: str
    model: str
    status: str = "running"
    returncode: int | None = None
    run_id: str | None = None
    started_at: str = ""
    finished_at: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    started_utc: str = ""
    outcome: str | None = None
    output: deque[str] = field(default_factory=lambda: deque(maxlen=80))

    def seats(self) -> dict[str, str]:
        """协议模式下把座位摊平成 "provider/model"，方便页面直接显示。"""
        text = {"proposer": f"{self.provider}/{self.model}"}
        for key in ("reviewer", "arbiter", "proposer_b"):
            seat = self.params.get(key)
            if seat:
                text[key] = f"{seat[0]}/{seat[1]}"
        return text

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "task_id": self.task_id,
            "backend": self.backend,
            "protocol": self.params.get("protocol"),
            "seats": self.seats(),
            "provider": self.provider,
            "model": self.model,
            "status": self.status,
            "returncode": self.returncode,
            "run_id": self.run_id,
            "outcome": self.outcome,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "output_tail": list(self.output)[-30:],
        }


class Workbench:
    """一次只跑一个作业；状态在进程内存里，重启即清空。"""

    def __init__(self, root: Path = ROOT, audit: Path = AUDIT) -> None:
        self.root = root
        self.audit = audit
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._active: str | None = None

    # -- 对外 ------------------------------------------------------
    def start(self, params: dict[str, str]) -> tuple[Job | None, str]:
        work = self.root / ".work" / "tasks" / params["task_id"] / "contract.yaml"
        if not work.is_file():
            return None, (
                f"任务 {params['task_id']} 的工作区未准备：请先运行 "
                f"python scripts/prepare_task.py --task tasks/{params['task_id']}"
            )
        seats = {"proposer": (params["provider"], params["model"])}
        for key in ("reviewer", "arbiter", "proposer_b"):
            if params.get(key):
                seats[key] = params[key]
        for seat_name, (seat_provider, seat_model) in seats.items():
            if not capabilities_present(seat_provider, seat_model, self.root / "runs"):
                return None, (
                    f"缺少 {seat_name} 的能力表 capabilities.{seat_provider}.{seat_model}.json："
                    f"请先运行 python scripts/test_connection.py --provider {seat_provider} "
                    f"--models {seat_model}"
                )

        with self._lock:
            if self._active is not None:
                running = self.jobs[self._active]
                return None, f"已有运行在进行（{running.job_id} / {running.task_id}），请等它结束"

            job_id = f"job-{int(time.time() * 1000)}"
            job = Job(
                job_id=job_id,
                task_id=params["task_id"],
                params=dict(params),
                backend=params["backend"],
                provider=params["provider"],
                model=params["model"],
                started_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
                started_utc=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z",
            )
            self.jobs[job_id] = job
            self._active = job_id
            threading.Thread(target=self._run, args=(job,), daemon=True).start()
            return job, ""

    def job(self, job_id: str) -> dict[str, Any] | None:
        job = self.jobs.get(job_id)
        return job.to_dict() if job else None

    # -- 内部 ------------------------------------------------------
    def _run(self, job: Job) -> None:
        command = build_command(job.params)
        command[1] = str(self.root / command[1])
        try:
            proc = subprocess.Popen(
                command,
                cwd=str(self.root),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except OSError as exc:
            job.status = "failed"
            job.output.append(f"启动失败：{exc}")
            job.finished_at = time.strftime("%Y-%m-%dT%H:%M:%S")
            self._release(job)
            return

        assert proc.stdout is not None
        for line in proc.stdout:
            text = line.rstrip()
            job.output.append(text)
            match = RUN_ID_RE.search(text)
            if match and not job.run_id:
                job.run_id = match.group(1)
        proc.wait()
        job.returncode = proc.returncode
        job.status = "done" if proc.returncode == 0 else "failed"
        job.finished_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        # 先把 run_id 定下来（输出里没抓到就按时间兜底），再取交付结论——
        # 顺序反了的话，多步后端会永远拿不到 outcome。
        if not job.run_id:
            job.run_id = self._latest_run_id(job.started_utc)
        # 退出码只说明"交付没成立"，不说明"作业崩了"——把交付结论单独取出来，
        # 前端据此显示"驳回"，而不是把 rejected 误报成"失败"。
        if job.run_id:
            summary = load_run(job.run_id, self.audit)
            if summary:
                job.outcome = summary.get("outcome") or None
        self._release(job)

    def _latest_run_id(self, since_utc: str) -> str | None:
        """输出里没抓到 run_id 时，从审计里按时间兜底找一次。

        `since_utc` 必须是**带时区的 UTC 时间**：审计里的 `ts` 是 UTC，
        而页面显示的 `started_at` 是本地时间，两者直接比字符串会全错。
        """
        if not self.audit.is_file():
            return None
        newest = None
        newest_ts = ""
        for line in self.audit.read_text(encoding="utf-8").splitlines():
            if "run_start" not in line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = str(event.get("ts", ""))
            if ts >= since_utc and ts >= newest_ts:
                newest_ts = ts
                newest = event.get("run_id") or newest
        return newest

    def _release(self, job: Job) -> None:
        with self._lock:
            if self._active == job.job_id:
                self._active = None


# ------------------------------------------------------------------ HTTP


class Handler(SimpleHTTPRequestHandler):
    workbench: Workbench

    def end_headers(self) -> None:  # noqa: D102 - 开发期别让浏览器缓存骗人
        # 静态资源默认会被浏览器启发式缓存，改了 CSS 看不到效果。API 响应自带缓存头，
        # 这里只补静态文件；否则每次改样式都要用户手动强刷。
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store, max-age=0")
        super().end_headers()

    def log_message(self, fmt: str, *args: object) -> None:  # noqa: D102 - 安静
        if "/api/" in self.path:
            super().log_message(fmt, *args)

    # -- 工具 ------------------------------------------------------
    def send_json(self, payload: Any, code: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> Any:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None

    # -- 路由 ------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 - 标准库约定
        path = self.path.split("?")[0]
        if path == "/api/health":
            self.send_json({"ok": True, "time": time.strftime("%Y-%m-%dT%H:%M:%S")})
            return
        if path == "/api/tasks":
            self.send_json({"tasks": list_tasks(self.workbench.root / "tasks")})
            return
        if path.startswith("/api/tasks/"):
            detail = load_task(path.removeprefix("/api/tasks/"), self.workbench.root / "tasks")
            self.send_json(detail, 200) if detail else self.send_json(
                {"error": "任务不存在"}, 404
            )
            return
        if path == "/api/runs":
            self.send_json(self._runs_from_query())
            return
        if path.startswith("/api/jobs/"):
            job = self.workbench.job(path.removeprefix("/api/jobs/"))
            self.send_json(job, 200) if job else self.send_json({"error": "作业不存在"}, 404)
            return
        if path.startswith("/api/runs/"):
            run = load_run(path.removeprefix("/api/runs/"), self.workbench.audit)
            self.send_json(run, 200) if run else self.send_json({"error": "运行不存在"}, 404)
            return
        if path.startswith("/api/"):
            self.send_json({"error": "未知接口"}, 404)
            return
        super().do_GET()

    def _runs_from_query(self) -> dict[str, Any]:
        from urllib.parse import parse_qs

        query = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        try:
            limit = int((query.get("limit") or ["50"])[0])
        except ValueError:
            limit = 50
        return list_runs(
            limit=max(1, min(limit, 500)),
            outcome=(query.get("outcome") or [""])[0],
            text=(query.get("q") or [""])[0],
            audit=self.workbench.audit,
        )

    def do_POST(self) -> None:  # noqa: N802 - 标准库约定
        path = self.path.split("?")[0]
        if path != "/api/runs":
            self.send_json({"error": "未知接口"}, 404)
            return
        available = {item["id"] for item in list_tasks(self.workbench.root / "tasks")}
        params, error = validate_request(self.read_json(), available)
        if params is None:
            self.send_json({"error": error}, 400)
            return
        job, error = self.workbench.start(params)
        if job is None:
            self.send_json({"error": error}, 409)
            return
        self.send_json({"job_id": job.job_id, "status": job.status}, 202)


def main() -> int:
    parser = argparse.ArgumentParser(description="本地工作台服务（演示用）")
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args()

    Handler.workbench = Workbench()
    Handler.extensions_map[".js"] = "text/javascript"
    handler = functools.partial(Handler, directory=str(ROOT))
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler)

    url = f"http://127.0.0.1:{args.port}/web/"
    print(f"工作台跑在 {url}")
    print("接口：GET /api/health · GET /api/tasks · POST /api/runs · GET /api/jobs/<id> · GET /api/runs/<id>")
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
