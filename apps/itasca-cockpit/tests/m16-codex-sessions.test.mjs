import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

import { buildTraceTimeline, finalizeTraceTimelineResult } from "../bin/trace-timeline.mjs";
import { scanCodexRoots, findLatestCodexStateDb } from "../bin/codex-sessions.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(__dirname, "..");
const SERVER_PATH = path.join(PLUGIN_ROOT, "bin", "server.mjs");
const PULSE_SRC = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "pulse.ts"), "utf8");

function createCodexDb(dbPath, rows, opts = {}) {
  const db = new DatabaseSync(dbPath);
  db.exec(`
    CREATE TABLE threads (
      id TEXT PRIMARY KEY,
      rollout_path TEXT NOT NULL,
      created_at INTEGER NOT NULL,
      updated_at INTEGER NOT NULL,
      source TEXT NOT NULL,
      model_provider TEXT NOT NULL DEFAULT 'openai',
      cwd TEXT NOT NULL DEFAULT '/',
      title TEXT NOT NULL DEFAULT '',
      sandbox_policy TEXT NOT NULL DEFAULT '{}',
      approval_mode TEXT NOT NULL DEFAULT 'on-request',
      tokens_used INTEGER NOT NULL DEFAULT 0,
      has_user_event INTEGER NOT NULL DEFAULT 1,
      archived INTEGER NOT NULL DEFAULT 0,
      agent_nickname TEXT,
      agent_role TEXT,
      model TEXT,
      reasoning_effort TEXT,
      created_at_ms INTEGER,
      updated_at_ms INTEGER
    );
  `);
  const ins = db.prepare(
    "INSERT INTO threads (id, rollout_path, created_at, updated_at, source, cwd, title, tokens_used, archived, agent_nickname, agent_role, model, reasoning_effort, created_at_ms, updated_at_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
  );
  for (const r of rows) {
    const cMs = r.created_at_ms ?? r.created_at * 1000;
    const uMs = r.updated_at_ms ?? r.updated_at * 1000;
    ins.run(
      r.id,
      r.rollout_path || "",
      r.created_at,
      r.updated_at,
      r.source,
      r.cwd || "/Users/l/Documents/Research-Hub",
      r.title || "",
      r.tokens_used || 0,
      r.archived || 0,
      r.agent_nickname || null,
      r.agent_role || null,
      r.model || "gpt-6.2-astra",
      r.reasoning_effort || "xhigh",
      cMs,
      uMs,
    );
  }
  db.close();
  if (opts.walNoShm) {
    fs.writeFileSync(`${dbPath}-wal`, Buffer.from("stale-wal-bytes"));
    try { fs.unlinkSync(`${dbPath}-shm`); } catch {}
  }
}

async function callMcp(envExtra, fn) {
  const child = spawn(process.execPath, [SERVER_PATH], {
    env: { ...process.env, ...envExtra },
    stdio: ["pipe", "pipe", "pipe"],
  });
  let buf = "";
  const pending = new Map();
  child.stdout.on("data", (chunk) => {
    buf += chunk.toString("utf8");
    const lines = buf.split("\n");
    buf = lines.pop() || "";
    for (const ln of lines) {
      if (!ln.trim()) continue;
      try {
        const msg = JSON.parse(ln);
        if (msg.id !== undefined && pending.has(msg.id)) {
          pending.get(msg.id)(msg);
          pending.delete(msg.id);
        }
      } catch {}
    }
  });
  let nextId = 1;
  const rpc = (method, params) =>
    new Promise((resolve, reject) => {
      const id = nextId++;
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error(`RPC timeout: ${method}`));
      }, 8000);
      pending.set(id, (msg) => {
        clearTimeout(timer);
        resolve(msg);
      });
      child.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", id, method, params })}\n`);
    });
  try {
    await rpc("initialize", {
      protocolVersion: "2024-11-05",
      capabilities: {},
      clientInfo: { name: "m16-test", version: "1.0.0" },
    });
    child.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized", params: {} })}\n`);
    return await fn(rpc);
  } finally {
    try { child.kill("SIGTERM"); } catch {}
  }
}

test("M16-1: Missing DB, corrupt DB, and WAL-without-SHM silently degrade to empty roots without creating -shm", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "m16-degrade-"));
  try {
    assert.deepEqual(scanCodexRoots({ codexDir: path.join(tmp, "missing"), DatabaseSyncCtor: DatabaseSync }), { roots: [], activeCount: 0 });
    assert.deepEqual(scanCodexRoots({ codexDir: tmp, DatabaseSyncCtor: DatabaseSync }), { roots: [], activeCount: 0 });

    const walDb = path.join(tmp, "state_5.sqlite");
    const nowSec = Math.floor(Date.now() / 1000);
    createCodexDb(walDb, [{ id: "01a22a25-2f0d-7773-88ff-473c25d0b49b", created_at: nowSec - 20, updated_at: nowSec - 5, source: "vscode", title: "Live" }], { walNoShm: true });
    const resWal = scanCodexRoots({ codexDir: tmp, DatabaseSyncCtor: DatabaseSync });
    assert.deepEqual(resWal, { roots: [], activeCount: 0 });
    assert.equal(fs.existsSync(`${walDb}-shm`), false, "Must NEVER create -shm when reading WAL DB");

    fs.unlinkSync(`${walDb}-wal`);
    fs.writeFileSync(walDb, "not-a-sqlite-file");
    assert.deepEqual(scanCodexRoots({ codexDir: tmp, DatabaseSyncCtor: DatabaseSync }), { roots: [], activeCount: 0 });
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("M16-2: Dynamic latest state_N.sqlite selection, source filtering (vscode/cli/tui vs exec), and subagent tree", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "m16-filter-"));
  try {
    const nowSec = Math.floor(Date.now() / 1000);
    const rMain = "11111111-1111-7111-8111-111111111111";
    const rSub = "22222222-2222-7222-8222-222222222222";
    const rCli = "33333333-3333-7333-8333-333333333333";
    const rExecNoise = "44444444-4444-7444-8444-444444444444";
    const rExecOldLock = "55555555-5555-7555-8555-555555555555";
    const rExecFreshLock = "66666666-6666-7666-8666-666666666666";
    const rArchived = "77777777-7777-7777-8777-777777777777";

    createCodexDb(path.join(tmp, "state_4.sqlite"), [
      { id: "99999999-9999-7999-8999-999999999999", created_at: nowSec - 10, updated_at: nowSec - 5, source: "vscode", title: "Old DB ignored" },
    ]);

    const mainRollout = path.join(tmp, "main.jsonl");
    const tsStart = new Date((nowSec - 30) * 1000).toISOString();
    const tsMid = new Date((nowSec - 10) * 1000).toISOString();
    fs.writeFileSync(
      mainRollout,
      [
        JSON.stringify({ timestamp: tsStart, type: "event_msg", payload: { type: "task_started", started_at: nowSec - 30, turn_id: "t1" } }),
        JSON.stringify({ timestamp: tsStart, type: "turn_context", payload: { model: "gpt-6.2-astra", collaboration_mode: { settings: { reasoning_effort: "xhigh" } } } }),
        JSON.stringify({ timestamp: tsMid, type: "event_msg", payload: { type: "item_completed", started_at_ms: (nowSec - 12) * 1000, completed_at_ms: (nowSec - 10) * 1000, item: { type: "McpToolCall", id: "m1", server: "codex_app", tool: "update_running_summary", arguments: { labels: ["正在装配 CMP_V03a_Zhu2025_CodexBench 算例", "已装配 CMP_V03a"] } } } }),
      ].join("\n") + "\n",
    );

    createCodexDb(path.join(tmp, "state_5.sqlite"), [
      { id: rMain, rollout_path: mainRollout, created_at: nowSec - 30, updated_at: nowSec - 5, source: "vscode", title: "# Files pasted by the user:\nCMP_V03a_Zhu2025_CodexBench" },
      { id: rSub, created_at: nowSec - 20, updated_at: nowSec - 4, source: JSON.stringify({ subagent: { thread_spawn: { parent_thread_id: rMain, depth: 1, agent_path: "/root/sim_verifier", agent_nickname: "Dalton" } } }), model: "gpt-6.1-sol", reasoning_effort: "low" },
      { id: rCli, created_at: nowSec - 100, updated_at: nowSec - 90, source: "cli", title: "CLI 会话" },
      { id: rExecNoise, created_at: nowSec - 20, updated_at: nowSec - 10, source: "exec", title: "请以只读红队审计员身份审查图4-7" },
      { id: rExecOldLock, created_at: nowSec - 8000, updated_at: nowSec - 7500, source: "exec", title: "CMP_V03a_Zhu2025_CodexBench old exec" },
      { id: rExecFreshLock, created_at: nowSec - 600, updated_at: nowSec - 500, source: "exec", title: "CMP_V03a_Zhu2025_CodexBench fresh exec" },
      { id: rArchived, created_at: nowSec - 10, updated_at: nowSec - 5, source: "vscode", title: "Archived session", archived: 1 },
    ]);

    assert.equal(path.basename(findLatestCodexStateDb(tmp)), "state_5.sqlite");
    const scan = scanCodexRoots({
      codexDir: tmp,
      DatabaseSyncCtor: DatabaseSync,
      lockScope: "cases/CMP_V03a_Zhu2025_CodexBench",
      nowMs: nowSec * 1000,
    });
    const ids = scan.roots.map((r) => r.id);
    assert.ok(ids.includes(`codex:${rMain}`), "vscode main root must be present");
    assert.ok(ids.includes(`codex:${rCli}`), "cli root must be present");
    assert.ok(ids.includes(`codex:${rExecFreshLock}`), "fresh lock-matched exec must be present");
    assert.ok(!ids.includes(`codex:${rExecNoise}`), "non-lock redteam exec must be filtered out");
    assert.ok(!ids.includes(`codex:${rExecOldLock}`), ">2h exec must be filtered out");
    assert.ok(!ids.includes(`codex:${rArchived}`), "archived thread must be filtered out");
    assert.ok(!ids.includes(`codex:${rSub}`), "subagent must attach under parent, not top-level");

    const mainRoot = scan.roots.find((r) => r.id === `codex:${rMain}`);
    assert.equal(mainRoot.engine, "codex");
    assert.equal(mainRoot.state, "running");
    assert.equal(mainRoot.matches_lock, true);
    assert.equal(mainRoot.subagents.length, 1);
    assert.equal(mainRoot.subagents[0].id, `codex:${rSub}`);
    assert.equal(mainRoot.steps[0].status, "in_progress");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("M16-3 & M16-4: 64 KB tail reader, >400 key events cap, and isomorphic buildTraceTimeline + remote_spans alignment", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "m16-timeline-"));
  try {
    const nowSec = Math.floor(Date.now() / 1000);
    const baseMs = (nowSec - 600) * 1000;
    const rMain = "aaaaaaaa-1111-7111-8111-aaaaaaaaaaaa";
    const rollout = path.join(tmp, "huge.jsonl");
    const lines = [
      JSON.stringify({ timestamp: new Date(baseMs).toISOString(), type: "event_msg", payload: { type: "task_started", started_at: Math.floor(baseMs / 1000), turn_id: "t1" } }),
      JSON.stringify({ timestamp: new Date(baseMs + 100).toISOString(), type: "turn_context", payload: { model: "gpt-6.2-astra", collaboration_mode: { settings: { reasoning_effort: "xhigh" } } } }),
    ];
    for (let i = 0; i < 450; i++) {
      const ts = new Date(baseMs + 1000 + i * 500).toISOString();
      lines.push(JSON.stringify({
        timestamp: ts,
        type: "event_msg",
        payload: {
          type: "item_completed",
          started_at_ms: baseMs + 1000 + i * 500,
          completed_at_ms: baseMs + 1200 + i * 500,
          item: { type: "CommandExecution", id: `cmd_${i}`, command: ["/bin/zsh", "-lc", `python3 step_${i}.py ${"x".repeat(180)}`] },
        },
      }));
    }
    const endMs = baseMs + 450 * 500 + 2000;
    lines.push(JSON.stringify({
      timestamp: new Date(endMs).toISOString(),
      type: "event_msg",
      payload: {
        type: "token_count",
        info: { total_token_usage: { input_tokens: 12000, cached_input_tokens: 4000, output_tokens: 900, reasoning_output_tokens: 300, total_tokens: 13200 } },
      },
    }));
    lines.push(JSON.stringify({
      timestamp: new Date(endMs + 100).toISOString(),
      type: "event_msg",
      payload: { type: "task_complete", turn_id: "t1", last_agent_message: "CMP_V03a_Zhu2025_CodexBench done" },
    }));
    fs.writeFileSync(rollout, lines.join("\n") + "\n");
    assert.ok(fs.statSync(rollout).size > 96 * 1024, "Test rollout must exceed 64 KB");

    createCodexDb(path.join(tmp, "state_5.sqlite"), [
      { id: rMain, rollout_path: rollout, created_at: nowSec - 600, updated_at: nowSec - 5, source: "vscode", title: "CMP_V03a_Zhu2025_CodexBench" },
    ]);

    const t0 = performance.now();
    const scan1 = scanCodexRoots({ codexDir: tmp, DatabaseSyncCtor: DatabaseSync, lockScope: "cases/CMP_V03a_Zhu2025_CodexBench", nowMs: nowSec * 1000 });
    const scan2 = scanCodexRoots({ codexDir: tmp, DatabaseSyncCtor: DatabaseSync, lockScope: "cases/CMP_V03a_Zhu2025_CodexBench", nowMs: nowSec * 1000 });
    const dtMs = performance.now() - t0;
    assert.equal(scan1.roots[0].state, "idle", "Completed rollout must transition to idle");
    assert.equal(scan2.roots.length, 1);
    assert.ok(dtMs < 150, `Tail scan + cached pass unexpectedly slow: ${dtMs.toFixed(1)}ms`);

    const tl = buildTraceTimeline({
      agyDataDir: path.join(tmp, "no-agy"),
      codexDataDir: tmp,
      DatabaseSyncCtor: DatabaseSync,
      rootId: `codex:${rMain}`,
      caseId: "CMP_V03a_Zhu2025_CodexBench",
      clockOffsetMs: 120,
      remoteSpans: [
        { span_id: "win_1", case_id: "CMP_V03a_Zhu2025_CodexBench", phase: "loading_solve", status: "SUCCEEDED", duration_ms: 3000, start_epoch_ms: baseMs + 5000, end_epoch_ms: baseMs + 8000 },
      ],
      lineageEvents: [
        { event_id: "ev_1", event_type: "TRIAL_SUBMITTED", ts_ms: baseMs + 4000, payload: {} },
      ],
    });
    assert.equal(tl.ok, true);
    assert.equal(tl.root_id, `codex:${rMain}`);
    assert.equal(tl.lanes.length, 1);
    assert.equal(tl.lanes[0].engine, "codex");
    assert.ok(tl.lanes[0].spans.length <= 120, "Lane spans must be capped <= 120");
    assert.ok(tl.lanes[0].turns.length >= 1, "Must synthesize/parse turns");
    assert.ok(tl.lanes[0].narrative_groups.length > 0, "Must build narrative_groups");
    assert.equal(tl.remote_spans.length, 1, "Remote Win spans must align onto Codex timeline");
    assert.equal(tl.lineage_markers.length, 1, "Lineage markers must align onto Codex timeline");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("M16-5 & M16-6: MCP server routes codex: root_id & pulse.ts marks [Codex] and GPT/Codex pill tones", async () => {
  const tmpAgy = fs.mkdtempSync(path.join(os.tmpdir(), "m16-agy-"));
  const tmpCodex = fs.mkdtempSync(path.join(os.tmpdir(), "m16-codex-"));
  try {
    const nowSec = Math.floor(Date.now() / 1000);
    const rCodex = "bbbbbbbb-2222-7222-8222-bbbbbbbbbbbb";
    const rollout = path.join(tmpCodex, "c.jsonl");
    fs.writeFileSync(
      rollout,
      JSON.stringify({ timestamp: new Date((nowSec - 10) * 1000).toISOString(), type: "event_msg", payload: { type: "task_started", started_at: nowSec - 10, turn_id: "t1" } }) + "\n",
    );
    createCodexDb(path.join(tmpCodex, "state_5.sqlite"), [
      { id: rCodex, rollout_path: rollout, created_at: nowSec - 10, updated_at: nowSec - 2, source: "vscode", title: "图 4-7 论文图件生成" },
    ]);

    await callMcp(
      {
        ITASCA_AGY_DIR: tmpAgy,
        ITASCA_CODEX_DIR: tmpCodex,
        ITASCA_SIM_SSH: "nobody@127.0.0.1",
        ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_m16_key",
        ITASCA_SSH_MUX: "0",
        ITASCA_V2_HEALTH_DISABLE: "1",
      },
      async (rpc) => {
        const hostRes = await rpc("tools/call", { name: "cockpit_host_status", arguments: {} });
        const agents = hostRes.result?.structuredContent?.agents;
        assert.ok(agents?.roots?.some((r) => r.id === `codex:${rCodex}` && r.engine === "codex"), "host_status must expose codex root");

        const tlRes = await rpc("tools/call", { name: "cockpit_trace_timeline", arguments: { root_id: `codex:${rCodex}` } });
        assert.equal(tlRes.result?.structuredContent?.ok, true);
        assert.equal(tlRes.result?.structuredContent?.root_id, `codex:${rCodex}`);

        const badRes = await rpc("tools/call", { name: "cockpit_trace_timeline", arguments: { root_id: "codex:not-a-uuid" } });
        assert.equal(badRes.result?.isError, true, "Malformed codex root_id must be rejected");
      },
    );

    assert.match(PULSE_SRC, /\[Codex\]/, "pulse.ts dropdown must label Codex sessions with [Codex]");
    assert.match(PULSE_SRC, /gpt.*codex|codex.*gpt/i, "pulse.ts must color gpt-/codex models");
  } finally {
    fs.rmSync(tmpAgy, { recursive: true, force: true });
    fs.rmSync(tmpCodex, { recursive: true, force: true });
  }
});

test("M16-7 (Red-team regression): cleanly-closed WAL zero side-files, 450+ exec non-crowding, 220KiB slice(-0) fix, and disabled codexDir ok:false", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "m16-rt-"));
  try {
    const nowSec = Math.floor(Date.now() / 1000);
    const dbPath = path.join(tmp, "state_5.sqlite");
    const db = new DatabaseSync(dbPath);
    db.exec(`
      PRAGMA journal_mode=WAL;
      CREATE TABLE threads (
        id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
        source TEXT NOT NULL, cwd TEXT NOT NULL DEFAULT '/', title TEXT NOT NULL DEFAULT '',
        tokens_used INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0,
        model TEXT, reasoning_effort TEXT, created_at_ms INTEGER, updated_at_ms INTEGER
      );
    `);
    const ins = db.prepare("INSERT INTO threads (id, rollout_path, created_at, updated_at, source, title, model, reasoning_effort, created_at_ms, updated_at_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)");
    const mainId = "cccccccc-3333-7333-8333-cccccccccccc";
    ins.run(mainId, "", nowSec - 1000, nowSec - 900, "vscode", "Main vscode session", "gpt-6.2-astra", "xhigh", (nowSec - 1000) * 1000, (nowSec - 900) * 1000);
    for (let i = 0; i < 450; i++) {
      const hx = i.toString(16).padStart(4, "0");
      ins.run(`dddd${hx}-4444-7444-8444-dddddddddddd`, path.join(tmp, `missing_${i}.jsonl`), nowSec - 10 - i, nowSec - 5 - i, "exec", `Redteam exec ${i}`, "gpt-6.1-sol", "low", (nowSec - 10 - i) * 1000, (nowSec - 5 - i) * 1000);
    }
    db.close();
    assert.deepEqual(fs.readdirSync(tmp), ["state_5.sqlite"], "Cleanly closed WAL DB should have no -wal/-shm");

    const scan = scanCodexRoots({ codexDir: tmp, DatabaseSyncCtor: DatabaseSync, lockScope: "", nowMs: nowSec * 1000 });
    assert.deepEqual(fs.readdirSync(tmp), ["state_5.sqlite"], "Read-only scan must NEVER create -wal or -shm on cleanly-closed WAL DB");
    assert.equal(scan.roots.length, 1);
    assert.equal(scan.roots[0].id, `codex:${mainId}`, "450 newer exec rows must not crowd out vscode root");

    const dis = buildTraceTimeline({ agyDataDir: tmp, codexDataDir: "", DatabaseSyncCtor: DatabaseSync, rootId: `codex:${mainId}` });
    assert.equal(dis.ok, false, "Disabled codexDataDir must return ok:false for explicit codex root");

    const lanes = Array.from({ length: 400 }, (_, i) => ({
      id: String(i),
      title: "lane",
      model_switches: 0,
      turns: [{ start_ts_ms: 1, end_ts_ms: 10 }],
      spans: Array.from({ length: 8 }, () => ({ start_ts_ms: 1, end_ts_ms: 10, summary: "a".repeat(72), model: "gpt-6", duration_ms: 9 })),
      narrative_groups: [],
    }));
    const trimmed = finalizeTraceTimelineResult({ orderedNodes: lanes });
    const bytes = Buffer.byteLength(JSON.stringify(trimmed), "utf8");
    assert.ok(bytes <= 220 * 1024, `Expected <= 225280 B after trimWith, got ${bytes} B`);
    assert.equal(trimmed.lanes[0].spans.length, 0);
    assert.equal(trimmed.lanes[0].turns.length, 0);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("M16-8 (Chained Coupling): running & <=30m recent sessions outrank >2h stale idle sim roots and cap at <=12 within 11KB", async () => {
  const tmpAgy = fs.mkdtempSync(path.join(os.tmpdir(), "m16-rank-agy-"));
  const tmpCodex = fs.mkdtempSync(path.join(os.tmpdir(), "m16-rank-codex-"));
  try {
    const nowSec = Math.floor(Date.now() / 1000);
    const convDir = path.join(tmpAgy, "conversations");
    const annDir = path.join(tmpAgy, "annotations");
    fs.mkdirSync(convDir, { recursive: true });
    fs.mkdirSync(annDir, { recursive: true });

    const pbVarint = (n) => {
      let v = BigInt(n);
      const out = [];
      while (v >= 0x80n) { out.push(Number((v & 0x7fn) | 0x80n)); v >>= 7n; }
      out.push(Number(v));
      return Buffer.from(out);
    };
    const pbVarField = (f, n) => Buffer.concat([pbVarint((f << 3) | 0), pbVarint(n)]);
    const pbBytes = (f, buf) => Buffer.concat([pbVarint((f << 3) | 2), pbVarint(buf.length), buf]);
    const pbStr = (f, s) => pbBytes(f, Buffer.from(String(s), "utf8"));
    const makeMeta = (sec) => Buffer.concat([pbBytes(1, pbVarField(1, sec)), pbBytes(8, pbVarField(1, sec + 1))]);
    const makeCall = (cid, tool, args) => Buffer.concat([pbStr(1, cid), pbStr(2, tool), pbStr(3, JSON.stringify(args))]);
    const mkConv = (id, title, tsSec, focusTxt, status = 3) => {
      const p = path.join(convDir, `${id}.db`);
      const db = new DatabaseSync(p);
      db.exec("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB); CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB, step_payload BLOB);");
      db.prepare("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)").run(pbStr(3, id));
      db.prepare("INSERT INTO steps VALUES (0, 132, ?, ?, ?)").run(status, makeMeta(tsSec), makeCall("call_1001", "update_focus", { focus: focusTxt }));
      db.close();
      fs.writeFileSync(path.join(annDir, `${id}.pbtxt`), `title:"${title}"`);
    };

    // 5 stale (10h old) idle sim sessions with case_hints
    for (let i = 0; i < 5; i++) {
      mkConv(`eeee000${i}-0000-4000-8000-00000000000${i}`, `Stale Sim V0${i}`, nowSec - 10 * 3600 - i * 60, `V0${i}_Old_Case done`, 3);
    }
    // 1 fresh (5s old) idle non-sim AGY session (simulating between-step gap) + 1 running AGY session
    const hotIdleId = "ffff0001-0000-4000-8000-000000000001";
    const runningId = "ffff0002-0000-4000-8000-000000000002";
    mkConv(hotIdleId, "Codex接入效果分析", nowSec - 5, "Checking cockpit timeline", 3);
    mkConv(runningId, "Codex会话接入与时间轴同构", nowSec - 2, "Running live verification", 8);

    // 1 Codex root with separator noise in title
    const codexId = "11112222-3333-7333-8333-444455556666";
    createCodexDb(path.join(tmpCodex, "state_5.sqlite"), [
      { id: codexId, created_at: nowSec - 30, updated_at: nowSec - 3, source: "vscode", title: '## "【Itasca-GeoLab v2 基准测试 · CMP_V03a_Zhu2025】 ==================…": /tmp/pasted.txt' },
    ]);

    await callMcp(
      {
        ITASCA_AGY_DIR: tmpAgy,
        ITASCA_CODEX_DIR: tmpCodex,
        ITASCA_SIM_SSH: "nobody@127.0.0.1",
        ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_m16_rank_key",
        ITASCA_SSH_MUX: "0",
        ITASCA_V2_HEALTH_DISABLE: "1",
      },
      async (rpc) => {
        const res = await rpc("tools/call", { name: "cockpit_host_status", arguments: {} });
        const agents = res.result?.structuredContent?.agents;
        const ids = agents.roots.map((r) => r.id);
        assert.ok(ids.includes(runningId), "Running AGY root must be included");
        assert.ok(ids.includes(hotIdleId), "Hot <=30m AGY session must not be evicted by 10h-old stale sim roots");
        assert.ok(ids.includes(`codex:${codexId}`), "Codex root must be included");
        assert.ok(ids.indexOf(hotIdleId) < ids.indexOf("eeee0000-0000-4000-8000-000000000000"), "Hot recent session must outrank 10h-old stale sim session");
        const codexRoot = agents.roots.find((r) => r.id === `codex:${codexId}`);
        assert.ok(!codexRoot.title.includes("==="), `Codex title separator noise not stripped: ${codexRoot.title}`);
        assert.ok(agents.roots.length <= 12);
        assert.ok(Buffer.byteLength(JSON.stringify(agents), "utf8") <= 11000);
      },
    );
  } finally {
    fs.rmSync(tmpAgy, { recursive: true, force: true });
    fs.rmSync(tmpCodex, { recursive: true, force: true });
  }
});
