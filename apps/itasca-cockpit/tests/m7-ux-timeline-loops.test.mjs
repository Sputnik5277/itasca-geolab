import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

import { buildTraceTimeline } from "../bin/trace-timeline.mjs";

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

function makeTempAgyFixture() {
  const rootDir = fs.mkdtempSync(path.join(os.tmpdir(), "m7-tl-"));
  const convDir = path.join(rootDir, "conversations");
  fs.mkdirSync(convDir, { recursive: true });

  const rootId = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const childId = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
  const baseSec = Math.floor(Date.now() / 1000) - 200;

  createConvDb(path.join(convDir, `${rootId}.db`), {
    tmb: makeTmb({ initId: rootId }),
    steps: [
      { idx: 0, metadata: makeStepMeta(baseSec, baseSec + 10), step_payload: makeToolPayload("c1", "update_focus", { focus: "Start task" }) },
      { idx: 1, metadata: makeStepMeta(baseSec + 12, baseSec + 14), step_payload: makeToolPayload("c2", "invoke_subagent", { TypeName: "self", Role: "Worker-A" }) },
      { idx: 2, metadata: makeStepMeta(baseSec + 90, baseSec + 100), step_payload: makeToolPayload("c3", "update_focus", { focus: "Final closeout" }) },
    ],
  });

  createConvDb(path.join(convDir, `${childId}.db`), {
    tmb: makeTmb({ initId: childId, parentId: rootId, rootId, typeName: "self", role: "Worker-A", modelOpt: "inherit" }),
    steps: [
      { idx: 0, metadata: makeStepMeta(baseSec + 15, baseSec + 25), step_payload: makeToolPayload("sc1", "run_command", { CommandLine: "pfc3d" }) },
      { idx: 1, metadata: makeStepMeta(baseSec + 70, baseSec + 80), step_payload: makeToolPayload("sc2", "send_message", { Recipient: rootId, Message: "Done" }) },
    ],
  });

  return { rootDir, rootId, childId, baseSec };
}

test("Timeline-1: buildTraceTimeline computes per-lane start/end/duration and emits both subagent fork & subagent_return links", () => {
  const { rootDir, rootId, childId, baseSec } = makeTempAgyFixture();
  try {
    const tl = buildTraceTimeline({ agyDataDir: rootDir, DatabaseSyncCtor: DatabaseSync, rootId });
    assert.equal(tl.ok, true);
    assert.equal(tl.lanes.length, 2);
    const parentLane = tl.lanes.find((l) => l.id === rootId);
    const childLane = tl.lanes.find((l) => l.id === childId);
    assert.ok(parentLane.start_ts_ms > 0 && parentLane.end_ts_ms > parentLane.start_ts_ms);
    assert.ok(parentLane.duration_s >= 90);
    assert.equal(childLane.start_ts_ms, (baseSec + 15) * 1000);
    assert.equal(childLane.end_ts_ms, (baseSec + 80) * 1000);
    assert.equal(childLane.duration_s, 65);

    const forkLink = tl.span_links.find((x) => x.kind === "subagent" && x.to_lane_id === childId);
    const retLink = tl.span_links.find((x) => x.kind === "subagent_return" && x.from_lane_id === childId && x.to_lane_id === rootId);
    assert.ok(forkLink, "Expected subagent fork link");
    assert.ok(retLink, "Expected subagent_return link");
    assert.equal(retLink.ts_ms, (baseSec + 80) * 1000);
    assert.ok(retLink.duration_s > 0);
  } finally {
    fs.rmSync(rootDir, { recursive: true, force: true });
  }
});

test("Timeline-2: buildTraceTimeline constructs chronological cycle_flow & loop_rounds across fork, backjump, return, and closeout", () => {
  const { rootDir, rootId, baseSec } = makeTempAgyFixture();
  try {
    const tl = buildTraceTimeline({
      agyDataDir: rootDir,
      DatabaseSyncCtor: DatabaseSync,
      rootId,
      lineageEvents: [
        { event_id: "e1", event_type: "INTAKE_HYDRATED", ts: baseSec + 5, payload: { used_assets: ["A1"] } },
        { event_id: "e2", event_type: "TRIAL_SUBMITTED", ts: baseSec + 20, job_id: "j1", payload: {} },
        { event_id: "e3", event_type: "TRIAL_FAILED", ts: baseSec + 40, job_id: "j1", payload: { reason: "ratio > 1e-4" } },
        { event_id: "e4", event_type: "TRIAL_SUBMITTED", ts: baseSec + 55, job_id: "j2", payload: {} },
        { event_id: "e5", event_type: "RENDER_COMPLETED", ts: baseSec + 75, payload: { status: "SUCCEEDED" } },
        { event_id: "e6", event_type: "CLOSEOUT_CONSOLIDATED", ts: baseSec + 95, payload: { verdict: "PASS" } },
      ],
    });
    assert.ok(Array.isArray(tl.cycle_flow) && tl.cycle_flow.length >= 6);
    assert.ok(tl.loop_rounds >= 2);
    const kinds = tl.cycle_flow.map((x) => x.kind);
    assert.equal(kinds[0], "start");
    assert.ok(kinds.includes("fork"));
    assert.ok(kinds.includes("loop_back"));
    assert.ok(kinds.includes("return"));
    assert.equal(kinds[kinds.length - 1], "end");
  } finally {
    fs.rmSync(rootDir, { recursive: true, force: true });
  }
});

test("Server-1: server.mjs skips index.json in _scan_pb_dir, separates had_truncated from recent_unreadable, and reads v2 job logs fallback", () => {
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  assert.match(srvSrc, /"index\.json",\s*"manifest\.json"/);
  assert.match(srvSrc, /return had_unreadable,\s*had_truncated/);
  assert.match(srvSrc, /"log_source":\s*log_source/);
  assert.match(srvSrc, /v2-workflow\.sqlite3[\s\S]{0,600}v2_manifest\.json|v2_manifest\.json[\s\S]{0,900}v2-workflow\.sqlite3/);
});

test("FTS-1: fts.ts renders #pool-detail-box inline inside .pool-grid right after selected card with scrollIntoView and error retry", () => {
  const ftsSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "fts.ts"), "utf8");
  assert.doesNotMatch(ftsSrc, /<div class="pool-grid">\$\{poolsHtml\}<\/div>\s*\$\{detailHtml\}/);
  assert.match(ftsSrc, /isSel\s*\?\s*`\$\{cardBtn\}\$\{detailHtml\}`\s*:\s*cardBtn|detailHtml/);
  assert.match(ftsSrc, /scrollIntoView/);
  assert.match(ftsSrc, /btn-retry-pool/);
  assert.match(ftsSrc, /showToast\(/);
});

test("Pulse-1: pulse.ts renders Start->End time axis, lifecycle envelopes, fork/return markers, cycle_flow, and InFlight toast", () => {
  const pulseSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "pulse.ts"), "utf8");
  assert.match(pulseSrc, /trace-axis/);
  assert.match(pulseSrc, /trace-life/);
  assert.match(pulseSrc, /subagent_return/);
  assert.match(pulseSrc, /trace-cycle-flow/);
  assert.match(pulseSrc, /if\s*\(store\.hostInFlight\)\s*\{[\s\S]{0,120}showToast\(/);
});

test("Parity-1: parity.ts supports clickable audit/intercept rows, RSI stage=held badge, and InFlight toast", () => {
  const paritySrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "parity.ts"), "utf8");
  assert.match(paritySrc, /clickable-row/);
  assert.match(paritySrc, /audit-inline-detail/);
  assert.match(paritySrc, /st\s*===\s*"held"/);
  assert.match(paritySrc, /if\s*\(store\.parityInFlight\)\s*\{[\s\S]{0,120}showToast\(/);
});

test("Cases-1 & Links-1: cases.ts differentiates closed/v2 cases from pre-run and shows v2_job pill; links.ts shows 检测中…", () => {
  const casesSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "cases.ts"), "utf8");
  const linksSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "links.ts"), "utf8");
  assert.match(casesSrc, /log_source\s*===\s*"v2_job"/);
  assert.match(casesSrc, /<code>geolab_v2<\/code>\s*闭环执行/);
  assert.match(linksSrc, /检测中/);
});

test("Story-1: store defaults traceViewMode=story and pulse.ts renders vertical SVG fork/return story timeline with mode toggle", () => {
  const storeSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "store.ts"), "utf8");
  const pulseSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "pulse.ts"), "utf8");
  assert.match(storeSrc, /traceViewMode:\s*"story"/);
  assert.match(pulseSrc, /story-timeline/);
  assert.match(pulseSrc, /story-round/);
  assert.match(pulseSrc, /data-trace-mode="story"/);
  assert.match(pulseSrc, /data-trace-mode="gantt"/);
  assert.match(pulseSrc, /<path\s+d=/);
  assert.match(pulseSrc, /派发子代理/);
  assert.match(pulseSrc, /子代理归来/);
  assert.match(pulseSrc, /触发返工循环/);
});

test("Story-2: build-ui.mjs defines .story-timeline, .story-round, .story-row, .story-rail, and .story-body CSS safely", () => {
  const uiBuildSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "build-ui.mjs"), "utf8");
  for (const cls of [".story-timeline", ".story-round", ".story-row", ".story-rail", ".story-body"]) {
    assert.ok(uiBuildSrc.includes(cls), `Missing CSS class ${cls}`);
  }
});
