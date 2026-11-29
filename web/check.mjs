#!/usr/bin/env node
/**
 * 壳的回归脚本：自己起静态服务、自己拉 headless Chrome、跑一组真实交互断言。
 *
 *   node web/check.mjs            # 跑全部用例
 *   node web/check.mjs --filter patch
 *   CHROME_PATH=/path/to/chrome node web/check.mjs
 *
 * 零依赖：用 node 内置 http + WebSocket（Node 20+），CDP 驱动 Chrome。
 * 退出码 0 表示全绿；1 表示有用例失败（会逐条打印）。
 */

import { createServer } from "node:http";
import { readFile, stat, mkdtemp, rm, cp, mkdir, writeFile } from "node:fs/promises";
import { spawn, execFile } from "node:child_process";
import { promisify } from "node:util";
import { existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, extname, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(WEB, "..");

/* 接口 mock：默认关闭，只有「接口模式」用例打开它；其余用例仍跑静态快照 */
const mock = { health: false, busy: false, polls: 0, posts: 0, lastBody: null, protoPolls: 0, protoBody: null };
const wait = (ms) => new Promise((resolveWait) => setTimeout(resolveWait, ms));

function readBody(req) {
  return new Promise((resolveBody) => {
    let data = "";
    req.on("data", (chunk) => {
      data += chunk;
    });
    req.on("end", () => resolveBody(data));
  });
}

function sendJson(res, code, payload) {
  res.writeHead(code, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
  res.end(JSON.stringify(payload));
}

function handleApi(req, res, url) {
  return handleApiAsync(req, res, url).catch((error) => sendJson(res, 500, { error: String(error) }));
}

async function handleApiAsync(req, res, url) {
  if (url.pathname === "/api/health") {
    if (!mock.health) return sendJson(res, 404, { error: "未知接口" });
    return sendJson(res, 200, { ok: true, time: new Date().toISOString() });
  }
  if (url.pathname === "/api/runs" && req.method === "POST") {
    const raw = await readBody(req);
    let body = {};
    try {
      body = JSON.parse(raw || "{}");
    } catch {
      body = {};
    }
    mock.posts += 1;
    mock.lastBody = body;
    if (mock.busy) return sendJson(res, 409, { error: "已有运行在进行：job-mock-busy，等它结束再试" });
    if (body.backend === "protocol") {
      if (!body.reviewer) return sendJson(res, 400, { error: "protocol 模式缺少 reviewer" });
      mock.protoBody = body;
      mock.protoPolls = 0;
      return sendJson(res, 202, { job_id: "job-mock-proto", status: "running" });
    }
    mock.polls = 0;
    return sendJson(res, 202, { job_id: "job-mock-1", status: "running" });
  }
  if (url.pathname === "/api/jobs/job-mock-proto") {
    mock.protoPolls += 1;
    const running = mock.protoPolls < 2;
    const body = mock.protoBody || {};
    return sendJson(res, 200, {
      job_id: "job-mock-proto",
      status: running ? "running" : "done",
      protocol: body.protocol || "2p.single",
      seats: {
        proposer: (body.provider || "") + "/" + (body.model || ""),
        reviewer: body.reviewer || "",
        arbiter: body.arbiter || null
      },
      run_id: "20261129T000000-proto01",
      returncode: running ? null : 0,
      output_tail: running ? ["  [PASS] tests  全部通过；通过 1"] : ["  [PASS] tests  全部通过；通过 1", "  => 全绿（可交付）"]
    });
  }
  if (url.pathname === "/api/runs/20261129T000000-proto01") {
    return sendJson(res, 200, {
      run_id: "20261129T000000-proto01",
      task_id: "tabulate-366",
      model: "deepseek-chat",
      outcome: "accepted",
      tokens: 48000,
      calls: 2,
      duration_ms: 60000,
      events: 6,
      gates: [
        { name: "tests", ok: true, detail: "全部通过；通过 1" },
        { name: "lint", ok: true, detail: "新增 0" },
        { name: "api", ok: true, detail: "契约未冻结接口" },
        { name: "diff", ok: true, detail: "改动 1 个文件 / 2 行" }
      ]
    });
  }
  if (url.pathname === "/api/jobs/job-mock-1") {
    mock.polls += 1;
    const running = mock.polls < 3;
    const tail = ["  [PASS] tests  全部通过；通过 1", "  [PASS] lint  新增 0"];
    if (!running) {
      tail.push("  [PASS] api  契约未冻结接口", "  [PASS] diff  改动 1 个文件 / 2 行", "  => 全绿（可交付）");
    }
    return sendJson(res, 200, {
      job_id: "job-mock-1",
      status: running ? "running" : "done",
      run_id: "20261129T000000-mock01",
      returncode: running ? null : 0,
      output_tail: tail
    });
  }
  if (url.pathname === "/api/runs/20261129T000000-mock01") {
    return sendJson(res, 200, {
      run_id: "20261129T000000-mock01",
      task_id: "tabulate-366",
      model: "deepseek-chat",
      outcome: "accepted",
      tokens: 1234,
      calls: 1,
      duration_ms: 2000,
      events: 5,
      gates: [
        { name: "tests", ok: true, detail: "全部通过；通过 1" },
        { name: "lint", ok: true, detail: "新增 0" },
        { name: "api", ok: true, detail: "契约未冻结接口" },
        { name: "diff", ok: true, detail: "改动 1 个文件 / 2 行" }
      ]
    });
  }
  return sendJson(res, 404, { error: "未知接口" });
}

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".woff2": "font/woff2",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".md": "text/markdown; charset=utf-8"
};

const execFileAsync = promisify(execFile);

async function runPython(args) {
  try {
    const { stdout, stderr } = await execFileAsync(process.env.PYTHON || "python", args, { cwd: ROOT });
    return { code: 0, stdout, stderr };
  } catch (error) {
    return { code: error.code || 1, stdout: error.stdout || "", stderr: error.stderr || String(error) };
  }
}

function findChrome() {  if (process.env.CHROME_PATH && existsSync(process.env.CHROME_PATH)) return process.env.CHROME_PATH;
  const candidates = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium"
  ];
  return candidates.find((path) => existsSync(path)) || null;
}

/* ---------------- 静态服务（含 fixture 注入） ---------------- */

async function startServer() {
  const server = createServer(async (req, res) => {
    const url = new URL(req.url, "http://127.0.0.1");
    try {
      if (url.pathname.startsWith("/api/")) {
        handleApi(req, res, url);
        return;
      }
      if (url.pathname === "/web/__fixture") {
        const html = await buildFixture(url.searchParams.get("case") || "missing-patch");
        res.writeHead(200, { "content-type": MIME[".html"], "cache-control": "no-store" });
        res.end(html);
        return;
      }
      const filePath = join(ROOT, decodeURIComponent(url.pathname));
      if (!filePath.startsWith(ROOT)) {
        res.writeHead(403).end("forbidden");
        return;
      }
      const info = await stat(filePath).catch(() => null);
      const target = info && info.isDirectory() ? join(filePath, "index.html") : filePath;
      const body = await readFile(target);
      res.writeHead(200, { "content-type": MIME[extname(target)] || "application/octet-stream", "cache-control": "no-store" });
      res.end(body);
    } catch {
      res.writeHead(404, { "content-type": "text/plain; charset=utf-8" }).end("not found");
    }
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  return { server, port: server.address().port };
}

function escapeForInlineScript(json) {
  return json.replace(/</g, "\\u003c").replace(/\u2028/g, "\\u2028").replace(/\u2029/g, "\\u2029");
}

async function buildFixture(name) {
  const html = await readFile(join(WEB, "index.html"), "utf8");
  const data = JSON.parse(await readFile(join(WEB, "data", "site.json"), "utf8"));

  if (name === "missing-patch") {
    const run = data.runs.find((item) => item.gate) || data.runs[0];
    run.patch = { path: "runs/patches/" + run.run_id + ".json", available: false, reason: "missing" };
    data.__fixture = { case: name, run_id: run.run_id };
  } else if (name === "over-budget") {
    const run = data.runs.find((item) => item.gate) || data.runs[0];
    run.budget = { calls: 50, max_calls: 40, tokens: 210000, max_tokens: 200000 };
    run.calls = 50;
    run.tokens = 210000;
    data.__fixture = { case: name, run_id: run.run_id };
  } else if (name === "with-patch") {
    const run = data.runs.find((item) => item.gate) || data.runs[0];
    run.patch = {
      path: "runs/patches/" + run.run_id + ".json",
      available: true,
      files: [{ path: "tabulate/__init__.py", chars: 24, content: "def parse_kv(text):\n    pass\n" }],
      rationale: "fixture 里塞的假补丁，只用来验证渲染路径",
      truncated: false
    };
    data.__fixture = { case: name, run_id: run.run_id };
  }

  const injection =
    '<script>window.__DBW_DATA__ = ' + escapeForInlineScript(JSON.stringify(data)) + ";</script>";
  return html.replace('<script src="data/site.js"></script>', injection);
}

/* ---------------- CDP ---------------- */

function connect(url) {
  return new Promise((resolveConnect, reject) => {
    const socket = new WebSocket(url);
    socket.onopen = () => resolveConnect(socket);
    socket.onerror = () => reject(new Error("CDP websocket failed"));
  });
}

function makeClient(socket) {
  let nextId = 0;
  const pending = new Map();
  const exceptions = [];
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.method === "Runtime.exceptionThrown") {
      exceptions.push(message.params.exceptionDetails.text || "exception");
      return;
    }
    if (message.id && pending.has(message.id)) {
      const { resolveCall, rejectCall } = pending.get(message.id);
      pending.delete(message.id);
      message.error ? rejectCall(new Error(JSON.stringify(message.error))) : resolveCall(message.result);
    }
  };
  return {
    exceptions,
    send(method, params = {}) {
      return new Promise((resolveCall, rejectCall) => {
        const id = ++nextId;
        pending.set(id, { resolveCall, rejectCall });
        socket.send(JSON.stringify({ id, method, params }));
      });
    }
  };
}

async function waitForDevtools(port) {
  for (let i = 0; i < 80; i += 1) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (res.ok) return;
    } catch {
      /* 还没起来 */
    }
    await new Promise((resolveWait) => setTimeout(resolveWait, 150));
  }
  throw new Error("DevTools 没起来");
}

/* ---------------- 断言 ---------------- */

const results = [];
const only = process.argv.includes("--filter")
  ? process.argv[process.argv.indexOf("--filter") + 1]
  : null;

function record(name, ok, detail) {
  results.push({ name, ok, detail });
  const mark = ok ? "PASS" : "FAIL";
  console.log(`  [${mark}] ${name}${detail ? " — " + detail : ""}`);
}

async function main() {
  const chromePath = findChrome();
  if (!chromePath) {
    console.error("找不到 Chrome。设置 CHROME_PATH 环境变量，或把 Chrome 装到默认位置。");
    process.exit(2);
  }
  if (!existsSync(join(WEB, "data", "site.json"))) {
    console.error("缺少 web/data/site.json。先跑：python web/build-data.py");
    process.exit(2);
  }

  const { server, port } = await startServer();
  const base = `http://127.0.0.1:${port}/web/`;
  const profile = await mkdtemp(join(tmpdir(), "dbw-check-"));
  const debugPort = 9400 + Math.floor(Math.random() * 400);
  const chrome = spawn(chromePath, [
    "--headless=new",
    "--disable-gpu",
    "--no-first-run",
    "--hide-scrollbars",
    "--mute-audio",
    `--remote-debugging-port=${debugPort}`,
    `--user-data-dir=${profile}`,
    "about:blank"
  ]);

  const cleanup = async () => {
    try { chrome.kill(); } catch { /* 已经退了 */ }
    server.close();
    await rm(profile, { recursive: true, force: true }).catch(() => {});
  };

  try {
    await waitForDevtools(debugPort);
    const targetRes = await fetch(`http://127.0.0.1:${debugPort}/json/new?about:blank`, { method: "PUT" });
    const target = await targetRes.json();
    const socket = await connect(target.webSocketDebuggerUrl);
    const client = makeClient(socket);
    await client.send("Page.enable");
    await client.send("Runtime.enable");

    const navigate = async (url, settle = 900) => {
      await client.send("Page.navigate", { url });
      await new Promise((resolveWait) => setTimeout(resolveWait, settle));
    };
    const evaluate = async (expression) => {
      const result = await client.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
      if (result.exceptionDetails) {
        throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
      }
      return result.result.value;
    };

    const cases = [
      ["概览", async () => {
        await navigate(base);
        const value = await evaluate(`(() => ({
          facts: document.querySelectorAll('#facts dd').length,
          checks: document.querySelectorAll('.board .check').length,
          rows: document.querySelectorAll('#runs-body tr').length,
          nav: document.querySelector('.nav a[aria-current="page"]').textContent.trim()
        }))()`);
        return value.facts === 4 && value.checks === 4 && value.rows > 0 && value.nav === "概览"
          ? [true, `facts=${value.facts} checks=${value.checks} rows=${value.rows}`]
          : [false, JSON.stringify(value)];
      }],

      ["任务详情与时间轴", async () => {
        const id = await evaluate(`(() => window.__DBW_DATA__.tasks[0].id)()`);
        await navigate(`${base}#/tasks/${id}`);
        const value = await evaluate(`(() => ({
          title: document.title,
          dots: document.querySelectorAll('.run-timeline a.tl-dot').length,
          rows: document.querySelectorAll('table.runs tbody tr').length,
          modelRows: document.querySelectorAll('.model-table tbody tr').length,
          focus: document.activeElement.tagName,
          nav: document.querySelector('.nav a[aria-current="page"]').textContent.trim()
        }))()`);
        return value.title.startsWith(id) && value.focus === "H2" && value.nav === "任务" && value.rows > 0
          ? [true, `dots=${value.dots} rows=${value.rows} modelRows=${value.modelRows}`]
          : [false, JSON.stringify(value)];
      }],

      ["运行列表筛选与搜索", async () => {
        await navigate(`${base}#/runs?outcome=rejected`);
        const filtered = await evaluate(`(() => ({
          rows: document.querySelectorAll('#runs-view-body tbody tr').length,
          count: document.querySelector('.runs-count').textContent,
          on: document.querySelector('.filter.is-on').dataset.filter
        }))()`);
        const typed = await evaluate(`(async () => {
          const input = document.querySelector('#run-search');
          input.value = 'kimi';
          input.dispatchEvent(new Event('input', { bubbles: true }));
          await new Promise((r) => setTimeout(r, 350));
          return { hash: location.hash, rows: document.querySelectorAll('#runs-view-body tbody tr').length };
        })()`);
        return filtered.on === "rejected" && typed.hash.includes("q=kimi") && typed.rows > 0
          ? [true, `rejected=${filtered.rows} kimi=${typed.rows}`]
          : [false, JSON.stringify({ filtered, typed })];
      }],

      ["键盘：斜杠与上下键", async () => {
        await navigate(`${base}#/runs`);
        const value = await evaluate(`(() => {
          document.body.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true }));
          const searchFocused = document.activeElement.id === 'run-search';
          document.activeElement.blur();
          const links = [...document.querySelectorAll('#app .row-link')];
          links[0].focus();
          links[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
          const moved = document.activeElement === links[1];
          document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
          const jumped = document.activeElement === links[links.length - 1];
          return { searchFocused, moved, jumped };
        })()`);
        return value.searchFocused && value.moved && value.jumped ? [true, "焦点正常"] : [false, JSON.stringify(value)];
      }],

      ["运行详情：闸门与时间线", async () => {
        const runId = await evaluate(`(() => { const run = window.__DBW_DATA__.runs.find((item) => item.gate); return run.run_id; })()`);
        await navigate(`${base}#/runs/${runId}`);
        const value = await evaluate(`(() => ({
          gates: document.querySelectorAll('.gate-line').length,
          items: document.querySelectorAll('.timeline li').length,
          hasGate: !!document.querySelector('.gate-verdict')
        }))()`);
        return value.gates === 4 && value.items > 0 && value.hasGate ? [true, `gates=${value.gates} events=${value.items}`] : [false, JSON.stringify(value)];
      }],

      ["运行对比", async () => {
        const ids = await evaluate(`(() => window.__DBW_DATA__.runs.filter((run) => run.gate).slice(0, 2).map((run) => run.run_id))()`);
        await navigate(`${base}#/runs/compare?a=${ids[0]}&b=${ids[1]}`);
        const value = await evaluate(`(() => ({
          rows: document.querySelectorAll('.compare-table tbody tr').length,
          diffs: document.querySelectorAll('.compare-table tbody tr.is-diff').length
        }))()`);
        return value.rows >= 11 ? [true, `rows=${value.rows} diffs=${value.diffs}`] : [false, JSON.stringify(value)];
      }],

      ["CSV 导出", async () => {
        await navigate(`${base}#/runs?outcome=rejected`);
        const value = await evaluate(`(async () => {
          let captured = null;
          const original = URL.createObjectURL;
          URL.createObjectURL = (blob) => { captured = blob; return 'blob:captured'; };
          document.querySelector('#export-csv').click();
          URL.createObjectURL = original;
          if (!captured) return { error: 'no blob' };
          const text = await captured.text();
          const CRLF = String.fromCharCode(13) + String.fromCharCode(10);
          const lines = text.split(CRLF).filter(Boolean);
          return {
            header: lines[0].split(',').length,
            lines: lines.length,
            rows: document.querySelectorAll('#runs-view-body tbody tr').length
          };
        })()`);
        return value.header === 17 && value.lines === value.rows + 1
          ? [true, `header=${value.header} lines=${value.lines}`]
          : [false, JSON.stringify(value)];
      }],

      ["补丁可读（有则验证）", async () => {
        const run = await evaluate(`(() => {
          const item = window.__DBW_DATA__.runs.find((entry) => entry.patch && entry.patch.available);
          return item ? { id: item.run_id, file: item.patch.files[0] ? item.patch.files[0].path : null } : null;
        })()`);
        if (!run) return [true, "快照里还没有补丁文件，跳过"];
        await navigate(`${base}#/runs/${run.id}`);
        const value = await evaluate(`(() => ({
          files: document.querySelectorAll('.patch-file').length,
          name: document.querySelector('.patch-file summary') ? document.querySelector('.patch-file summary').textContent.trim() : null,
          rationale: document.querySelector('.patch-rationale') ? document.querySelector('.patch-rationale').textContent.trim().length : 0
        }))()`);
        return value.files > 0 && value.name && value.name.indexOf(run.file) !== -1
          ? [true, `files=${value.files} rationale=${value.rationale}`]
          : [false, JSON.stringify(value)];
      }],

      ["数据构建：新字段生效与降级补丁", async () => {
        const tmp = await mkdtemp(join(tmpdir(), "dbw-build-"));
        const taskDir = join(tmp, "tasks", "tabulate-366");
        await mkdir(taskDir, { recursive: true });
        await mkdir(join(tmp, "runs", "patches"), { recursive: true });
        for (const name of ["task.json", "contract.yaml"]) {
          await cp(join(ROOT, "tasks", "tabulate-366", name), join(taskDir, name));
        }

        const missingRun = "20260101T000000-aaaaaa";
        const patchedRun = "20260101T000100-bbbbbb";
        const events = [
          { ts: "2026-01-01T00:00:00+08:00", run_id: missingRun, event: "run_start", task_id: "tabulate-366", provider: "deepseek", model: "deepseek-chat" },
          { ts: "2026-01-01T00:00:02+08:00", run_id: missingRun, event: "run_end", outcome: "accepted", tokens: 555, calls: 3, duration_ms: 1234, patch_path: "runs/patches/" + missingRun + ".json" },
          { ts: "2026-01-01T00:01:00+08:00", run_id: patchedRun, event: "run_start", task_id: "tabulate-366", provider: "deepseek", model: "deepseek-chat" },
          { ts: "2026-01-01T00:01:00+08:00", run_id: patchedRun, event: "run_end", outcome: "accepted", tokens: 1, calls: 1, duration_ms: 2, patch_path: "runs/patches/" + patchedRun + ".json" }
        ];
        await writeFile(join(tmp, "runs", "audit.jsonl"), events.map((item) => JSON.stringify(item)).join("\n") + "\n", "utf8");
        await writeFile(
          join(tmp, "runs", "patches", patchedRun + ".json"),
          JSON.stringify({ run_id: patchedRun, files: { "big.py": "x".repeat(40000) }, rationale: "合成补丁" }),
          "utf8"
        );

        const build = await runPython(["web/build-data.py", "--root", tmp, "--out", join(tmp, "web", "data")]);
        if (build.code !== 0) {
          await rm(tmp, { recursive: true, force: true });
          return [false, "build-data 失败: " + String(build.stderr).slice(0, 160)];
        }
        const data = JSON.parse(await readFile(join(tmp, "web", "data", "site.json"), "utf8"));
        const missing = data.runs.find((run) => run.run_id === missingRun) || {};
        const patched = data.runs.find((run) => run.run_id === patchedRun) || {};

        const checks = {
          duration_ms: missing.duration_ms === 1234,
          tokens: missing.tokens === 555,
          calls: missing.calls === 3,
          task_id: missing.task_id === "tabulate-366",
          degraded: Boolean(missing.patch) && missing.patch.available === false,
          degradedPath: Boolean(missing.patch) && String(missing.patch.path).indexOf(missingRun) !== -1,
          readable: Boolean(patched.patch) && patched.patch.available === true,
          truncated: Boolean(patched.patch) && patched.patch.truncated === true &&
            patched.patch.files[0].content.length === 30000
        };
        await rm(tmp, { recursive: true, force: true });

        const bad = Object.keys(checks).filter((key) => !checks[key]);
        return bad.length ? [false, "失败项: " + bad.join(", ")] : [true, Object.keys(checks).length + " 项断言"];
      }],

      ["预算余量（真实数据）", async () => {
        const runId = await evaluate(`(() => {
          const item = window.__DBW_DATA__.runs.find((run) => run.budget && typeof run.budget.max_tokens === 'number');
          return item ? item.run_id : null;
        })()`);
        if (!runId) return [true, "快照里没有带上限的运行，跳过"];
        await navigate(`${base}#/runs/${runId}`);
        const value = await evaluate(`(() => ({
          meters: document.querySelectorAll('.meter').length,
          over: document.querySelectorAll('.meter.is-over').length,
          section: !!document.querySelector('.budget')
        }))()`);
        return value.meters > 0 && value.section
          ? [true, `meters=${value.meters} over=${value.over}`]
          : [false, JSON.stringify(value)];
      }],

      ["发起页：命令随选项变化", async () => {
        await navigate(`${base}#/launch`);
        const single = await evaluate(`(() => {
          const taskSelect = document.querySelector('#launch-task');
          taskSelect.value = window.__DBW_DATA__.tasks[0].id;
          taskSelect.dispatchEvent(new Event('change', { bubbles: true }));
          return {
            cmd: document.querySelector('#launch-cmd').textContent.trim(),
            task: window.__DBW_DATA__.tasks[0].id,
            caps: document.querySelectorAll('.cap-table tbody tr').length,
            capTotal: (window.__DBW_DATA__.capabilities || []).length
          };
        })()`);
        const protocol = await evaluate(`(() => {
          document.querySelector('.seg-inline [data-mode="protocol"]').click();
          return {
            cmd: document.querySelector('#launch-cmd').textContent.trim(),
            seats: document.querySelectorAll('#launch-protocol select').length,
            hidden: document.querySelector('#launch-protocol').hidden
          };
        })()`);
        const ok =
          single.cmd.includes("run_once.py") &&
          single.cmd.includes("--task tasks/" + single.task) &&
          single.cmd.includes("--model ") &&
          single.caps === single.capTotal &&
          protocol.cmd.includes("run_protocol.py") &&
          protocol.cmd.includes("--proposer ") &&
          protocol.cmd.includes("--reviewer ") &&
          protocol.cmd.includes("--rounds ") &&
          protocol.seats >= 5 &&
          protocol.hidden === false;
        return ok ? [true, "single + protocol 命令正确"] : [false, JSON.stringify({ single, protocol })];
      }],

      ["接口模式：运行中禁用按钮", async () => {
        mock.health = true;
        mock.busy = false;
        await navigate(`${base}?api=1#/launch`, 1600);
        const ready = await evaluate(`(() => {
          const live = document.querySelector('#launch-live');
          return Boolean(document.querySelector('#launch-run')) && live && !live.hidden;
        })()`);
        if (!ready) {
          mock.health = false;
          return [false, "没有进入接口模式（按钮或面板缺失）"];
        }
        await evaluate(`document.querySelector('#launch-run').click(); 1`);
        await wait(300);
        const during = await evaluate(`(() => {
          const button = document.querySelector('#launch-run');
          return { disabled: button.disabled, text: button.textContent.trim() };
        })()`);
        await wait(1200);
        const stillRunning = await evaluate(`document.querySelector('#launch-run').disabled`);
        for (let i = 0; i < 20; i += 1) {
          if (!(await evaluate(`document.querySelector('#launch-run').disabled`))) break;
          await wait(300);
        }
        const after = await evaluate(`(() => ({
          disabled: document.querySelector('#launch-run').disabled,
          pass: document.querySelectorAll('#launch-gates .gate-line[data-state="pass"]').length,
          result: document.querySelector('#launch-result').textContent.trim().slice(0, 40)
        }))()`);
        mock.health = false;
        return during.disabled && during.text.includes("运行中") && stillRunning && !after.disabled && after.pass === 4
          ? [true, `禁用中 → 结束后恢复，闸门 ${after.pass}/4`]
          : [false, JSON.stringify({ during, stillRunning, after })];
      }],

      ["接口 409：原文显示且不抛异常", async () => {
        mock.health = true;
        mock.busy = true;
        await navigate(`${base}?api=2#/launch`, 1600);
        const exists = await evaluate(`Boolean(document.querySelector('#launch-run'))`);
        if (!exists) {
          mock.busy = false;
          mock.health = false;
          return [false, "没有渲染运行按钮"];
        }
        await evaluate(`document.querySelector('#launch-run').click(); 1`);
        await wait(700);
        const value = await evaluate(`(() => {
          const box = document.querySelector('#launch-error');
          const button = document.querySelector('#launch-run');
          return { hidden: box.hidden, text: box.textContent.trim(), disabled: button.disabled };
        })()`);
        mock.busy = false;
        mock.health = false;
        return !value.hidden && value.text.includes("已有运行在进行") && !value.disabled
          ? [true, value.text.slice(0, 36)]
          : [false, JSON.stringify(value)];
      }],

      ["协议模式：reviewer 拦截与座位显示", async () => {
        mock.health = true;
        mock.busy = false;
        mock.posts = 0;
        mock.protoBody = null;
        await navigate(`${base}?api=3#/launch`, 1600);
        const ready = await evaluate(`Boolean(document.querySelector('#launch-run'))`);
        if (!ready) {
          mock.health = false;
          return [false, "没有渲染运行按钮"];
        }
        await evaluate(`document.querySelector('.seg-inline [data-mode="protocol"]').click(); 1`);

        /* 1) reviewer 空着点运行：应被前端拦下，不发请求 */
        const blocked = await evaluate(`(() => {
          document.querySelector('#launch-run').click();
          const box = document.querySelector('#launch-error');
          return { text: box.textContent.trim(), hidden: box.hidden };
        })()`);
        const postsAfterBlock = mock.posts;

        /* 2) 选 reviewer + rounds=1，再点运行 */
        const chosen = await evaluate(`(() => {
          const reviewer = document.querySelector('#launch-reviewer');
          const value = [...reviewer.options].map((option) => option.value).find((item) => item);
          reviewer.value = value;
          reviewer.dispatchEvent(new Event('change', { bubbles: true }));
          const rounds = document.querySelector('#launch-rounds');
          rounds.value = '1';
          rounds.dispatchEvent(new Event('input', { bubbles: true }));
          document.querySelector('#launch-run').click();
          return value;
        })()`);

        for (let i = 0; i < 20; i += 1) {
          if (!(await evaluate(`document.querySelector('#launch-run').disabled`))) break;
          await wait(300);
        }

        const shown = await evaluate(`(() => {
          const box = document.querySelector('#launch-jobinfo');
          return {
            hidden: box.hidden,
            text: box.textContent.replace(/\\s+/g, ' ').trim(),
            gates: document.querySelectorAll('#launch-gates .gate-line[data-state="pass"]').length
          };
        })()`);
        const body = mock.protoBody || {};
        mock.health = false;

        const ok =
          !blocked.hidden &&
          blocked.text.includes("复核") &&
          postsAfterBlock === 0 &&
          body.backend === "protocol" &&
          body.protocol === "2p.single" &&
          body.rounds === 1 &&
          body.reviewer === chosen &&
          !shown.hidden &&
          shown.text.includes("协议") &&
          shown.text.includes("2p.single") &&
          shown.text.includes("座位") &&
          shown.text.includes(chosen) &&
          shown.gates === 4;
        return ok
          ? [true, `拦截生效；座位 ${body.reviewer}`]
          : [false, JSON.stringify({ blocked, postsAfterBlock, body, shown })];
      }],

      ["预算超限转朱砂", async () => {
        await navigate(base + "__fixture?case=over-budget");
        const runId = await evaluate(`(() => window.__DBW_DATA__.__fixture.run_id)()`);
        await navigate(`${base}__fixture?case=over-budget#/runs/${runId}`);
        const value = await evaluate(`(() => ({
          meters: document.querySelectorAll('.meter').length,
          over: document.querySelectorAll('.meter.is-over').length
        }))()`);
        return value.meters === 2 && value.over === 2
          ? [true, "2 条超限"]
          : [false, JSON.stringify(value)];
      }],

      ["缺失补丁文件不崩", async () => {
        await navigate(base + "__fixture?case=missing-patch");
        const runId = await evaluate(`(() => window.__DBW_DATA__.__fixture.run_id)()`);
        await navigate(`${base}__fixture?case=missing-patch#/runs/${runId}`);
        const value = await evaluate(`(() => ({
          note: document.querySelector('.patch-missing') ? document.querySelector('.patch-missing').textContent.trim() : null,
          heading: document.querySelector('h2') ? document.querySelector('h2').textContent.trim() : null
        }))()`);
        return Boolean(value.note) && value.note.includes("runs/patches/")
          ? [true, value.note.slice(0, 48)]
          : [false, JSON.stringify(value)];
      }],

      ["打印媒体", async () => {
        await client.send("Emulation.setEmulatedMedia", { media: "print" });
        const hidden = await evaluate(`(() => {
          const topbar = document.querySelector('.topbar');
          return topbar ? getComputedStyle(topbar).display === 'none' : false;
        })()`);
        await client.send("Emulation.setEmulatedMedia", { media: "" });
        return hidden ? [true, "顶栏隐藏"] : [false, "打印时顶栏仍在"];
      }]
    ];

    for (const [name, run] of cases) {
      if (only && !name.includes(only)) continue;
      try {
        const [ok, detail] = await run();
        record(name, ok, detail);
      } catch (error) {
        record(name, false, String(error.message || error));
      }
    }

    if (client.exceptions.length) {
      record("无未捕获异常", false, client.exceptions.join(" | "));
    } else {
      record("无未捕获异常", true, "0 条");
    }
  } finally {
    await cleanup();
  }

  const failed = results.filter((item) => !item.ok);
  console.log(`\n${results.length - failed.length}/${results.length} 通过`);
  process.exit(failed.length ? 1 : 0);
}

main().catch(async (error) => {
  console.error("check 崩了：", error);
  process.exit(1);
});
