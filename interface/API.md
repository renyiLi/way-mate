# 后端接口面

> 状态图例：**已实现** = 代码里存在且能跑；**计划中** = 只有设计，别当它已存在。

## 0. 先说清楚现状

**判定内核没有 HTTP 服务**，它是一个 CLI + Python 库；另有一个**本地演示服务**（§6），
只做转发与轮询，不属于论文范围：

| 入口 | 作用 | 状态 |
|---|---|---|
| `scripts/prepare_task.py` | 按配方准备一个真实任务工作区 | 已实现 |
| `scripts/run_once.py` | 单轮交付（后端 A） | 已实现 |
| `scripts/run_runtime.py` | 多步执行（后端 B） | 已实现 |
| `scripts/run_protocol.py` | 2 人 / 3 人协议 | 已实现 |
| `scripts/experiment_exact.py` | 对照实验 | 已实现 |
| `runs/audit.jsonl` | 全部运行的结构化日志 | 已实现 |

前端可以**完全不依赖构建期快照**：

1. 读 `runs/audit.jsonl`（JSONL，一行一个事件）——快照模式；
2. 或调 §6 的本地服务：`GET /api/runs`、`GET /api/runs/{id}`、`GET /api/tasks/{id}`——
   在线模式。两种模式看到的是同一份真实数据，只是刷新时机不同。

`web/` 采用双模：启动时探 `/api/health`，探到就用在线模式（可点按钮发起运行），
探不到（含 `file://` 打开）就退回构建期快照。

## 1. 闸门结果（渲染判定的核心）

**已实现** · 来源：`src/dbw/gates.py`

```json
{
  "task_id": "tabulate-366",
  "all_green": false,
  "results": [
    { "name": "tests", "ok": false,
      "detail": "`pytest ...` 退出码 1；失败 1，通过 4",
      "metrics": { "exit_code": 1, "counts": {"failed": 1, "passed": 4}, "tail": "…" } },
    { "name": "lint", "ok": true,
      "detail": "问题总数 4（基线 4，新增 0，上限 0）",
      "metrics": { "count": 4, "baseline": 4, "new": 0, "max_new": 0 } },
    { "name": "api",  "ok": true, "detail": "契约未冻结接口", "metrics": {} },
    { "name": "diff", "ok": false,
      "detail": "改动 1 个文件 / 5 行（上限 3 / 40）",
      "metrics": { "files": 1, "lines": 5, "touched": ["tabulate/__init__.py"], "forbidden": [] } }
  ]
}
```

渲染要点：

- `results` 固定四项、顺序固定：`tests / lint / api / diff`；
- `all_green` 是**唯一**的"可交付"判定，前端不要自己算；
- `metrics` 是给详情面板用的，字段随闸门类型不同，不要写死类型。

## 2. 一次交付的结果

**已实现** · 来源：`src/dbw/delivery.py`

```json
{
  "provider": "deepseek",
  "model": "deepseek-chat",
  "outcome": "accepted",
  "reason": "闸门全绿",
  "files": ["tabulate/__init__.py"],
  "rationale": "github 格式未列入 multiline_formats…",
  "tokens": 33529,
  "latency_ms": 2051,
  "degraded": false,
  "run_id": "20261125T115421-f0efdd",
  "contract_hash": "…",
  "error": "",
  "gate": { "…见上…" }
}
```

`outcome` 取值：`accepted` / `rejected` / `escalated` / `budget_exhausted` / `error`。
**注意**：`rejected` 里包含了"提案不合法"和"闸门没过"两种情况，用 `reason` 区分。

## 3. 协议运行（2 人 / 3 人）

**已实现** · 来源：`src/dbw/protocol/machine.py`

```json
{
  "run_id": "…",
  "interface": "authoring",
  "protocol": "2p.single",
  "seats": {
    "proposer": "deepseek/deepseek-chat",
    "reviewer": "ark/kimi-k3-1-pro-261024",
    "arbiter": null,
    "proposer_b": null,
    "protocol": "2p.single",
    "participants": ["deepseek/deepseek-chat", "ark/kimi-k3-1-pro-261024"]
  },
  "self_played": false,
  "outcome": "accepted",
  "reason": "第 2 轮闸门全绿",
  "budget": { "calls": 4, "max_calls": 40, "tokens": 10286, "max_tokens": 200000, "wall_s": 61.2, "max_wall_s": 1800.0 },
  "rounds": [
    { "index": 1, "proposal_count": 1, "findings": [], "dropped": ["F2 没有证据"],
      "blockers_after_arbitration": 0, "gate": { "…" }, "gate_signature": "tests:0|lint:1|api:1|diff:1", "note": "" }
  ]
}
```

`protocol` 取值：`2p.single` / `3p.single` / `3p.dual`。
`self_played: true` 表示同一个模型坐了多个座位——**前端要标出来**，否则实验数据会被误读。

## 4. 审计事件

**已实现** · 文件：`runs/audit.jsonl`（每行一个 JSON，append-only，**不入库**）

| event | 关键字段 |
|---|---|
| `run_start` | `run_id, task_id, git_sha, provider, model, contract_hash, capabilities` |
| `model_request` | `seat, provider, phase, prompt_chars` |
| `model_response` | `seat, model, usage{...}, latency_ms, degraded, request_digest, raw_digest, raw_text` |
| `gate_report` | `attempt, report{…§1…}, signature` |
| `runtime_run` | `backend, stop_reason, claim_done, calls, tokens, files, transcript[]` |
| `run_end` | `outcome, reason, budget, rounds` |

前端渲染"一次运行的完整时间线"，就是按 `run_id` 把这几类事件按 `ts` 排序。

## 5. 任务与契约（静态文件，可直接读）

**已实现** · `tasks/<id>/task.json`

```json
{
  "id": "tabulate-366",
  "repo": "https://github.com/astanin/python-tabulate",
  "base_sha": "537d7b03…",
  "title": "github 格式的多行单元格渲染错乱",
  "statement": "…给模型看的任务描述…",
  "target_test": "test/test_output.py::test_github_multiline",
  "target_files": ["tabulate/__init__.py"],
  "tier": "easy",
  "verified": { "red_without_fix": "1 failed, 175 passed", "green_with_fix": "176 passed" }
}
```

**已实现** · `tasks/<id>/contract.yaml`

```yaml
task_id: tabulate-366
repo: .
doD:
  tests: [{cmd: "python -m pytest test/test_output.py::test_github_multiline -q", timeout_s: 120}]
  lint: {tool: ruff, max_new: 0}
  api: {frozen: []}
  exact: [{exception: ValueError, contains: "missing '='", source: "tests/test_parser.py:25", origin: auto}]
  diff: {max_files: 3, max_lines: 40, forbid: [test/]}
loop: {repair_rounds: 3, stop_on: all_green, on_exhausted: escalate_to_human}
```

## 6. 本地接口服务（**演示实现，不在论文范围**）

`python scripts/workbench_server.py --port 8100` 起一个本机服务，同时提供页面与接口：

- 页面：`http://127.0.0.1:8100/web/`（与静态版相同，无跨域问题）
- 只绑 `127.0.0.1`；只调用白名单入口脚本；**同一时刻只允许一个运行**

| 方法 | 路径 | 返回 | 状态 |
|---|---|---|---|
| GET | `/api/health` | `{"ok": true, "time": "..."}` | 已实现 |
| GET | `/api/tasks` | `{"tasks": [{id, title, tier, measured, target_test, repo}]}` | 已实现 |
| GET | `/api/tasks/{id}` | `{"task": {...}, "contract_yaml": "..."}` | 已实现 |
| GET | `/api/runs?limit=&outcome=&q=` | `{"total", "runs": [摘要]}`，按开始时间倒序 | 已实现 |
| POST | `/api/runs` | `202 {"job_id", "status"}` | 已实现 |
| GET | `/api/jobs/{job_id}` | 作业状态 + `output_tail`（末 30 行）+ `run_id` | 已实现 |
| GET | `/api/runs/{run_id}` | §2 的交付结果 + §1 的闸门（从审计聚合） | 已实现 |

`POST /api/runs` 请求体：

```json
{ "task_id": "tabulate-366", "backend": "direct", "provider": "deepseek", "model": "deepseek-chat" }
```

`backend` 取 `direct` / `runtime`（默认 `direct`）；`provider` 取 `deepseek` / `ark`（默认 `deepseek`）。
`task_id` 必须在 `tasks/` 下存在，`model` 必须有能力表，否则返回 400 并说明要先跑哪条命令。

**协议模式**：`backend` 取 `"protocol"` 时，改传座位参数（`--provider/--model` 不适用）：

```json
{
  "task_id": "tabulate-366",
  "backend": "protocol",
  "protocol": "2p.single",
  "provider": "deepseek",
  "model": "deepseek-chat",
  "reviewer": "ark/deepseek-v4-1-flash-261017",
  "arbiter": "ark/deepseek-v4-1-flash-261017",
  "proposer_b": "deepseek/deepseek-chat",
  "rounds": 1
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `protocol` | 否 | `2p.single` / `3p.single` / `3p.dual`，默认 `2p.single` |
| `provider` + `model` | 是 | **提案座位** |
| `reviewer` | **是** | 复核座位，格式 `provider/model`；不替用户猜默认值 |
| `arbiter` | 3p 时 | 缺省沿用 `reviewer` |
| `proposer_b` | `3p.dual` 时 | 缺省沿用提案座位（即同模型双提案） |
| `rounds` | 否 | 1–4，默认 2 |

所有座位的模型都必须有对应能力表，否则返回 409 并指出缺哪一张。
`runtime` 模式可传 `budget`（步数，3–40，默认 20）。

`GET /api/jobs/{job_id}` 关键字段：

```json
{
  "job_id": "job-1795931958246",
  "status": "running|done|failed",
  "run_id": "20261129T135918-423ce4",
  "outcome": "accepted|rejected|escalated|budget_exhausted|null",
  "returncode": 0,
  "started_at": "2026-11-29T13:59:18",
  "finished_at": "2026-11-29T13:59:21",
  "output_tail": ["  [PASS] tests  全部通过；通过 1", "  => 全绿（可交付）"]
}
```

`status` 与 `outcome` 不是一回事：

- `status` 说明**作业本身**跑没跑完（`running / done / failed`）；
- `outcome` 说明**交付成立不成立**（`accepted / rejected / …`）。

交付被驳回时 `returncode` 会是 1、`status` 为 `failed`，但 `outcome` 是 `rejected`——
这是判定结果，不是作业崩溃。页面应显示"结束：驳回"，而不是"失败"。

错误口径：

| 情况 | 状态码 | 响应 |
|---|---|---|
| 任务不存在 / backend 或 provider 非法 / 缺 model | 400 | `{"error": "..."}` |
| 工作区未准备 / 缺能力表 / 已有运行在进行 | 409 | `{"error": "..."}` |
| 未知接口 | 404 | `{"error": "未知接口"}` |

**边界**：这个服务是演示层，不属于论文的实验范围；论文里的“不提供 HTTP 服务”指的是
`src/dbw` 判定内核。前端接入它不改变论文任何结论。

## 7. 前端可以依赖的稳定性承诺

| 承诺 | 说明 |
|---|---|
| 闸门名称固定 | `tests / lint / api / diff`，顺序不变 |
| `all_green` 是唯一判定 | 前端不得自行推断"是否可交付" |
| `outcome` 枚举稳定 | 新增值会在 `CHANGELOG.md` 提前公告 |
| 审计事件名稳定 | 同上 |
| `run_id` 全局唯一 | 可作前端的主键 |

不承诺的：`metrics` 内部字段、`reason` 的文案、`rationale` 的长度——这些是给人看的，会变。
