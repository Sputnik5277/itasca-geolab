import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

import {
  computeAssetLineage,
  isSubstantiveWritebackReceipt,
} from "../bin/asset-lineage.mjs";
import { evaluatePromotionGate } from "../bin/promotion-gate.mjs";
import { buildTraceTimeline, extractCaseAgentSignal } from "../bin/trace-timeline.mjs";
import * as traceTl from "../bin/trace-timeline.mjs";
import os from "node:os";
import { runInNewContext } from "node:vm";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const SERVER_SRC = fs.readFileSync(path.join(ROOT, "bin", "server.mjs"), "utf-8");
const POLL_SRC = fs.readFileSync(path.join(ROOT, "src", "shared", "poll.ts"), "utf-8");
const UI_SRC = fs.readFileSync(path.join(ROOT, "src", "ui.ts"), "utf-8");
const PULSE_SRC = fs.readFileSync(path.join(ROOT, "src", "tabs", "pulse.ts"), "utf-8");
const BUILD_UI_SRC = fs.readFileSync(path.join(ROOT, "src", "build-ui.mjs"), "utf-8");

test("B1: computeAssetLineage recognizes Stage 1 admitted:false VERIFY_GATE_HIT and fts_ids/error_ids/capability_rule_ids INTAKE_HYDRATED", () => {
  const al = computeAssetLineage({
    caseId: "SMOKE_B1_Check",
    facts: { files: [], closeout_meta: { writeback_receipts: [] } },
    lineageEvents: [
      {
        event_id: "ev-intake",
        event_type: "INTAKE_HYDRATED",
        ts: 1795666800.1,
        trace_id: "trc-b1",
        job_id: "case:SMOKE_B1_Check",
        payload: {
          query: "V04 coal pillar",
          fts_ids: ["FTS-1", "FTS-2"],
          error_ids: ["ERR-1"],
          capability_rule_ids: ["REA151_01"],
        },
      },
      {
        event_id: "ev-verify",
        event_type: "VERIFY_GATE_HIT",
        ts: 1795666810.5,
        trace_id: "trc-b1",
        job_id: "case:SMOKE_B1_Check",
        payload: {
          admitted: false,
          intercepted_by: ["REA151_SOLVE_AND_CYCLES"],
          warned_by: [],
        },
      },
    ],
  });

  assert.ok(al.rework_count >= 1, `expected rework_count >= 1, got ${al.rework_count}`);
  const vEv = al.causal_chain.loop_events.find((e) => e.event_type === "VERIFY_GATE_HIT");
  assert.ok(vEv, "VERIFY_GATE_HIT loop event missing");
  assert.equal(vEv.is_backjump, true);
  assert.match(vEv.summary, /REA151_SOLVE_AND_CYCLES/);

  const iEv = al.causal_chain.loop_events.find((e) => e.event_type === "INTAKE_HYDRATED");
  assert.ok(iEv, "INTAKE_HYDRATED loop event missing");
  assert.match(iEv.summary, /4 项/);
  assert.deepEqual(
    [...al.causal_chain.prov_used].sort(),
    ["ERR-1", "FTS-1", "FTS-2", "REA151_01"],
  );
});

test("B1: buildTraceTimeline classifies Stage 1 admitted:false VERIFY_GATE_HIT as VERIFY_FAIL backjump", () => {
  const tl = buildTraceTimeline({
    agyDataDir: "/tmp/nonexistent-agy-b1-test",
    DatabaseSyncCtor: DatabaseSync,
    lineageEvents: [
      {
        event_id: "ev-verify-1",
        event_type: "VERIFY_GATE_HIT",
        ts: 1795666810.5,
        trace_id: "trc-b1",
        job_id: "case:SMOKE_B1_Check",
        payload: {
          admitted: false,
          intercepted_by: ["REA151_SOLVE_AND_CYCLES"],
          warned_by: [],
        },
      },
    ],
    clockOffsetMs: 0,
  });

  assert.equal(tl.ok, true);
  const mk = (tl.lineage_markers || []).find((m) => m.event_type === "VERIFY_GATE_HIT");
  assert.ok(mk, "expected VERIFY_GATE_HIT marker in timeline");
  assert.equal(mk.badge, "VERIFY_FAIL");
  assert.equal(mk.is_backjump, true);
  assert.match(mk.summary, /REA151_SOLVE_AND_CYCLES/);
});

test("B1/B4: server.mjs preserves admitted/intercepted_by/intake IDs and discovers lineage-events when case_id is empty", () => {
  for (const key of [
    "admitted",
    "intercepted_by",
    "warned_by",
    "fts_ids",
    "error_ids",
    "capability_rule_ids",
  ]) {
    const matches = SERVER_SRC.match(new RegExp(`["']${key}["']`, "g")) || [];
    assert.ok(
      matches.length >= 2,
      `expected server.mjs to whitelist '${key}' in both PY_LIST_CASES and PY_CASE_TIMING_SPANS (found ${matches.length})`,
    );
  }
  assert.match(
    SERVER_SRC,
    /cases_root\.glob\("\*\/evidence\/lineage-events\.jsonl"\)/,
    "B4: PY_CASE_TIMING_SPANS must fallback-discover */evidence/lineage-events.jsonl when case_id is empty",
  );
});

test("B7: isSubstantiveWritebackReceipt and server.mjs reject FAIL_ERROR and PARTIAL_FTS_FAILED", () => {
  for (const bad of [
    "",
    "SKIPPED",
    "SKIP_WRITE_BACK_FALSE",
    "ERROR",
    "FAIL_ERROR",
    "PARTIAL_FTS_FAILED",
    "FAILED",
    "REJECTED",
    "DRY_RUN",
    "NOOP",
  ]) {
    assert.equal(
      isSubstantiveWritebackReceipt({ status: bad, substore: "parity_bricks" }),
      false,
      `expected status='${bad}' to be non-substantive`,
    );
  }
  for (const good of ["VERIFIED_THEORY_BUNDLE", "CONSOLIDATED", "PACKAGED_RO_CRATE", "WATCH_ERRATA"]) {
    assert.equal(
      isSubstantiveWritebackReceipt({ status: good, substore: "parity_bricks" }),
      true,
      `expected status='${good}' to be substantive`,
    );
  }
  assert.match(
    SERVER_SRC,
    /SKIP\|ERROR\|FAIL\|REJECT\|DRY_RUN\|NOOP|any\(tok in .* for tok in \("SKIP", "ERROR", "FAIL"/,
    "B7: server.mjs must filter FAIL/ERROR/SKIP substrings on _substantive_rcpts",
  );
});

test("B8/B9: server.mjs never connects directly to v2-workflow.sqlite3 and verifies snapshot consistency in _open_v2_db_ro", () => {
  const directConnects = SERVER_SRC.match(/connect\(f"file:\{_(?:v2_db_p|v2_db_audit)\}\?mode=ro"/g) || [];
  assert.equal(
    directConnects.length,
    0,
    `B8: found direct sqlite3.connect bypassing _open_v2_db_ro: ${directConnects.join(", ")}`,
  );
  assert.match(
    SERVER_SRC,
    /v2_db_concurrent_checkpoint/,
    "B9: _open_v2_db_ro must detect concurrent checkpoint via stat pre/post check and warn",
  );
  assert.match(
    SERVER_SRC,
    /outputs"\s*\/\s*"code"\s*\/\s*"assembly_manifest\.json/,
    "Pulse resting whitebox card must check outputs/code/assembly_manifest.json",
  );
  assert.match(
    SERVER_SRC,
    /outputs"\s*\/\s*"monitor"\s*\/\s*"probe_manifest\.json/,
    "Pulse resting whitebox card must check outputs/monitor/probe_manifest.json",
  );
});

test("PF-1: CMP_ comparison cases are excluded from recent3 audit, formal jobs, and held distinct sources", () => {
  assert.match(
    SERVER_SRC,
    /\("e2e",\s*"smoke",\s*"cmp_",\s*"cmp-"/,
    "server.mjs _is_test must exclude cmp_/cmp-",
  );
  assert.match(
    SERVER_SRC,
    /\("e2e",\s*"smoke",\s*"cmp_",\s*"cmp-",\s*"dryrun"/,
    "server.mjs real_dirs recent3 must exclude cmp_/cmp-",
  );
  const pg = evaluatePromotionGate({
    autoRules: [
      {
        rule_id: "RSI_CMP_GUARD",
        stage: "held",
        source_cases: ["CMP_V02_Ding2026_v2", "CMP_V01_Yu2026_v2"],
      },
    ],
  });
  const rule = pg.items.find((it) => it.id === "RSI_CMP_GUARD");
  assert.ok(rule);
  assert.match(rule.reason, /独立算例 0\/2/, `expected CMP_ cases filtered out of distinctSrc, got: ${rule.reason}`);
});

test("5s Poll: poll.ts and ui.ts use 5_000ms base interval and 5s labels", () => {
  assert.match(POLL_SRC, /const\s+BASE_INTERVAL_MS\s*=\s*5_000\s*;/);
  assert.match(POLL_SRC, /● 实时 5s/);
  assert.match(POLL_SRC, /切换 5s 自动实时刷新/);
  assert.match(UI_SRC, /已重新探测并恢复 5s 自动刷新/);
  assert.match(UI_SRC, /已开启 5s 自动实时刷新/);
});

test("Live Poll R1/R2: Pilot boots with 5s polling enabled, never kills polling on transient idle blip, and refreshes pulse trace on ticks", () => {
  assert.match(UI_SRC, /poll\.setEnabled\(true,\s*false\)/, "R1: boot() must enable 5s polling immediately");
  assert.match(UI_SRC, /refreshPulseTraceIfNeeded/, "R2: ui.ts must refresh pulse Story View on poll ticks and manual refresh");
  assert.match(PULSE_SRC, /export\s+async\s+function\s+refreshPulseTraceIfNeeded/, "R2: pulse.ts must export refreshPulseTraceIfNeeded");
  assert.doesNotMatch(
    PULSE_SRC,
    /!activeRunning\s*&&\s*pollCtrl\.isEnabled\(\)/,
    "R1: transient activeRunning=false inter-step blip must NOT kill live 5s polling",
  );
});

test("Story-Action-1: trace-timeline preserves focus summary & latest_action; pulse.ts allocates 4 distinct tracks & [精简 | 含动作]", () => {
  assert.match(PULSE_SRC, /data-story-detail/, "pulse.ts must provide [精简 | 含动作] toggle");
  assert.match(PULSE_SRC, /allocCol|freeCols|openByLane/, "pulse.ts must allocate distinct columns for concurrent branches");
  assert.match(PULSE_SRC, /viewBox="0 0 62 44"/, "pulse.ts story rail SVG must widen to 62px for 4 tracks");
  assert.match(PULSE_SRC, /\$\{prevModel\} → \$\{mLbl\}/, "pulse.ts model switch must display from -> to");
  assert.match(PULSE_SRC, /latest_action/, "pulse.ts must surface child latest_action instead of generic prose");
  const TT_SRC = fs.readFileSync(path.join(ROOT, "bin", "trace-timeline.mjs"), "utf-8");
  assert.match(TT_SRC, /pc\.kind === "focus"\s*\?\s*pc\.focus/, "trace-timeline must populate focus span summary");
  assert.match(TT_SRC, /latest_action/, "trace-timeline must emit lane.latest_action");
});

test("P1: extractCaseAgentSignal prioritizes direct itasca executor over newer read-only observer", () => {
  const pbVarint = (n) => {
    let v = BigInt(n);
    const out = [];
    while (v >= 0x80n) { out.push(Number((v & 0x7fn) | 0x80n)); v >>= 7n; }
    out.push(Number(v));
    return Buffer.from(out);
  };
  const pbVarField = (f, n) => Buffer.concat([pbVarint((f << 3) | 0), pbVarint(n)]);
  const pbStr = (f, s) => {
    const b = Buffer.from(String(s), "utf8");
    return Buffer.concat([pbVarint((f << 3) | 2), pbVarint(b.length), b]);
  };
  const pbBytes = (f, buf) => Buffer.concat([pbVarint((f << 3) | 2), pbVarint(buf.length), buf]);
  const makeMeta = (s) => Buffer.concat([pbBytes(1, pbVarField(1, s)), pbBytes(8, pbVarField(1, s + 1))]);
  const makeCall = (cid, tn, args) => Buffer.concat([pbStr(1, cid), pbStr(2, tn), pbStr(3, JSON.stringify(args))]);

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "p1-agent-"));
  const convDir = path.join(tmp, "conversations");
  const annDir = path.join(tmp, "annotations");
  fs.mkdirSync(convDir, { recursive: true });
  fs.mkdirSync(annDir, { recursive: true });

  const execId = "11111111-1111-4111-8111-111111111111";
  const obsId = "22222222-2222-4222-8222-222222222222";
  const nowSec = Math.floor(Date.now() / 1000);

  const mkDb = (id, title, calls, mtimeOffsetMs) => {
    const p = path.join(convDir, `${id}.db`);
    const db = new DatabaseSync(p);
    db.exec("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB); CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB, step_payload BLOB);");
    db.prepare("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)").run(pbStr(3, id));
    const ins = db.prepare("INSERT INTO steps VALUES (?, 132, 3, ?, ?)");
    calls.forEach((c, i) => ins.run(i, makeMeta(nowSec - 20 + i), makeCall(`call_100${i}`, c.tool, c.args)));
    db.close();
    fs.writeFileSync(path.join(annDir, `${id}.pbtxt`), `title:"${title}"`);
    const t = new Date(Date.now() + mtimeOffsetMs);
    fs.utimesSync(p, t, t);
  };

  // Older executor calling itasca_knowledge for CMP_V02_Ding2026_v2
  mkDb(execId, "Ding Executor", [{ tool: "call_mcp_tool", args: { ServerName: "itasca-geolab-v2", ToolName: "itasca_knowledge", Arguments: { case_id: "CMP_V02_Ding2026_v2" } } }], -5000);
  // Newer read-only observer mentioning CMP_V02_Ding2026_v2 in update_focus
  mkDb(obsId, "Observer Chat", [{ tool: "update_focus", args: { focus: "Read-only audit of CMP_V02_Ding2026_v2" } }], 0);

  const picked = extractCaseAgentSignal(tmp, DatabaseSync, "CMP_V02_Ding2026_v2");
  fs.rmSync(tmp, { recursive: true, force: true });
  assert.ok(picked, "expected an agent signal");
  assert.equal(picked.id, execId, `P1: expected executor ${execId}, got ${picked.id} (${picked.role})`);
});

test("P2/P3/P4: server.mjs falls back to v2-workflow job_events; build-ui clips long pills safely; asset-lineage does not green M4 on bare lock", () => {
  assert.match(SERVER_SRC, /if not _lineage_events:[\s\S]{0,1200}FROM job_events/, "P2: PY_LIST_CASES must fallback-read job_events when lineage-events.jsonl is absent");
  assert.match(BUILD_UI_SRC, /\.tri-causal-box\s*\{[^}]*overflow:\s*hidden/, "P3: .tri-causal-box must set overflow: hidden");
  assert.match(BUILD_UI_SRC, /\.tri-causal-box\s+\.pill\s*\{[^}]*text-overflow:\s*ellipsis/, "P3: .tri-causal-box .pill must truncate long text safely");

  const al = computeAssetLineage({
    caseId: "CMP_V02_Locked_Only",
    facts: {
      is_locked: true,
      running_jobs: 0,
      files: [{ path: "outputs/paper_extraction.json", mtime_ms: Date.now(), kb: 29.0 }],
    },
  });
  const m4 = al.modules.find((m) => m.id === "monitor");
  assert.equal(m4?.status, "idle", `P4: M4 monitor must remain idle when only L1 lock is held without M3/M4 files or running jobs, got ${m4?.status}`);
});

test("P5 (Chained-Coupling): running sessions never get evicted by mtime-touched >24h DBs across server, trace-timeline, and pulse UI", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "p5-agents-"));
  const convDir = path.join(tmp, "conversations");
  const annDir = path.join(tmp, "annotations");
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

  const nowSec = Math.floor(Date.now() / 1000);
  const mkConv = (id, title, stepsSpec, touchMsOffset = 0) => {
    const p = path.join(convDir, `${id}.db`);
    const db = new DatabaseSync(p);
    db.exec("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB); CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB, step_payload BLOB);");
    db.prepare("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)").run(pbStr(3, id));
    const ins = db.prepare("INSERT INTO steps VALUES (?, 132, ?, ?, ?)");
    stepsSpec.forEach((s, i) => ins.run(i, s.status, makeMeta(s.ts), makeCall(`call_500${i}`, s.tool, s.args)));
    db.close();
    fs.writeFileSync(path.join(annDir, `${id}.pbtxt`), `title:"${title}"`);
    const t = new Date(Date.now() + touchMsOffset);
    fs.utimesSync(p, t, t);
  };

  // Create 16 stale (68h old) sim-keyword DBs whose filesystem mtimeMs was touched MORE recently than active sessions
  for (let i = 0; i < 16; i++) {
    const hex = i.toString(16).padStart(2, "0");
    mkConv(`aaaa00${hex}-0000-4000-8000-0000000000${hex}`, `Sim-Cmp-V02-V3 Old ${i}`, [
      { status: 3, ts: nowSec - 68 * 3600, tool: "update_focus", args: { focus: `CMP_V02_Old_${i} done` } },
    ], -1000 + i * 10);
  }

  // Two genuinely running sessions with slightly older filesystem mtimeMs (-5000ms) and non-GeoLab titles
  const runSimId = "bbbb0001-0000-4000-8000-000000000001";
  const runThesisId = "bbbb0002-0000-4000-8000-000000000002";
  mkConv(runSimId, "S3煤岩割理DFN与绘图路由修复", [
    { status: 3, ts: nowSec - 500, tool: "update_focus", args: { focus: "Assembling CMP_V03b_Han2022_v3 A1-A5" } },
    { status: 2, ts: nowSec - 400, tool: "run_command", args: { CommandLine: "python3 run_a1_a5.py" } },
  ], -5000);
  mkConv(runThesisId, "博士论文第四五章图件编写", [
    { status: 2, ts: nowSec - 15, tool: "run_command", args: { CommandLine: "python3 check_ocr.py" } },
  ], -4000);

  // Extract probeLocalAgents cleanly from server.mjs
  const startIdx = SERVER_SRC.indexOf("const LOCAL_AGENTS_CACHE_TTL_MS");
  const endIdx = SERVER_SRC.indexOf("\nconst MAX_STRUCTURED_BYTES", startIdx);
  assert.ok(startIdx > 0 && endIdx > startIdx, "Expected probeLocalAgents block in server.mjs");
  const probeCode = SERVER_SRC.slice(startIdx, endIdx);
  const probeLocalAgents = runInNewContext(`${probeCode}\nprobeLocalAgents;`, {
    ...traceTl,
    fsSync: fs,
    path,
    performance,
    Buffer,
    AGY_DATA_DIR: tmp,
    _DatabaseSync: DatabaseSync,
  });

  const agents = probeLocalAgents("");
  const tlDefault = buildTraceTimeline({ agyDataDir: tmp, DatabaseSyncCtor: DatabaseSync });
  const sig = extractCaseAgentSignal(tmp, DatabaseSync, "CMP_V03b_Han2022_v3");
  fs.rmSync(tmp, { recursive: true, force: true });

  assert.equal(agents.ok, true);
  assert.equal(agents.active_count, 2, `Expected both running sessions counted despite 400s age & stale DBs, got ${agents.active_count}`);
  const topIds = agents.roots.map((r) => r.id);
  assert.ok(topIds.includes(runSimId) && topIds.includes(runThesisId), `Expected both running roots in dropdown, got ${topIds.join(",")}`);
  assert.equal(agents.roots[0].id, runSimId, "Running sim session must rank #1");
  assert.equal(agents.roots[1].id, runThesisId, "Running thesis session must rank #2");
  assert.equal(agents.roots.length, 2, "Stale >24h mtime-touched DBs must be evicted when fresh roots exist");
  assert.equal(tlDefault.root_id, runThesisId, "buildTraceTimeline default root must follow real message recency, not touched mtimeMs");
  assert.equal(sig?.id, runSimId, "extractCaseAgentSignal must find running CMP_V03b session past >14 touched stale DBs");
  assert.match(PULSE_SRC, /r\.state === "running" \? "● " : ""/, "pulse.ts must visibly mark running sessions in dropdown");
});

test("P6 (Codex Red-Team Repro): CMP_/SMOKE_ short code isolation, historical status=2 non-promotion, and orphan running subagent rescue", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "p6-redteam-"));
  const convDir = path.join(tmp, "conversations");
  const annDir = path.join(tmp, "annotations");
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

  const nowSec = Math.floor(Date.now() / 1000);
  const mkConv = (id, title, stepsSpec, parentId = "", role = "") => {
    const p = path.join(convDir, `${id}.db`);
    const db = new DatabaseSync(p);
    db.exec("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB); CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB, step_payload BLOB);");
    const tmbParts = [pbStr(3, id)];
    if (parentId) tmbParts.push(pbStr(5, parentId), pbStr(6, parentId), pbBytes(8, Buffer.concat([pbStr(1, "self"), pbStr(2, role || "Sub Worker")])));
    db.prepare("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)").run(Buffer.concat(tmbParts));
    const ins = db.prepare("INSERT INTO steps VALUES (?, 132, ?, ?, ?)");
    stepsSpec.forEach((s, i) => ins.run(i, s.status, makeMeta(s.ts), makeCall(`call_600${i}`, s.tool, s.args)));
    db.close();
    if (!role) fs.writeFileSync(path.join(annDir, `${id}.pbtxt`), `title:"${title}"`);
  };

  // 1) CMP_V02 executor must NOT match CMP_V03b_Han2022_v3; V03b-titled executor must NOT be rejected
  const wrongId = "cccc0001-0000-4000-8000-000000000001";
  const rightId = "cccc0002-0000-4000-8000-000000000002";
  mkConv(wrongId, "Ding Executor", [
    { status: 3, ts: nowSec - 10, tool: "call_mcp_tool", args: { ServerName: "itasca-geolab-v2", ToolName: "itasca_knowledge", Arguments: { case_id: "CMP_V02_Ding2026_v2" } } },
  ]);
  mkConv(rightId, "V03b executor", [
    { status: 3, ts: nowSec - 20, tool: "update_focus", args: { focus: "Auditing CMP_V03b_Han2022_v3" } },
  ]);
  const sigCmp = extractCaseAgentSignal(tmp, DatabaseSync, "CMP_V03b_Han2022_v3");
  assert.equal(sigCmp?.id, rightId, `CMP_V03b must match V03b executor, not CMP_V02 executor (got ${sigCmp?.id})`);
  assert.equal(traceTl.extractCaseShortCode("RUN2_V03b_Han2022"), "V03b", "3-part custom prefix must extract V03b");
  assert.equal(traceTl.extractCaseShortCode("SMOKE_BATCH2_OGRID"), "BATCH2", "SMOKE_BATCH2 must keep BATCH2 fallback");

  // 2) Stale 68h-old DB with an old status=2 step must NOT outrank current completed executor
  const staleExecId = "cccc0003-0000-4000-8000-000000000003";
  const freshExecId = "cccc0004-0000-4000-8000-000000000004";
  mkConv(staleExecId, "V04 stale", [
    { status: 2, ts: nowSec - 68 * 3600 - 10, tool: "update_focus", args: { focus: "V04_Test stuck" } },
    { status: 3, ts: nowSec - 68 * 3600, tool: "call_mcp_tool", args: { ServerName: "itasca-geolab-v2", ToolName: "itasca_submit", Arguments: { case_id: "V04_Test" } } },
  ]);
  mkConv(freshExecId, "V04 fresh", [
    { status: 3, ts: nowSec - 30, tool: "call_mcp_tool", args: { ServerName: "itasca-geolab-v2", ToolName: "itasca_submit", Arguments: { case_id: "V04_Test" } } },
  ]);
  const sigFresh = extractCaseAgentSignal(tmp, DatabaseSync, "V04_Test");
  assert.equal(sigFresh?.id, freshExecId, `Fresh completed executor must beat 68h-old DB with historical status=2 (got ${sigFresh?.id})`);

  // 3) Orphan running subagent whose parent DB is missing/older than 24h must still surface in probeLocalAgents
  const missingParentId = "cccc0099-0000-4000-8000-000000000099";
  const orphanSubId = "cccc0005-0000-4000-8000-000000000005";
  mkConv(orphanSubId, "", [
    { status: 2, ts: nowSec - 20, tool: "run_command", args: { CommandLine: "python3 verify.py" } },
  ], missingParentId, "Orphan Active Worker");

  const startIdx = SERVER_SRC.indexOf("const LOCAL_AGENTS_CACHE_TTL_MS");
  const endIdx = SERVER_SRC.indexOf("\nconst MAX_STRUCTURED_BYTES", startIdx);
  const probeLocalAgents = runInNewContext(`${SERVER_SRC.slice(startIdx, endIdx)}\nprobeLocalAgents;`, {
    ...traceTl,
    fsSync: fs,
    path,
    performance,
    Buffer,
    AGY_DATA_DIR: tmp,
    _DatabaseSync: DatabaseSync,
  });
  const agents = probeLocalAgents("");
  fs.rmSync(tmp, { recursive: true, force: true });
  assert.ok(agents.roots.some((r) => r.id === orphanSubId), "Orphan running subagent must be promoted and not silently dropped");
  assert.ok(agents.active_count >= 1, "Orphan running subagent must count toward active_count");
});
