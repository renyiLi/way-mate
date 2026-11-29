# 前端会话（壳）工作小结

> 覆盖 2026-11-25 → 11-28，共 9 次提交。文中所有数字都可用 `python web/build-data.py`
> 从 `tasks/` 与 `runs/audit.jsonl` 重算，不手写。

## 1. 一句话

把"随行交付台"从一张静态海报，做成一个**只读真实运行记录、可离线打开、有回归脚本**的工作台：数据在构建期生成，页面零依赖、零请求。

## 2. 边界

| 可以 | 不做 |
|---|---|
| 写 `web/` | 改 `src/dbw/`、`scripts/`、`tests/` |
| 读 `tasks/`、`runs/` | 往 `tasks/`、`experiments/` 写 |
| 写 `interface/CHANGELOG.md` 的「前端反馈区」 | 改 `API.md` 与公告区 |

例外记录：预览服务器最初误放在 `scripts/serve_web.py`，11-25 已移到 `web/tools/serve_web.py`，`scripts/` 下不再有壳的文件。

## 3. 产物

| 文件 | 行数 | 作用 |
|---|---|---|
| `index.html` | 234 | 单页骨架：顶栏 + 概览 + `#app` 挂载点 |
| `style.html` | 359 | 活样式表：色板、字号、组件各状态 |
| `assets/styles.css` | 1226 | 全部样式（tokens、版式、组件、响应式） |
| `assets/print.css` | 108 | A4 打印（`media="print"`，可 `?print=1` 预览） |
| `assets/app.js` | 1565 | 渲染 + hash 路由 + 快捷键 + CSV |
| `build-data.py` | 536 | 构建期数据：读 `tasks/`、`runs/` → `data/site.{json,js}` |
| `check.mjs` | 600+ | 回归：自起静态服务 + headless Chrome，17 条断言 |
| `tools/serve_web.py` | 68 | 本地预览服务器（标准库） |
| `data/site.json` | — | 1.4 MB 数据快照（人看 / 工具用 / 论文取数） |
| `data/site.js` | — | 同数据包成 `window.__DBW_DATA__`，`file://` 也能读 |
| `assets/fonts/` | — | 228 KB 自托管 Archivo + IBM Plex Mono（不依赖 CDN） |
| `preview/` | — | 截图（桌面 / 移动 / 任务 / 运行 / 对比 / 样式） |

## 4. 数据管线（方案 B）

```
tasks/*/task.json      ─┐
tasks/*/contract.yaml  ─┼─▶ web/build-data.py ─▶ web/data/site.json   人看
runs/audit.jsonl       ─┤                     └▶ web/data/site.js     页面
runs/patches/*.json    ─┘
```

规则：

- 按 `run_id` 聚合事件；缺哪类事件就留空，**不猜、不补零**
- 字段来源有优先级：`tokens`（`run_end.tokens` → `budget.tokens` → Σ `usage.total`）、
  `calls`（`run_end.calls` → `runtime_run.calls`）、
  `duration_ms`（`run_end.duration_ms` → 事件跨度）、
  `task_id`（`run_start` → `run_end` → `gate_report`）、
  `provider/model`（`run_start` → `model_response` → `runtime_run.model`）
- 派生字段单独命名，不与后端字段混：`started_at/ended_at`、`tasks[].runs`、`gate_stats`、`timeline`
- 体积控制：补丁单文件 30k 字符、合计 60k；**正文只保留最近 3 份**（240 KB 上限），
  更早的留路径与字数（`content_omitted`）
- 容错：补丁文件缺失 → `available=false`；坏 JSON 行跳过并计数；没有 `runs/` 也能生成空数据

### 当前快照（2026-11-28 17:04，最近一次运行）

| 指标 | 值 |
|---|---|
| 任务 | 20 |
| 运行 | 376 |
| 带闸门判定 | 330 |
| 审计事件 | 1988 |
| 结果分布 | 交付成立 211 · 驳回 136 · 未记录 17 |
| 闸门失败 | tests 108/330 · diff 8 · lint 5 · api 0 |
| 模型 / 端点 | 5 / 2 |
| 补丁落盘 | 209 份（快照保留最近 3 份正文） |

## 5. 页面与功能

| 路由 | 视图 | 关键点 |
|---|---|---|
| `#/` | 概览 | 主张、判定板回放最近一次运行、任务摘要、闸门统计、最近失败、最近 8 次运行 |
| `#/tasks` | 任务列表 | 任务卡（tier、验收命令、预算、自检） |
| `#/tasks/<id>` | 任务详情 | 契约字段表 + 原文、运行时间轴、该任务运行表、按模型汇总 |
| `#/runs` | 运行列表 | 关键字搜索、结果筛选、CSV 导出、键盘上下键 |
| `#/runs/<id>` | 运行详情 | 元信息、闸门逐项、预算余量、补丁、事件时间线、`c` 对比上一次 |
| `#/runs/compare?a=&b=` | 对比 | 元信息与四类闸门逐行对照，差异标黄 |
| `#/launch` | 发起 | 选任务/后端/模型 → 生成 CLI 命令（复制到终端）、建任务命令、供应商能力矩阵 |

交互约定：筛选进 URL（`?q=&outcome=`）；`/` 聚焦搜索、`Esc` 清空、`↑↓/Home/End` 行间移动、
`c` 对比；换页焦点落 `h2`、标题随视图变；`prefers-reduced-motion` 下判定板不回放。

## 6. 设计

- 母题：车间验收台（验收单、闸门栏杆、警示胶带、竣工章），不是通用 dashboard
- 9 个颜色 token：纸 `#E8E9E2` / 面板 `#F4F4EE` / 墨 `#15170F` / 灰 / 线 / 安全黄 `#E0B418` /
  朱砂 `#A82C1B` / 通过绿 `#2A5A43`
- 字体：Archivo（拉丁与数字）+ 系统黑体（中文）+ IBM Plex Mono（机器值），全部离线可用
- 形状：圆角 2–3px、只用无模糊硬投影；警示胶带全页仅一处
- 打印：A4 只留证据（判定、闸门、时间线、预算），颜色 `print-color-adjust: exact`
- 规范落在 `web/DESIGN.md`，活样式表是 `web/style.html`

## 7. 质量与验证

`node web/check.mjs` —— 零依赖，自起静态服务 + headless Chrome（CDP），**18 条**：

```
概览数字 / 任务详情与时间轴 / 运行列表筛选与搜索 / 键盘 / 运行详情闸门与时间线 /
运行对比 / CSV 导出 / 补丁可读 / 数据构建（新字段 + 降级补丁）/ 预算余量 /
预算超限转朱砂 / 发起页命令 / 接口轮询与 409 / 协议座位 / 缺失补丁不崩 / 打印媒体 / 无未捕获异常
```

其中两条不是"看页面"：

- **数据构建**：临时目录造 `tasks/` + `audit.jsonl`，真跑 `build-data.py`，断言 8 项
  （`duration_ms` 透传、`patch_path` 缺失降级、补丁 30k 截断……）
- **缺失补丁 / 预算超限**：fixture 把真实 `site.json` 改一处再注入，复现真实数据里等不到的状态

编码约定：UTF-8 无 BOM、LF、2 空格、类名 kebab-case；每次提交只 `git add` 自己改的路径。

## 8. 协作记录

- 首轮 8 条反馈：7 条被修（`run_end` 形状、`duration_ms`、`task_id`、`signature`、
  `contract_hash`、`run_id`、`patch_path`），1 条是语义澄清（`touched` 里的 `"1640"`
  是模型误建的空文件，不是行号）
- 第二轮：8 条全部关闭；补充数据层用例；`budget` 约定为"顶层权威、budget 作明细"
- 语义澄清：`seats.*` 是**座位标签**，`model_response.model` 是服务端返回的模型名，
  页面拆成「模型」与「座位」两行显示
- 提交规则澄清后，`interface/CHANGELOG.md` 的反馈区由壳维护并提交

## 9. 已知限制

1. 数据是**快照**：`runs/` 不入库，新克隆的仓库要重跑 `build-data.py`；页面不自动刷新
2. 快照体积随实验线性增长（376 运行 → 1.4 MB）。到 2 MB 左右需要加"只保留最近 N 天
   `detail`"或分片加载
3. 补丁正文只保留最近 3 份，更早的只有路径与字数
4. 打印不含补丁代码块（太长），只打证据性内容
5. 无障碍做到语义、焦点、键盘与对比度，但没做读屏实测
6. 对比页一次只能比两条，没有多选

## 10. 后续建议

1. **快照瘦身**：`detail` 按时间裁剪、运行列表与详情拆两个文件（首屏只加载摘要）
2. **预算跑满的真实样本**：目前 `over` 只靠 fixture 验过，等一次 `budget_exhausted` 再补真实用例
3. **任务级对比入口**：同一任务上 `2p` vs `3p` 并排（复用对比视图，加"按协议"选择）
4. **最近失败接时间轴**：现在只是 5 行列表，可以点开看这一批失败的时间分布

## 11. 怎么用

```bash
python web/build-data.py          # 生成/更新数据（读 tasks/ 与 runs/）
python web/tools/serve_web.py     # 本地预览（或直接双击 web/index.html）
node web/check.mjs                # 回归，18 条
```

改了 `tasks/`、跑过新的 `runs/` 之后，重跑一次 `build-data.py` 再刷新页面。
