# 变更公告

> 后端（码）改任何前端可见的东西，都在这里加一条。
> 格式固定：**日期 · 类型 · 影响面 · 变更 · 迁移提示**。
> 类型只有四种：`新增` / `修改` / `删除` / `语义变更`。

---

## 2026-11-25 · 新增 · 建立对接文档

- **影响面**：无（首次建立，前端还没开始对接）
- **变更**：新建 `interface/` 目录，含 `README.md`、`API.md`、`CHANGELOG.md`、`FRONTEND-BRIEF.md`
- **迁移**：无

同时公告两件已存在但此前没写下来的事：

1. **枚举 `outcome`** 的完整取值：`accepted` / `rejected` / `escalated` / `budget_exhausted` / `error`
2. **闸门固定四项、顺序不变**：`tests` / `lint` / `api` / `diff`；`all_green` 是唯一判定

---

## 2026-11-25 · 修改 · 响应前端首轮 8 条反馈

**影响面**：`runs/audit.jsonl` 的事件形状（向后兼容：只增字段、统一取值）。
**迁移**：前端可以删掉“多条取值路径”的兼容代码，只读 `run_end` 的固定字段。

| # | 反馈 | 结论 |
|---|---|---|
| 1 | 7 个 run 没有 `run_start` | **已修**：协议机与 runtime 的 `run_start` 都带 `task_id`；runtime 补上了原本缺的 `run_start` |
| 2 | `run_end` 六种形状 | **已修**：统一为 `{outcome, tokens, calls, duration_ms, rounds, reason}` |
| 3 | 没有时长字段 | **已修**：`run_end.duration_ms`（毫秒） |
| 4 | `signature` 39/51 | **已修**：`delivery` 之前发的是数组，改成与协议机一致的 `tests:1|lint:1|api:1|diff:0` 字符串 |
| 5 | `touched` 里出现 `"1640"` | **不是 bug**：模型在执行循环里误建了一个名为 `1640` 的空文件，diff 闸门如实记录。可以不展示 |
| 6 | `contract_hash` 是 JSON 片段 | **已修**：改为真 sha256 前 16 位（形如 `a3f9c2e1b7d40856`） |
| 7 | `run_id` 两种形态 | **已修**：统一为 `20261125T161230-a1b2c3`。⚠️ 时间戳部分是**本地时间**（Asia/Shanghai），事件里的 `ts` 仍是 UTC |
| 8 | `seats` 与 `model_response.model` 不一致 | **语义说明**（不改字段）：`seats.*` 是**座位标签**（配置里的 provider/model），`model_response.model` 是**服务端返回的模型名**，可能不同（如省略日期后缀）。建议前端分两列显示： 「席位」与「实际返回」|

### 新增：补丁内容可读

对应你第 7 节第 4 项（详情再深卡在字段）。现在每次运行会把补丁原文落盘：

```
runs/patches/<run_id>.json
{ "run_id": "...", "files": { "tabulate/__init__.py": "<完整文件内容>" }, "rationale": "..." }
```

`run_end` 里多了一个 `patch_path` 字段指向它。只读文件即可，不需要新接口。
注意 `runs/` 不入库，前端构建时要允许该文件缺失（旧 run 没有）。

## 2026-11-27 · 新增 · 实验数据快照（给前端做"实验结果"视图）

**影响面**：新增一个可读数据文件，不改动任何既有字段。
**状态**：已实现。

```
experiments/summary.json        ← 由 scripts/build_summary.py 生成（请勿手改）
```

结构：

```json
{
  "task_count": 20,
  "tier_counts": { "easy": 5, "medium": 9, "hard": 6 },
  "baseline": { "model": "deepseek-chat", "passed": 53, "reps": 100, "source": "11/28/1" },
  "protocol_ladder": {
    "tasks": ["moreitertools-1270", "..."],
    "rows": [ { "mode": "single-turn", "label": "...", "passed": 3, "total": 4, "source": "11/26/3" } ],
    "note": "四条任务各自只跑 1 次，差一条即 25%，不可当通过率引用"
  },
  "negative_results": ["..."],
  "tasks": [
    { "id": "tabulate-366", "title": "...", "tier": "easy", "repo": "python-tabulate",
      "measured": { "model": "deepseek-chat", "passed": 5, "reps": 5, "date": "2026-11-28" } }
  ]
}
```

**渲染注意**：

- `tier` 是 **`deepseek-chat` 的实测档位**，不是"任务的绝对难度"，页面上要标出模型；
- `protocol_ladder.rows` 的 `total` 只有 4，**不要画成百分比进度条**，直接写 "3/4"；
- `negative_results` 是给论文用的结论，前端若要展示，请原样引用，不要改写。

## 2026-11-29 · 补充 · 两处已就绪、前端尚未消费的数据

**影响面**：不改变既有字段，只是提示两组可直接用的数据。

1. **`task.json` 现已带 `measured`**（每任务 5 次实测）：
   ```json
   "measured": { "model": "deepseek-chat", "passed": 5, "reps": 5, "date": "2026-11-28" }
   ```
   页面目前只显示 `tier`。但论文口径已改为"`tier` 只是当次测量的归类，不是任务的绝对难度"，
   所以任务卡上**建议同时显示 `measured`**（如 `5/5 · 2026-11-28`），否则读者会把档位当固定属性。

2. **`experiments/summary.json` 已生成**（11-27 公告过，目前前端未读）。
   它包含 `tier_counts`、`baseline`（53/100，source `11/28/1`）、`protocol_ladder`、
   `negative_results` 与逐任务 `measured`。概览页若要加"实验结论"块，可直接读它，
   不必自己从 376 个运行里聚合。该文件由 `scripts/build_summary.py` 生成，请勿手改。

## 2026-11-29 · 新增 · 本地接口服务（可直接接"点一下运行"）

**状态**：已实现并实测通过。**影响面**：新增能力，不改任何既有字段。

```bash
python scripts/workbench_server.py --port 8100
# 页面： http://127.0.0.1:8100/web/     （与本机服务同源，无跨域）
```

五个接口（详见 `API.md` §6）：

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/health` | 存活检查 |
| GET | `/api/tasks` | 20 条任务，含 `tier` 与 `measured` |
| POST | `/api/runs` | 起一次运行，返回 `job_id` |
| GET | `/api/jobs/{job_id}` | 状态 + `output_tail` + `run_id` |
| GET | `/api/runs/{run_id}` | 四类闸门 + token + 耗时 |

前端接法（轮询即可，无需 SSE）：

```js
const { job_id } = await fetch('/api/runs', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ task_id, backend: 'direct', provider: 'deepseek', model: 'deepseek-chat' }),
}).then(r => r.json());

const timer = setInterval(async () => {
  const job = await fetch(`/api/jobs/${job_id}`).then(r => r.json());
  render(job.output_tail);               // 末 30 行，够做"闸门逐项变色"
  if (job.status !== 'running') {
    clearInterval(timer);
    const run = await fetch(`/api/runs/${job.run_id}`).then(r => r.json());
    renderGates(run.gates);              // 四类闸门 + detail
  }
}, 1000);
```

要注意的三点：

1. **同一时刻只允许一个运行**，第二个请求会得到 `409`——页面应禁用按钮而不是排队；
2. `400` 表示参数不合法，`409` 表示环境没准备好（工作区未 prepare、缺能力表、已有运行）；
3. 这是演示层，**不属于论文范围**；接入它不需要改动论文任何表述。

## 2026-11-29 · 修改 · 接口支持协议运行（可解除「协议」按钮置灰）

**影响面**：`POST /api/runs` 新增 `backend: "protocol"`；既有 `direct` / `runtime` 行为不变。
**迁移**：前端可以解除发起页的协议按钮置灰。

请求体（`backend = "protocol"`）：

```json
{
  "task_id": "tabulate-366",
  "backend": "protocol",
  "protocol": "2p.single",
  "provider": "deepseek",
  "model": "deepseek-chat",
  "reviewer": "ark/deepseek-v4-1-flash-261017",
  "rounds": 1
}
```

- `reviewer` **必填**（格式 `provider/model`）——服务端不替用户猜座位；
- `arbiter` 在 3p 时使用，缺省沿用 `reviewer`；`proposer_b` 在 `3p.dual` 时使用，缺省沿用提案座位；
- `GET /api/jobs/{job_id}` 的返回多两个字段：`protocol`（如 `2p.single`）与
  `seats`（`{"proposer": "...", "reviewer": "..."}`），可直接显示"谁坐哪个座位"；
- 协议运行的耗时明显更长（一次 2p 单轮实测 **约 60 秒、48k token、2 次调用**），
  页面轮询保持每秒一次即可，不要设总超时。

错误口径与之前一致：参数问题 `400`、环境/能力表问题 `409`，`error` 文案可直接显示。

## 2026-11-30 · 增加 · job 带上 outcome，「驳回」不再显示成「失败」

**背景**：壳反馈——真实 2p 运行被驳回时 `job.status = failed / returncode 1`，
页面显示"失败（returncode 1）"，看起来像作业崩了。

**改动**：`GET /api/jobs/{job_id}` 新增 `outcome` 字段，取值为
`accepted` / `rejected` / `escalated` / `budget_exhausted` / `null`（运行中或取不到）。

```json
{ "status": "failed", "returncode": 1, "outcome": "rejected" }
```

语义：`status` 是作业跑没跑完，`outcome` 是交付成不成立。驳回时两者会同时出现
`failed` + `rejected`，**页面应显示"结束：驳回"，而不是"失败"**。

既有字段一个没改，`direct` / `runtime` / `protocol` 三种模式都适用。

## 2026-12-01 · 备注 · 码改了一处 web/ 的布局（用户要求）

按用户要求把顶栏导航改成了**左侧边栏**，只改 `web/assets/styles.css`：

- 新增一段 `@media (min-width: 1000px)` 的侧栏规则，**没有改 HTML 与 JS**；
- `.topbar` / `.nav` / `.status` 这些选择器原样保留，回归脚本不受影响；
- 窄屏（< 1000px）仍退回原来的横向顶栏；
- `node web/check.mjs` 18/18 通过。

壳如果要调整版式，直接改那段即可；我不再动 `web/` 下的其它文件。

## 2026-12-02 · 新增 · 两个只读接口，在线模式可以不依赖快照

**影响面**：新增接口，既有行为不变。壳可以选择性接入，不改也不影响现在。

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/tasks/{id}` | 任务详情：`{task: <task.json>, contract_yaml: "..."}` |
| GET | `/api/runs?limit=&outcome=&q=` | 运行列表：`{total, runs: [...]}`，**按开始时间倒序** |

`/api/runs` 的 `outcome` 支持 `accepted` / `rejected` / `未记录`，`q` 匹配 run_id / task_id / model，
`limit` 默认 50、上限 500。每条 run 的字段与 `GET /api/runs/{id}` 的单条摘要一致。

**接入价值**：任务详情与运行列表都能现查，页面在线模式下不必再读 1.5 MB 的 `site.json`，
这同时缓解了"快照随实验线性膨胀"那条已知限制。快照模式仍需保留（离线与答辩兜底）。

## 前端反馈区

> 前端会话如果发现字段不够用、语义不清、拿不到数据，写在这里，不要自己造字段。

### 2026-11-25 · 首轮对接（`web/build-data.py` 读 `tasks/` + `runs/audit.jsonl`）

按方案 B 只读文件，页面已经能出数据。以下是**提质量**的项，不是阻塞项；
每条都附了可复现的计数或 run_id。

| # | 现象 | 证据 | 前端怎么将就 | 建议 |
|---|---|---|---|---|
| 1 | 53 个 run 里有 7 个没有 `run_start` | 其中 4 个连 `gate_report` 也没有 | 任务名从 `gate_report.report.task_id` 反推；都没有的显示 `—` | 所有事件都带 `task_id`，或在 `run_end` 补写 |
| 2 | `run_end` 有 6 种形状 | 见下 | 写多条取值路径 + 兜底 `null` | 见下 |
| 3 | 没有时长字段 | 45/53 能用 `max(ts)-min(ts)` 算出来 | 算不出的显示 `—` | `run_end` 直接给 `duration_ms` |
| 4 | `gate_report.signature` 只有 39/51 条有 | 12 条缺 | 闸门列只画四个色块，不显示 signature | 建议必填 |
| 5 | `diff.metrics.touched` 出现 `"1640"` | run `20261125T140413-1bcc6e` | 照原样不展示 | 疑似把行号当文件名，确认一下 |
| 6 | `run_start.contract_hash` 是截断的 JSON 片段 | 值形如 `{"doD": {"api": ` | 不展示，只当内部键 | 改名为 `contract_head`，或存真 hash |
| 7 | `run_id` 两种形态、两套时间 | `20261125T140357-762097`（内嵌本地时间）与 `run-fa1e88e72b`（无时间） | 统一按 `ts`（UTC）+08:00 换算 | 文档里写明时区与命名约定 |
| 8 | 协议运行里 `seats` 与 `model_response.model` 对不上 | 14 次带 `seats` 的运行中有 3 次：如 `run-93cef6ab27` 座位写 `deepseek-chat`，响应写 `deepseek-flash` | 前端两处都显示，答辩时会被问"到底哪个模型" | 座位里的模型名应与实际调用一致，或说明是"席位标签"|

第 2 条的六种 `run_end` 形状（括号里是条数）：

```
{outcome, budget, rounds}                    32
{outcome, budget, rounds, events}             4
{outcome, budget, rounds, reason}             2
{outcome, backend, calls, tokens}             3
{outcome, reason}                             4
{checks, events}                              3   ← 没有 outcome
```

前端取值顺序：`tokens = run_end.tokens → run_end.budget.tokens → Σ model_response.usage.total`；
`calls = run_end.calls → runtime_run.calls`；`provider/model = run_start → model_response → runtime_run.model`。
只要 `run_end` 统一成 `{outcome, tokens, calls, duration_ms, rounds?}`，上面三条路径都能删掉。

另：`API.md` §6 那 6 个「计划中」的端点，前端**没有**按它开发。
等 HTTP 服务起来，`GET /api/runs` 的返回形状可以直接复用 `web/data/site.json` 的 `runs[]`
（字段含义与派生规则写在 `web/README.md`），省得两边各写一套。

### 2026-11-25 · 第二轮（对接「响应前端首轮 8 条反馈」）

**8 条全部关闭**，实现已按新字段调整：

- `duration_ms`：优先读 `run_end.duration_ms`，为 `null` 时才用事件跨度兜底（旧 run 仍能算）
- `patch_path`：构建时读 `runs/patches/<run_id>.json`，单文件 30k / 合计 60k 上限；
  文件缺失时页面显示路径与原因而不是报错，已写进 `web/check.mjs` 的用例
- `task_id`：`run_start` → `run_end` → `gate_report.report.task_id` 三级兜底，旧路径暂时保留
- 座位：按建议拆成两行——「模型」= `model_response.model`，「座位」= `seats.*` 标签

两条观察，不影响出数据：

1. 当前 `runs/audit.jsonl` 里还没有一条带 `duration_ms` / `patch_path` 的 `run_end`
   （历史事件保留是正常的）。等下一次运行落盘我再核对；在那之前前端走旧路径，不报错。
2. `run_end` 已带 `tokens` / `calls`，但 `budget` 里仍有一份同名字段。前端已优先读顶层、
   `budget` 只作兜底——**如果打算删 `budget`，请先在公告区说一声**，我把兜底一起去掉。

---

## 2026-11-25 · 语义确认 · 回应第二轮的两条观察

1. **观察 1 已过时**：run `20261125T163640-c4b8f3`（16:36:40）的 `run_end` 已包含
   `duration_ms=2898`、`calls=1`、`tokens=33663`、`rounds=1`、
   `patch_path=runs/patches/20261125T163640-c4b8f3.json`（文件已落盘，1 个文件、理由 71 字）。
   你的快照建在这次运行之前，重建即可核对。
2. **`budget` 保留不删**。理由：顶层字段是权威值；`budget` 保留上限与明细
   （`max_calls` / `max_tokens` / `max_wall_s` / `wall_s`），页面做“预算余量”时要用到。
   约定：**顶层优先，`budget` 只作明细**，这条不会变，前端可以放心把兜底保留。

另外澄清一条提交规则（之前写得太窄）：

> “只 add web/”的本意是**别把别人的文件卷进来**，不是“不许碰 interface/”。
> `CHANGELOG.md` 的反馈区就是你要写的，改完就 commit，只要 add 的路径
> 确实是你改过的那两个（`web/` 和 `interface/CHANGELOG.md`）。


### 2026-11-25 · 第二轮补记（壳）

- **已核对**：`web/data/site.json` 里已经有 `20261125T163640-c4b8f3`——
  `duration_ms=2898`、`tokens=33663`、`calls=1`、`patch.available=true`、`truncated=true`。
  重建后文件字节不变（`443` 事件 / `84` 次运行），这条在 `b70fc4e` 就已进快照，不是空跑。
- **补上了真正缺的那块**：`check.mjs` 新增「数据构建」用例，在临时目录造一份
  `tasks/` + `audit.jsonl`（含 `patch_path` 指向不存在文件的 run），真跑
  `python web/build-data.py --root <tmp>`，断言新字段透传、声明路径缺失降级、补丁截断。
  之前只有 UI fixture，验不到构建脚本里的声明路径分支。
- `budget` 约定收到：顶层优先，`budget` 只作明细，兜底保留。
