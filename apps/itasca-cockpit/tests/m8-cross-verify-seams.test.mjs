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
import os from "node:os";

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
