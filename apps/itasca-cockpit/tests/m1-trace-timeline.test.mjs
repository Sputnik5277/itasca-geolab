import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(__dirname, "..");

const pbVarint = (n) => {
  let v = BigInt(n);
  const out = [];
  while (v >= 0x80n) {
    out.push(Number((v & 0x7fn) | 0x80n));
    v >>= 7n;
  }
  out.push(Number(v));
  return Buffer.from(out);
};
const pbVarField = (fnum, n) => Buffer.concat([pbVarint((fnum << 3) | 0), pbVarint(n)]);
const pbStr = (fnum, s) => {
  const b = Buffer.from(String(s), "utf8");
  return Buffer.concat([pbVarint((fnum << 3) | 2), pbVarint(b.length), b]);
};
const pbBytes = (fnum, buf) => Buffer.concat([pbVarint((fnum << 3) | 2), pbVarint(buf.length), buf]);

const makeTmb = ({ initId, parentId, rootId, typeName, role, modelOpt }) => {
  const parts = [];
  if (initId) parts.push(pbStr(3, initId));
  if (parentId) parts.push(pbStr(5, parentId));
  if (rootId) parts.push(pbStr(6, rootId));
  if (typeName && role) {
    const sub = [pbStr(1, typeName), pbStr(2, role)];
    if (modelOpt) sub.push(pbStr(12, modelOpt));
    parts.push(pbBytes(8, Buffer.concat(sub)));
  }
  parts.push(pbStr(18, "outside-of-project"));
  return Buffer.concat(parts);
};

const makeToolPayload = (callId, toolName, argsObj) =>
  Buffer.concat([pbStr(1, callId), pbStr(2, toolName), pbStr(3, JSON.stringify(argsObj))]);

const makeProtoTs = (sec, nanos = 0) =>
  Buffer.concat([pbVarField(1, sec), ...(nanos ? [pbVarField(2, nanos)] : [])]);

const makeStepMeta = (startSec, endSec, startNanos = 0, endNanos = 0) =>
  Buffer.concat([
    pbBytes(1, makeProtoTs(startSec, startNanos)),
    pbBytes(8, makeProtoTs(endSec, endNanos)),
  ]);

const makeDurationMsg = (sec, nanos) => {
  const parts = [];
  if (sec > 0) parts.push(pbVarField(1, sec));
  if (nanos > 0) parts.push(pbVarField(2, nanos));
  return Buffer.concat(parts);
};

const makeGenMetaWrapper = ({
  modelLabel,
  modelSlug = "",
  lastStepIndex,
  useVarintLastStep = false,
  ttftSec = 0,
  ttftNanos = 0,
  streamSec = 0,
  streamNanos = 0,
  tokens = {},
  hugeBlobBytes = 0,
}) => {
  const inner = [];
  if (modelLabel) inner.push(pbStr(21, modelLabel));
  if (modelSlug) inner.push(pbStr(19, modelSlug));
  if (lastStepIndex !== undefined) {
    if (useVarintLastStep) {
      inner.push(pbVarField(20, lastStepIndex));
    } else {
      inner.push(pbBytes(20, Buffer.concat([pbStr(1, "last_step_index"), pbStr(2, String(lastStepIndex))])));
    }
  }
  inner.push(pbBytes(11, makeDurationMsg(ttftSec, ttftNanos)));
  inner.push(pbBytes(12, makeDurationMsg(streamSec, streamNanos)));
  const tokParts = [];
  if (tokens.input_uncached != null) tokParts.push(pbVarField(2, tokens.input_uncached));
  if (tokens.total_out != null) tokParts.push(pbVarField(3, tokens.total_out));
  if (tokens.input_cached != null) tokParts.push(pbVarField(5, tokens.input_cached));
  if (tokens.output != null) tokParts.push(pbVarField(9, tokens.output));
  if (tokens.thinking != null) tokParts.push(pbVarField(10, tokens.thinking));
  inner.push(pbBytes(4, Buffer.concat(tokParts)));

  const top = [pbBytes(1, Buffer.concat(inner))];
  if (hugeBlobBytes > 0) {
    top.push(pbBytes(8, Buffer.alloc(hugeBlobBytes, 0x41)));
  }
  return Buffer.concat(top);
};

function createTestConvDb(convDir, cid, tmbBuf, rows, genRows = null, opts = {}) {
  const dbP = path.join(convDir, `${cid}.db`);
  const db = new DatabaseSync(dbP);
  let schema = "CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB); CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB, step_payload BLOB);";
  if (genRows !== null) {
    schema += " CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB, size INTEGER NOT NULL DEFAULT 0);";
  }
  db.exec(schema);
  db.prepare("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)").run(tmbBuf);
  const insStep = db.prepare("INSERT INTO steps VALUES (?, ?, ?, ?, ?)");
  for (const r of rows) insStep.run(r.idx, r.type, r.status, r.meta, r.pay);
  if (genRows !== null) {
    const insGen = db.prepare("INSERT INTO gen_metadata VALUES (?, ?, ?)");
    for (const g of genRows) insGen.run(g.idx, g.data, g.data.length);
  }
  db.close();
  if (opts.walNoShm) {
    fs.writeFileSync(`${dbP}-wal`, Buffer.from("stale-wal-bytes"));
    try {
      fs.unlinkSync(`${dbP}-shm`);
    } catch {}
  }
}

async function callMcp(envExtra, fn) {
  const child = spawn(process.execPath, [path.join(PLUGIN_ROOT, "bin", "server.mjs")], {
    stdio: ["pipe", "pipe", "pipe"],
    env: { ...process.env, ...envExtra },
  });
  let buf = "";
  let nextId = 1;
  const pending = new Map();
  child.stdout.on("data", (d) => {
    buf += d.toString("utf8");
    const lines = buf.split("\n");
    buf = lines.pop() || "";
    for (const ln of lines) {
      const s = ln.trim();
      if (!s) continue;
      try {
        const msg = JSON.parse(s);
        if (msg.id != null && pending.has(msg.id)) {
          pending.get(msg.id)(msg);
          pending.delete(msg.id);
        }
      } catch {}
    }
  });
  const rpc = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = nextId++;
      const t = setTimeout(() => {
        pending.delete(id);
        reject(new Error(`RPC timeout: ${method}`));
      }, 10000);
      pending.set(id, (msg) => {
        clearTimeout(t);
        resolve(msg);
      });
      child.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
    });
  try {
    await rpc("initialize", { protocolVersion: "2024-11-05", capabilities: {}, clientInfo: { name: "m1-test", version: "1.0" } });
    child.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");
    return await fn(rpc);
  } finally {
    try {
      child.kill("SIGTERM");
    } catch {}
  }
}

test("M1-1: Dual-model switching in single conversation + f=11+f=12 + token breakdown", async () => {
  const mod = await import("../bin/trace-timeline.mjs");
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "m1-dual-"));
  try {
    const convDir = path.join(tmpDir, "conversations");
    fs.mkdirSync(convDir, { recursive: true });
    const rootId = "11111111-1111-4111-8111-111111111111";
    const nowSec = Math.floor(Date.now() / 1000);

    createTestConvDb(
      convDir,
      rootId,
      makeTmb({ initId: rootId, rootId }),
      [
        { idx: 0, type: 15, status: 3, meta: makeStepMeta(nowSec - 120, nowSec - 115), pay: Buffer.alloc(0) },
        { idx: 1, type: 132, status: 3, meta: makeStepMeta(nowSec - 115, nowSec - 110), pay: makeToolPayload("call_t0", "update_focus", { focus: "Phase A Neon" }) },
        { idx: 2, type: 15, status: 3, meta: makeStepMeta(nowSec - 105, nowSec - 100), pay: Buffer.alloc(0) },
        { idx: 3, type: 132, status: 3, meta: makeStepMeta(nowSec - 100, nowSec - 95), pay: makeToolPayload("call_t1", "run_command", { toolSummary: "Phase B Hydrogen" }) },
      ],
      [
        {
          idx: 0,
          data: makeGenMetaWrapper({
            modelLabel: "Gemini 4 Neon (High)",
            modelSlug: "gemini-4-neon",
            lastStepIndex: 1,
            ttftSec: 2,
            ttftNanos: 500_000_000,
            streamSec: 0,
            streamNanos: 400_000_000,
            tokens: { input_uncached: 1200, input_cached: 50000, output: 80, thinking: 220, total_out: 300 },
            hugeBlobBytes: 12000,
          }),
        },
        {
          idx: 1,
          data: makeGenMetaWrapper({
            modelLabel: "Gemini 4 Hydrogen (High)",
            modelSlug: "gemini-4-hydrogen",
            lastStepIndex: 3,
            useVarintLastStep: true,
            ttftSec: 1,
            ttftNanos: 200_000_000,
            streamSec: 1,
            streamNanos: 300_000_000,
            tokens: { input_uncached: 600, input_cached: 80000, output: 50, thinking: 150, total_out: 200 },
          }),
        },
      ],
    );

    const tl = mod.buildTraceTimeline({ agyDataDir: tmpDir, DatabaseSyncCtor: DatabaseSync, rootId });
    assert.equal(tl.ok, true);
    const lane = tl.lanes[0];
    assert.equal(lane.turns.length, 2);
    assert.equal(lane.turns[0].model, "Gemini 4 Neon");
    assert.equal(lane.turns[0].effort, "High");
    assert.equal(lane.turns[0].ttft_s, 2.5);
    assert.equal(lane.turns[0].stream_s, 0.4);
    assert.equal(lane.turns[0].llm_total_s, 2.9);
    assert.equal(lane.turns[0].tokens.total_out, lane.turns[0].tokens.output + lane.turns[0].tokens.thinking);
    assert.equal(lane.turns[1].model, "Gemini 4 Hydrogen");
    assert.equal(lane.turns[1].effort, "High");
    assert.equal(lane.turns[1].llm_total_s, 2.5);
    assert.equal(lane.model_switches, 1);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("M1-2: +2000ms Mac<->Win clock offset computation and remote span calibration", async () => {
  const mod = await import("../bin/trace-timeline.mjs");
  const offset = mod.computeClockOffsetMs(10000, 10020, 12010);
  assert.equal(offset, 2000);
  const calibrated = mod.calibrateRemoteSpans(
    [{ span_id: "sp_1", start_epoch_ms: 22000, end_epoch_ms: 27000, duration_ms: 5000 }],
    offset,
  );
  assert.equal(calibrated[0].calibrated_start_ms, 20000);
  assert.equal(calibrated[0].calibrated_end_ms, 25000);
  assert.equal(calibrated[0].clock_calibrated, true);
});

test("M1-3: Two-level nested subagents preserve hierarchy + schedule Span Link + legacy no-gen_metadata DB safe", async () => {
  const mod = await import("../bin/trace-timeline.mjs");
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "m1-nested-"));
  try {
    const convDir = path.join(tmpDir, "conversations");
    fs.mkdirSync(convDir, { recursive: true });
    const rootId = "11111111-1111-4111-8111-111111111111";
    const sub1Id = "22222222-2222-4222-8222-222222222222";
    const sub2Id = "33333333-3333-4333-8333-333333333333";
    const nowSec = Math.floor(Date.now() / 1000);

    // Also test legacy single-varint timestamp pbBytes(1, pbVarint(sec)) & missing gen_metadata table
    const makeLegacyMetaTs = (sec) => pbBytes(1, pbVarint(sec));

    createTestConvDb(convDir, rootId, makeTmb({ initId: rootId, rootId }), [
      { idx: 0, type: 132, status: 3, meta: makeStepMeta(nowSec - 60, nowSec - 58), pay: makeToolPayload("call_sub1", "invoke_subagent", { TypeName: "self", Role: "Layer1 Analyst", Prompt: "CANARY_SECRET_M1_999" }) },
      { idx: 1, type: 132, status: 2, meta: makeStepMeta(nowSec - 50, nowSec - 49), pay: makeToolPayload("call_sched", "schedule", { CronExpression: "*/5 * * * *", Prompt: "CANARY_SECRET_M1_999" }) },
    ], null);

    createTestConvDb(convDir, sub1Id, makeTmb({ initId: sub1Id, parentId: rootId, rootId, typeName: "self", role: "Layer1 Analyst", modelOpt: "inherit" }), [
      { idx: 0, type: 132, status: 3, meta: makeLegacyMetaTs(nowSec - 55), pay: makeToolPayload("call_sub2", "invoke_subagent", { TypeName: "research", Role: "Layer2 Scanner", Prompt: "CANARY_SECRET_M1_999" }) },
    ], null);

    createTestConvDb(convDir, sub2Id, makeTmb({ initId: sub2Id, parentId: sub1Id, rootId, typeName: "research", role: "Layer2 Scanner", modelOpt: "flash" }), [
      { idx: 0, type: 132, status: 3, meta: makeStepMeta(nowSec - 52, nowSec - 45), pay: makeToolPayload("call_cmd", "run_command", { CommandLine: "echo CANARY_SECRET_M1_999", toolSummary: "Scan repo" }) },
    ], null);

    const tl = mod.buildTraceTimeline({ agyDataDir: tmpDir, DatabaseSyncCtor: DatabaseSync, rootId });
    assert.equal(tl.ok, true);
    assert.equal(tl.tree.id, rootId);
    assert.equal(tl.tree.depth, 0);
    assert.equal(tl.tree.children.length, 1);
    assert.equal(tl.tree.children[0].id, sub1Id);
    assert.equal(tl.tree.children[0].depth, 1);
    assert.equal(tl.tree.children[0].children.length, 1);
    assert.equal(tl.tree.children[0].children[0].id, sub2Id);
    assert.equal(tl.tree.children[0].children[0].depth, 2);
    assert.equal(tl.tree.children[0].children[0].parent_id, sub1Id);

    const l2 = tl.lanes.find((l) => l.id === sub2Id);
    assert.equal(l2?.depth, 2);
    assert.equal(l2?.parent_id, sub1Id);

    const schedLink = tl.span_links.find((lnk) => lnk.kind === "schedule");
    assert.ok(schedLink, "Missing schedule span link");
    assert.equal(schedLink.call_id, "call_sched");

    // M1-5: Canary zero leakage
    assert.equal(JSON.stringify(tl).includes("CANARY_SECRET_M1_999"), false);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("M1-4: WAL-without-SHM is safely skipped without error or leakage", async () => {
  const mod = await import("../bin/trace-timeline.mjs");
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "m1-wal-"));
  try {
    const convDir = path.join(tmpDir, "conversations");
    fs.mkdirSync(convDir, { recursive: true });
    const walBad = "55555555-5555-4555-8555-555555555555";
    const nowSec = Math.floor(Date.now() / 1000);
    createTestConvDb(convDir, walBad, makeTmb({ initId: walBad, rootId: walBad }), [
      { idx: 0, type: 132, status: 2, meta: makeStepMeta(nowSec - 5, nowSec - 1), pay: makeToolPayload("call_w", "update_focus", { focus: "Should be skipped" }) },
    ], null, { walNoShm: true });

    const tl = mod.buildTraceTimeline({ agyDataDir: tmpDir, DatabaseSyncCtor: DatabaseSync });
    assert.equal(tl.ok, true);
    assert.equal(tl.lanes.length, 0);
    assert.ok(tl.skipped_wal_no_shm >= 1);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("M1-6: cockpit_host_status stays <= 11KB for 120 turns + nested subagents while cockpit_trace_timeline serves full trace", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "m1-budget-"));
  try {
    const convDir = path.join(tmpDir, "conversations");
    fs.mkdirSync(convDir, { recursive: true });
    const rootId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
    const sub1Id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
    const sub2Id = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
    const nowSec = Math.floor(Date.now() / 1000);

    const steps = [];
    const gens = [];
    for (let i = 0; i < 120; i++) {
      steps.push({
        idx: i,
        type: 132,
        status: 3,
        meta: makeStepMeta(nowSec - 240 + i * 2, nowSec - 239 + i * 2),
        pay: makeToolPayload(`call_m_${i}`, "run_command", { toolSummary: `Run step ${i}` }),
      });
      gens.push({
        idx: i,
        data: makeGenMetaWrapper({
          modelLabel: i % 2 === 0 ? "Gemini 4 Neon (High)" : "Gemini 4 Hydrogen (High)",
          lastStepIndex: i,
          ttftSec: 1,
          ttftNanos: 100_000_000,
          streamSec: 0,
          streamNanos: 500_000_000,
          tokens: { input_uncached: 500, input_cached: 10000, output: 40, thinking: 60, total_out: 100 },
        }),
      });
    }
    createTestConvDb(convDir, rootId, makeTmb({ initId: rootId, rootId }), steps, gens);
    createTestConvDb(convDir, sub1Id, makeTmb({ initId: sub1Id, parentId: rootId, rootId, typeName: "self", role: "Worker L1" }), [
      { idx: 0, type: 132, status: 3, meta: makeStepMeta(nowSec - 10, nowSec - 5), pay: makeToolPayload("call_s1", "update_focus", { focus: "Sub1 work" }) },
    ], null);
    createTestConvDb(convDir, sub2Id, makeTmb({ initId: sub2Id, parentId: sub1Id, rootId, typeName: "research", role: "Scanner L2", modelOpt: "flash" }), [
      { idx: 0, type: 132, status: 3, meta: makeStepMeta(nowSec - 4, nowSec - 1), pay: makeToolPayload("call_s2", "update_focus", { focus: "Sub2 work" }) },
    ], null);

    await callMcp(
      {
        ITASCA_AGY_DIR: tmpDir,
        ITASCA_SIM_SSH: "nobody@127.0.0.1",
        ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_m1_key",
        ITASCA_SSH_MUX: "0",
        ITASCA_V2_HEALTH_DISABLE: "1",
      },
      async (rpc) => {
        const hostRes = await rpc("tools/call", { name: "cockpit_host_status", arguments: {} });
        const agents = hostRes.result?.structuredContent?.agents;
        assert.ok(agents, "Missing agents in cockpit_host_status");
        const agentsBytes = Buffer.byteLength(JSON.stringify(agents), "utf8");
        assert.ok(agentsBytes <= 11000, `agents payload bloated to ${agentsBytes} bytes`);

        const tlRes = await rpc("tools/call", { name: "cockpit_trace_timeline", arguments: { root_id: rootId, max_turns: 120 } });
        assert.equal(tlRes.result?.isError, undefined);
        const sc = tlRes.result?.structuredContent;
        assert.equal(sc?.ok, true);
        assert.equal(sc?.lanes?.[0]?.turns?.length, 120);
        assert.equal(sc?.lanes?.find((l) => l.id === sub2Id)?.depth, 2);
        assert.ok(Buffer.byteLength(JSON.stringify(sc), "utf8") < 900 * 1024);
      },
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("M1-7: Remote Windows M4 spans normalize geolab_module (M1-M7), preserve parent_span_id/agent_id, and calibrate timestamps", async () => {
  const mod = await import("../bin/trace-timeline.mjs");
  const baseMs = 1_795_608_000_000;
  const cal = mod.calibrateRemoteSpans(
    [
      {
        span_id: "sp_explicit",
        case_id: "V04_test",
        phase: "loading_solve",
        status: "SUCCEEDED",
        duration_ms: 4000,
        start_epoch_ms: baseMs + 2000,
        end_epoch_ms: baseMs + 6000,
        geolab_module: "m4",
        parent_span_id: "call_sub_1",
        agent_id: "agent-solver-1",
      },
      {
        span_id: "sp_alias",
        case_id: "V04_test",
        phase: "loading_solve",
        status: "SUCCEEDED",
        duration_ms: 1000,
        start_epoch_ms: baseMs + 7000,
        end_epoch_ms: baseMs + 8000,
        module_stage: "code",
      },
      {
        span_id: "sp_render_fallback",
        case_id: "V04_test",
        phase: "plotting_render",
        status: "SUCCEEDED",
        duration_ms: 1500,
        start_epoch_ms: baseMs + 9000,
        end_epoch_ms: baseMs + 10500,
      },
      {
        span_id: "sp_solve_fallback",
        case_id: "V04_test",
        phase: "loading_solve",
        status: "SUCCEEDED",
        duration_ms: 2000,
        start_epoch_ms: baseMs + 11000,
        end_epoch_ms: baseMs + 13000,
      },
    ],
    2000,
  );
  assert.equal(cal.length, 4);
  assert.equal(cal[0].geolab_module, "M4");
  assert.equal(cal[0].parent_span_id, "call_sub_1");
  assert.equal(cal[0].agent_id, "agent-solver-1");
  assert.equal(cal[0].case_id, "V04_test");
  assert.equal(cal[0].calibrated_start_ms, baseMs);
  assert.equal(cal[0].calibrated_end_ms, baseMs + 4000);
  assert.equal(cal[0].clock_calibrated, true);
  assert.equal(cal[1].geolab_module, "M3");
  assert.equal(cal[2].geolab_module, "M5");
  assert.equal(cal[3].geolab_module, "M4");
});

test("X1 (Red->Green): buildTraceTimeline filters out unrelated case_id or out-of-window remote spans", async () => {
  const { buildTraceTimeline } = await import("../bin/trace-timeline.mjs");
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "cockpit-x1-"));
  try {
    const convDir = path.join(tmpDir, "conversations");
    fs.mkdirSync(convDir, { recursive: true });
    const rootId = "11111111-1111-4111-8111-111111111111";
    const baseSec = Math.floor(Date.now() / 1000) - 30;
    const mkTs = (sec) => Buffer.concat([pbVarField(1, sec), pbVarField(2, 0)]);
    const stepMeta = Buffer.concat([pbBytes(1, mkTs(baseSec)), pbBytes(8, mkTs(baseSec + 2))]);
    createTestConvDb(
      convDir,
      rootId,
      makeTmb({ initId: rootId }),
      [
        { idx: 0, type: 14, status: 3, meta: stepMeta, pay: Buffer.from("CaseA run") },
        { idx: 1, type: 132, status: 3, meta: stepMeta, pay: makeToolPayload("call_x1_1", "run_command", { CommandLine: "echo CaseA" }) },
      ],
      [
        { idx: 0, data: makeGenMetaWrapper({ modelLabel: "Gemini 4 Neon (High)", lastStepIndex: 1, ttftSec: 1, streamSec: 1, tokens: { input_uncached: 100, output: 20 } }) },
      ],
    );

    const baseMs = baseSec * 1000;
    const tl = buildTraceTimeline({
      agyDataDir: tmpDir,
      DatabaseSyncCtor: DatabaseSync,
      rootId,
      caseId: "CaseA",
      clockOffsetMs: 0,
      remoteSpans: [
        { span_id: "sp_a", case_id: "CaseA", trace_id: "trA", start_epoch_ms: baseMs, end_epoch_ms: baseMs + 1500 },
        { span_id: "sp_b", case_id: "CaseB", trace_id: "trB", start_epoch_ms: baseMs + 20000, end_epoch_ms: baseMs + 40000 },
        { span_id: "sp_old", case_id: "", trace_id: "trOld", start_epoch_ms: baseMs - 3600_000, end_epoch_ms: baseMs - 3590_000 },
      ],
    });
    assert.equal(tl.ok, true);
    assert.equal(tl.remote_spans.length, 1, `Expected only CaseA span, got ${JSON.stringify(tl.remote_spans)}`);
    assert.equal(tl.remote_spans[0].span_id, "sp_a");
    assert.ok(tl.total_wall_s <= 5, `Expected <=5s wall time, got ${tl.total_wall_s}s`);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
