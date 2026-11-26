import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

import * as tlMod from "../bin/trace-timeline.mjs";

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
  return Buffer.concat(parts);
};

const makeToolPayload = (callId, toolName, argsObj) =>
  Buffer.concat([pbStr(1, callId), pbStr(2, toolName), pbStr(3, JSON.stringify(argsObj))]);

const makeProtoTs = (sec) => pbVarField(1, sec);
const makeStepMeta = (startSec, endSec) =>
  Buffer.concat([pbBytes(1, makeProtoTs(startSec)), pbBytes(8, makeProtoTs(endSec))]);

function createConvDb(dbPath, { tmb, steps }) {
  const db = new DatabaseSync(dbPath);
  db.exec(`
    CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB);
    CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB, step_payload BLOB);
  `);
  db.prepare("INSERT INTO trajectory_metadata_blob (id, data) VALUES ('main', ?)").run(tmb);
  const ins = db.prepare("INSERT INTO steps (idx, step_type, status, metadata, step_payload) VALUES (?, ?, ?, ?, ?)");
  for (const s of steps) {
    ins.run(s.idx, s.step_type ?? 132, s.status ?? 3, s.metadata, s.step_payload || null);
  }
  db.close();
}

test("T1-Guardian: isGuardianLane identifies sim_verifier/guardian, keeps scheduled guardian in_progress, and pulse.ts reserves Track 1", () => {
  assert.equal(typeof tlMod.isGuardianLane, "function", "isGuardianLane must be exported");
  assert.equal(tlMod.isGuardianLane({ type_name: "sim_verifier", role: "Full-Pipeline Sim Verifier" }), true);
  assert.equal(tlMod.isGuardianLane({ type_name: "self", role: "Cross-Verify Guardian" }), true);
  assert.equal(tlMod.isGuardianLane({ type_name: "paper_extractor", role: "Zero-Spoiler Paper Extractor" }), false);
  assert.equal(tlMod.isGuardianLane({ type_name: "main", role: "" }), false);

  const rootDir = fs.mkdtempSync(path.join(os.tmpdir(), "m9-guard-"));
  try {
    const convDir = path.join(rootDir, "conversations");
    fs.mkdirSync(convDir, { recursive: true });
    const rootId = "10000000-0000-4000-8000-000000000001";
    const extId = "20000000-0000-4000-8000-000000000002";
    const guardId = "30000000-0000-4000-8000-000000000003";
    const workerId = "40000000-0000-4000-8000-000000000004";
    const base = Math.floor(Date.now() / 1000) - 300;

    createConvDb(path.join(convDir, `${rootId}.db`), {
      tmb: makeTmb({ initId: rootId }),
      steps: [
        { idx: 0, metadata: makeStepMeta(base, base + 5), step_payload: makeToolPayload("c1", "invoke_subagent", { TypeName: "paper_extractor", Role: "Zero-Spoiler Paper Extractor" }) },
        { idx: 1, metadata: makeStepMeta(base + 6, base + 10), step_payload: makeToolPayload("c2", "invoke_subagent", { TypeName: "sim_verifier", Role: "Full-Pipeline Sim Verifier" }) },
        { idx: 2, metadata: makeStepMeta(base + 12, base + 15), step_payload: makeToolPayload("c3", "invoke_subagent", { TypeName: "self", Role: "Worker-A Phase 1 FLAC3D" }) },
      ],
    });
    createConvDb(path.join(convDir, `${extId}.db`), {
      tmb: makeTmb({ initId: extId, parentId: rootId, rootId, typeName: "paper_extractor", role: "Zero-Spoiler Paper Extractor", modelOpt: "inherit" }),
      steps: [
        { idx: 0, metadata: makeStepMeta(base + 8, base + 12), step_payload: makeToolPayload("e1", "run_command", { toolSummary: "List papers_ocr files on simulation" }) },
      ],
    });
    createConvDb(path.join(convDir, `${guardId}.db`), {
      tmb: makeTmb({ initId: guardId, parentId: rootId, rootId, typeName: "sim_verifier", role: "Full-Pipeline Sim Verifier", modelOpt: "inherit" }),
      steps: [
        { idx: 0, status: 2, metadata: makeStepMeta(base + 10, base + 11), step_payload: makeToolPayload("g1", "schedule", { CronExpression: "*/3 * * * *", IsDaemon: true }) },
        { idx: 1, status: 3, metadata: makeStepMeta(base + 20, base + 24), step_payload: makeToolPayload("g2", "send_message", { Recipient: rootId, Message: "GATE_A: PASS" }) },
      ],
    });
    createConvDb(path.join(convDir, `${workerId}.db`), {
      tmb: makeTmb({ initId: workerId, parentId: rootId, rootId, typeName: "self", role: "Worker-A Phase 1 FLAC3D", modelOpt: "inherit" }),
      steps: [
        { idx: 0, status: 3, metadata: makeStepMeta(base + 16, base + 20), step_payload: makeToolPayload("w1", "run_command", { toolSummary: "Check Zone and Gridpoint Python SDK methods" }) },
      ],
    });

    const tl = tlMod.buildTraceTimeline({ agyDataDir: rootDir, DatabaseSyncCtor: DatabaseSync, rootId });
    const guardLane = tl.lanes.find((l) => l.id === guardId);
    const extLane = tl.lanes.find((l) => l.id === extId);
    assert.equal(guardLane?.is_guardian, true);
    assert.equal(guardLane?.track_role, "guardian");
    assert.equal(extLane?.is_guardian, false);
    assert.equal(extLane?.track_role, "worker");

    const guardRet = tl.span_links.find((lnk) => lnk.kind === "subagent_return" && lnk.from_lane_id === guardId);
    assert.equal(guardRet?.in_progress, true, "Scheduled guardian must remain in_progress until closeout");
  } finally {
    fs.rmSync(rootDir, { recursive: true, force: true });
  }

  const pulseSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "pulse.ts"), "utf8");
  assert.match(pulseSrc, /\[2,\s*3\]\.find/, "pulse.ts must allocate ordinary workers only from [2, 3] so Track 1 stays reserved for guardian");
  assert.match(pulseSrc, /laneAllocatedCol\.set\([^,]+,\s*1\)/, "pulse.ts must pin guardian lanes to Track 1");
});

test("T2-NarrateZh: narrateSpanZh translates real 644fd432 English commands into scientific Chinese and preserves Chinese summaries", () => {
  assert.equal(typeof tlMod.narrateSpanZh, "function", "narrateSpanZh must be exported");
  const cases = [
    [{ tool_name: "run_command", kind: "tool", summary: "List papers_ocr files on simulation" }, /(论文|文献)/],
    [{ tool_name: "run_command", kind: "tool", summary: "Read paper markdown lines 271-523" }, /(精读|论文)/],
    [{ tool_name: "call_mcp_tool", kind: "tool", summary: "itasca-geolab-v2 · itasca_job · list · CMP_V02_Ding2026_v2" }, /(巡检|作业)/],
    [{ tool_name: "run_command", kind: "tool", summary: "Patrol tick 9 check" }, /巡检/],
    [{ tool_name: "run_command", kind: "tool", summary: "Check Zone and Gridpoint Python SDK methods" }, /(求解器|语法|接口)/],
    [{ tool_name: "read_file", kind: "tool", summary: "s001_6ac8e9f2d067a848e5e0af8319933388" }, /(原图|图表)/],
  ];
  for (const [sp, rx] of cases) {
    const out = tlMod.narrateSpanZh(sp);
    assert.match(out.title_zh, rx, `Expected Chinese scientific narrative for ${sp.summary}, got: ${out.title_zh}`);
    assert.ok(!out.title_zh.includes("List papers_ocr") && !out.title_zh.includes("Patrol tick"), `Must not leak raw English command: ${out.title_zh}`);
  }
  const zhKeep = tlMod.narrateSpanZh({ tool_name: "run_command", kind: "tool", summary: "核验双机锁状态" });
  assert.match(zhKeep.title_zh, /核验双机锁状态/);
});

test("T3-Cluster: clusterNarrativeSpans collapses adjacent similar spans into merged groups while preserving raw_steps", () => {
  assert.equal(typeof tlMod.clusterNarrativeSpans, "function", "clusterNarrativeSpans must be exported");
  const spans = [];
  for (let i = 0; i < 5; i++) {
    spans.push({ step_idx: i, call_id: `call_fig_${i}`, tool_name: "read_file", kind: "tool", summary: `s001_fig${i}.jpg`, duration_ms: 100, start_ts_ms: 1000 + i * 1000, end_ts_ms: 1500 + i * 1000, status: 3 });
  }
  for (let i = 5; i < 9; i++) {
    spans.push({ step_idx: i, call_id: `call_pat_${i}`, tool_name: "run_command", kind: "tool", summary: `Patrol tick ${i} check`, duration_ms: 200, start_ts_ms: 1000 + i * 1000, end_ts_ms: 1500 + i * 1000, status: 3 });
  }
  for (let i = 9; i < 12; i++) {
    spans.push({ step_idx: i, call_id: `call_sdk_${i}`, tool_name: "run_command", kind: "tool", summary: `Check Zone and Gridpoint Python SDK methods ${i}`, duration_ms: 300, start_ts_ms: 1000 + i * 1000, end_ts_ms: 1500 + i * 1000, status: 3 });
  }
  const groups = tlMod.clusterNarrativeSpans(spans, { short_id: "644fd432" });
  assert.equal(groups.length, 3);
  assert.deepEqual(groups.map((g) => g.step_count), [5, 4, 3]);
  assert.match(groups[0].title_zh, /合并 5 步/);
  assert.equal(groups[0].raw_steps.length, 5);
  assert.equal(groups[0].raw_steps[0].summary, "s001_fig0.jpg");
  assert.equal(groups[1].raw_steps.length, 4);
  assert.equal(groups[2].raw_steps.length, 3);
});

test("T4-Errors: normalizeRemoteGeolabModule maps phase1_flac3d->M4, markers/spans propagate error_message+log_tail, and server.mjs hydrates from v2-workflow.sqlite3", () => {
  assert.equal(tlMod.normalizeRemoteGeolabModule({ geolab_module: "phase1_flac3d", module_stage: "smoke" }), "M4");

  const rootDir = fs.mkdtempSync(path.join(os.tmpdir(), "m9-err-"));
  try {
    const convDir = path.join(rootDir, "conversations");
    fs.mkdirSync(convDir, { recursive: true });
    const rootId = "50000000-0000-4000-8000-000000000005";
    const base = Math.floor(Date.now() / 1000) - 100;
    createConvDb(path.join(convDir, `${rootId}.db`), {
      tmb: makeTmb({ initId: rootId }),
      steps: [{ idx: 0, metadata: makeStepMeta(base, base + 10), step_payload: makeToolPayload("c1", "update_focus", { focus: "Run Phase 1" }) }],
    });
    const tl = tlMod.buildTraceTimeline({
      agyDataDir: rootDir,
      DatabaseSyncCtor: DatabaseSync,
      rootId,
      remoteSpans: [
        {
          span_id: "f29f42291bd34f7f",
          case_id: "CMP_V02_Ding2026_v2",
          phase: "loading_solve",
          status: "FAILED",
          duration_ms: 2294,
          start_epoch_ms: (base + 2) * 1000,
          end_epoch_ms: (base + 4) * 1000,
          error_code: "ENGINE_SCRIPT_ERROR",
          error_message: "Bad conversion of parameter number 2 (python-reset-state).",
          exit_code: 66,
          fail_fast_elapsed_s: 2.294,
          log_tail: "*** Bad conversion of parameter number 2 (python-reset-state).",
        },
      ],
      lineageEvents: [
        {
          event_id: "ev1",
          event_type: "TRIAL_FAILED",
          ts: base + 5,
          job_id: "f29f42291bd34f7f",
          payload: {
            status: "FAILED",
            exit_code: 66,
            error_code: "ENGINE_SCRIPT_ERROR",
            error_message: "Bad conversion of parameter number 2 (python-reset-state).",
            fail_fast_elapsed_s: 2.294,
            log_tail: "*** Bad conversion of parameter number 2 (python-reset-state).",
          },
        },
      ],
    });
    assert.match(tl.lineage_markers[0].summary, /Bad conversion of parameter number 2/);
    assert.equal(tl.lineage_markers[0].error_code, "ENGINE_SCRIPT_ERROR");
    assert.match(tl.lineage_markers[0].log_tail, /Bad conversion/);
    assert.equal(tl.remote_spans[0].error_message, "Bad conversion of parameter number 2 (python-reset-state).");
    assert.equal(tl.remote_spans[0].exit_code, 66);
  } finally {
    fs.rmSync(rootDir, { recursive: true, force: true });
  }

  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  assert.match(srvSrc, /PY_OPEN_V2_DB_RO[\s\S]{0,60}PY_CASE_TIMING_SPANS/, "server.mjs must hydrate PY_CASE_TIMING_SPANS via _open_v2_db_ro");
  assert.match(srvSrc, /log_tail/, "server.mjs must extract failed console log_tail");
});

test("T5-UI: pulse.ts supports inline detail accordion, 4-track legend, downgrade badge, batch loop_back merge; build-ui.mjs defines CSS", () => {
  const pulseSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "pulse.ts"), "utf8");
  const buildUiSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "build-ui.mjs"), "utf8");
  assert.match(pulseSrc, /story-inline-detail/, "pulse.ts must render inline detail drawer directly beneath clicked row");
  assert.match(pulseSrc, /story-legend/, "pulse.ts must render 4-track legend");
  assert.match(pulseSrc, /story-raw-list|story-raw-pre/, "pulse.ts must render raw command/log list inside detail drawer");
  assert.match(pulseSrc, /narrative_groups/, "pulse.ts must consume clustered narrative_groups");
  assert.match(pulseSrc, /降模/, "pulse.ts must surface model downgrade badge");
  for (const cls of [".story-legend", ".story-row.tone-guardian", ".story-inline-detail", ".story-raw-list"]) {
    assert.ok(buildUiSrc.includes(cls), `build-ui.mjs missing CSS class ${cls}`);
  }
});

test("T6-RedTeam: JS-evaluated PY_CASE_TIMING_SPANS compiles in Python 3, multi-lane trace respects 220KB budget, trace_id+used_jids prevent collision, and pulse round/run state stay consistent", () => {
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  const mList = srvSrc.match(/const PY_LIST_CASES = `([\s\S]*?)`;/);
  const mCase = srvSrc.match(/const PY_CASE_TIMING_SPANS = `([\s\S]*?)`;/);
  assert.ok(mList && mCase, "Expected PY_LIST_CASES and PY_CASE_TIMING_SPANS templates");
  const listCode = eval("`" + mList[1] + "`");
  const pyOpen = listCode.slice(listCode.indexOf("def _open_v2_db_ro("), listCode.indexOf("\nif wanted_trace:"));
  const pyCase = eval("`" + mCase[1] + "`");
  execFileSync("python3", ["-c", 'import sys; compile(sys.stdin.read(), "PY_CASE_TIMING_SPANS", "exec")'], {
    input: `${pyOpen}\n${pyCase}`,
    encoding: "utf8",
  });

  assert.match(pyCase, /trace_id\s+FROM\s+jobs/, "PY_CASE_TIMING_SPANS must SELECT trace_id");
  assert.match(pyCase, /_used_fail_jids/, "PY_CASE_TIMING_SPANS must deduplicate matched failed jobs");

  // Multi-lane 220KB budget trimming test (12 lanes * 40 unique spans)
  const rootDir = fs.mkdtempSync(path.join(os.tmpdir(), "m9-budget-"));
  try {
    const convDir = path.join(rootDir, "conversations");
    fs.mkdirSync(convDir, { recursive: true });
    const rootId = "60000000-0000-4000-8000-000000000000";
    const base = Math.floor(Date.now() / 1000) - 500;
    const rootSteps = [];
    for (let i = 1; i <= 11; i++) {
      const cid = `60000000-0000-4000-8000-${String(i).padStart(12, "0")}`;
      rootSteps.push({
        idx: i - 1,
        metadata: makeStepMeta(base + i, base + i + 1),
        step_payload: makeToolPayload(`c_${i}`, "invoke_subagent", { TypeName: "self", Role: `Worker-${i}` }),
      });
      const subSteps = [];
      for (let j = 0; j < 45; j++) {
        subSteps.push({
          idx: j,
          metadata: makeStepMeta(base + i * 20 + j, base + i * 20 + j + 1),
          step_payload: makeToolPayload(`sc_${i}_${j}`, "run_command", {
            toolSummary: `核验第${i}组第${j}步唯一长名称_${"X".repeat(70)}_${j}`,
          }),
        });
      }
      createConvDb(path.join(convDir, `${cid}.db`), {
        tmb: makeTmb({ initId: cid, parentId: rootId, rootId, typeName: "self", role: `Worker-${i}`, modelOpt: "inherit" }),
        steps: subSteps,
      });
    }
    createConvDb(path.join(convDir, `${rootId}.db`), {
      tmb: makeTmb({ initId: rootId }),
      steps: rootSteps,
    });
    const tl = tlMod.buildTraceTimeline({ agyDataDir: rootDir, DatabaseSyncCtor: DatabaseSync, rootId });
    const byteLen = Buffer.byteLength(JSON.stringify(tl), "utf8");
    assert.ok(byteLen <= 220 * 1024, `Expected buildTraceTimeline <= 225280 bytes, got ${byteLen}`);
  } finally {
    fs.rmSync(rootDir, { recursive: true, force: true });
  }

  const pulseSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "pulse.ts"), "utf8");
  assert.match(pulseSrc, /l\.state\s*===\s*"running"\s*\|\|\s*l\.state\s*===\s*"scheduled"/, "isRun must include scheduled guardian lanes");
  assert.match(pulseSrc, /j\s*=\s*i\s*\+\s*1/, "sameBatchBackjump must look ahead past intervening action rows");
});
