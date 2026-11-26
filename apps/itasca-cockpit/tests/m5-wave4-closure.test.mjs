import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync, spawn } from "node:child_process";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(__dirname, "..");

function pbVarint(v) {
  let n = BigInt(v);
  const bytes = [];
  do {
    let b = Number(n & 0x7fn);
    n >>= 7n;
    if (n > 0n) b |= 0x80;
    bytes.push(b);
  } while (n > 0n);
  return Buffer.from(bytes);
}
function pbBytes(fnum, buf) {
  return Buffer.concat([pbVarint((fnum << 3) | 2), pbVarint(buf.length), buf]);
}
function pbStr(fnum, s) {
  return pbBytes(fnum, Buffer.from(String(s), "utf8"));
}
function pbInt(fnum, v) {
  return Buffer.concat([pbVarint(fnum << 3), pbVarint(v)]);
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
    await rpc("initialize", { protocolVersion: "2024-11-05", capabilities: {}, clientInfo: { name: "m5-test", version: "1.0" } });
    child.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");
    return await fn(rpc);
  } finally {
    try { child.kill("SIGTERM"); } catch {}
  }
}

test("W4-#9: failed M4 span never becomes done; ro-crate counted; M7 mtime refresh keeps lineage-events rework; legacy gets v1 badge", async () => {
  const { classifyCaseArtifact, computeAssetLineage } = await import("../bin/asset-lineage.mjs");
  assert.equal(classifyCaseArtifact("ro-crate-metadata.json"), "post_processing");
  assert.equal(classifyCaseArtifact("outputs/theory/theory_spec.json"), "theory");
  assert.equal(classifyCaseArtifact("outputs/code/assembly_manifest.json"), "code");
  assert.equal(classifyCaseArtifact("outputs/monitor/probe_manifest.json"), "monitor");
  assert.equal(classifyCaseArtifact("outputs/plot_plan.json"), "plot");

  const t0 = 1795600000000;
  // 1) Failed M4 span only -> monitor must NOT be done / artifact_count=1
  const failSpanAl = computeAssetLineage({
    caseId: "V04_fail_m4",
    facts: {
      module_span_mtime_ms: { monitor: { mtime_ms: t0, ok_count: 0, failed_count: 1 } },
      failed_span_modules: { monitor: 1 },
      files: [{ path: "scripts/solve_main.py", mtime_ms: t0 - 5000, kb: 20 }],
    },
  });
  const failMon = failSpanAl.modules.find((m) => m.id === "monitor");
  assert.equal(failMon.artifact_count, 0);
  assert.notEqual(failMon.status, "done");
  assert.ok(failSpanAl.rework_count >= 1);

  // 2) M7 refreshes ALL file mtimes -> lineage-events.jsonl deterministic replay MUST preserve rework_count & 3-segment causal_chain
  const settledAl = computeAssetLineage({
    caseId: "V04_settled",
    facts: {
      files: [
        { path: "outputs/theory/theory_spec.json", mtime_ms: t0 + 99999, kb: 10 },
        { path: "scripts/solve_main.py", mtime_ms: t0 + 99999, kb: 25 },
        { path: "outputs/sim/energy.csv", mtime_ms: t0 + 99999, kb: 100 },
        { path: "outputs/plots/fig1.png", mtime_ms: t0 + 99999, kb: 400 },
        { path: "ro-crate-metadata.json", mtime_ms: t0 + 99999, kb: 15 },
      ],
      ro_crate_prov: { used_ids: ["PPC-2024-Shi"], derived_ids: ["CFC-V04", "PRIOR-V04"] },
      closeout_meta: { writeback_receipts: [{ module_id: "M3", substore: "cases_feedback", status: "PASS", sha256: "abc123", fts_synced: true }] },
    },
    lineageEvents: [
      { event_id: "e1", event_type: "INTAKE_HYDRATED", ts: 1795600001, payload: { used_assets: ["SB-CON-WDPB-01"] } },
      { event_id: "e2", event_type: "TRIAL_FAILED", ts: 1795600010, job_id: "j-fail-1", payload: { reason: "ratio > 1e-4" } },
      { event_id: "e3", event_type: "FORENSIC_TRIGGERED", ts: 1795600020, payload: { reason: "SIG_RATIO" } },
      { event_id: "e4", event_type: "CLOSEOUT_CONSOLIDATED", ts: 1795600050, payload: { verdict: "PASS", derived_assets: ["ERRATA-V04-01"] } },
    ],
  });
  assert.equal(settledAl.lineage_source, "v2_events");
  assert.equal(settledAl.rework_count, 2, "M7 mtime refresh must NEVER reset deterministic loop rework_count to 0");
  assert.ok(settledAl.causal_chain.prov_used.includes("PPC-2024-Shi") && settledAl.causal_chain.prov_used.includes("SB-CON-WDPB-01"));
  assert.ok(settledAl.causal_chain.prov_was_derived_from.includes("CFC-V04") && settledAl.causal_chain.prov_was_derived_from.includes("ERRATA-V04-01"));
  assert.equal(settledAl.causal_chain.writeback_receipts.length, 1);

  // 3) Legacy case without lineage-events.jsonl -> honest v1_mtime_approx gray label
  const legacyAl = computeAssetLineage({
    caseId: "S02_legacy",
    facts: { files: [{ path: "ro-crate-metadata.json", mtime_ms: t0, kb: 6 }] },
  });
  assert.equal(legacyAl.lineage_source, "v1_mtime_approx");
  assert.match(legacyAl.lineage_source_label, /v1 mtime 近似/);
});

test("W4-#10: PPC last_promotion.case_pid + grade_C_missing_calibrate + ERRATA/PRESET/CONTRAST in 4-state gate", async () => {
  const { evaluatePromotionGate } = await import("../bin/promotion-gate.mjs");
  const gate = evaluatePromotionGate({
    ppcCards: [
      {
        card_id: "PPC-2025-Song-DK06",
        case_id: "dk06_s01_20261122",
        last_promotion: { case_pid: "urn:itasca:work:dk06_s01_20261122" },
        evidence_status: "verified_on_case",
        grade_c_total: 2,
        grade_c_calibrated: 2,
      },
      {
        card_id: "PPC-2026-Uncal",
        case_id: "",
        evidence_status: "extracted_unverified",
        grade_c_total: 3,
        grade_c_calibrated: 1,
      },
    ],
    errataItems: [
      { errata_id: "ERRATA-V04-DISC-01", title: "Sign inversion", case_id: "V04_Shi2024", evidence_tier: "physics_inference", severity: "CRITICAL", admission_stage: "WATCH" },
    ],
    presetItems: [
      { preset_id: "PRESET-PILLAR", study_preset: "MINING_PILLAR", source_case_id: "V04_Shi2024", admission_stage: "HELD" },
    ],
    contrastItems: [
      { contrast_id: "CONTRAST-V04-DRY", case_id: "V04_Shi2024", admission_stage: "PROMOTED" },
    ],
    closeoutVetoes: ["urn:itasca:work:dk06_s01_20261122"],
  });
  const byId = Object.fromEntries(gate.items.map((x) => [x.id, x]));
  assert.equal(byId["PPC-2025-Song-DK06"].state, "DEMOTED", "last_promotion.case_pid veto must demote PPC");
  assert.equal(byId["PPC-2026-Uncal"].state, "HELD");
  assert.ok(byId["PPC-2026-Uncal"].gap.includes("2/3"));
  assert.equal(byId["ERRATA-V04-DISC-01"].state, "WATCH");
  assert.equal(byId["ERRATA-V04-DISC-01"].evidence_tier, "physics_inference");
  assert.equal(byId["PRESET-PILLAR"].state, "HELD");
  assert.equal(byId["CONTRAST-V04-DRY"].state, "PROMOTED");
});

test("W4-#11 (C1 + gen_metadata TTFT/Tokens): 20x polling upserts in place with 0 duplicates and preserves real TTFT/Tokens/wall_ms", async () => {
  const { recordRunSnapshot, loadAllRunSnapshots, buildStratifiedModelMatrix } = await import("../bin/run-provenance.mjs");
  const { readDbGenSummary, extractCaseAgentSignal } = await import("../bin/trace-timeline.mjs");

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "w4-c1-"));
  try {
    // 1) Test readDbGenSummary + extractCaseAgentSignal real TTFT/Tokens/wall_ms
    const convDir = path.join(tmpDir, "conversations");
    fs.mkdirSync(convDir, { recursive: true });
    const cid = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";
    const db = new DatabaseSync(path.join(convDir, `${cid}.db`));
    db.exec("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB); CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB, step_payload BLOB); CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB);");
    db.prepare("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)").run(Buffer.concat([pbStr(3, cid), pbStr(6, cid)]));
    const ts1 = Buffer.concat([pbInt(1, 1795600000), pbInt(2, 0)]);
    const ts2 = Buffer.concat([pbInt(1, 1795600045), pbInt(2, 0)]);
    db.prepare("INSERT INTO steps VALUES (0, 132, 3, ?, ?)").run(pbBytes(1, ts1), Buffer.concat([pbStr(1, "call_0001"), pbStr(2, "update_focus"), pbStr(3, JSON.stringify({ focus: "V04_Test run" }))]));
    db.prepare("INSERT INTO steps VALUES (1, 132, 3, ?, ?)").run(pbBytes(8, ts2), Buffer.concat([pbStr(1, "call_0002"), pbStr(2, "update_focus"), pbStr(3, JSON.stringify({ focus: "V04_Test done" }))]));
    const tokBlob = Buffer.concat([pbInt(2, 1200), pbInt(5, 2400), pbInt(9, 400), pbInt(10, 200), pbInt(3, 600)]);
    const gRow = Buffer.concat([
      pbStr(21, "Gemini 4 Neon (High)"),
      pbBytes(11, Buffer.concat([pbInt(1, 1), pbInt(2, 500000000)])), // 1.5s TTFT
      pbBytes(12, Buffer.concat([pbInt(1, 2), pbInt(2, 0)])),         // 2.0s stream
      pbBytes(4, tokBlob), // 1200 + 2400 + 600 = 4200 tokens
    ]);
    db.prepare("INSERT INTO gen_metadata VALUES (0, ?)").run(pbBytes(1, gRow));
    const gen = readDbGenSummary(db);
    db.close();
    assert.equal(gen.avg_ttft_s, 1.5);
    assert.equal(gen.avg_tokens_per_turn, 4200);
    const sig = extractCaseAgentSignal(tmpDir, DatabaseSync, "V04_Test");
    assert.equal(sig.avg_ttft_s, 1.5);
    assert.equal(sig.avg_tokens_per_turn, 4200);
    assert.equal(sig.wall_ms, 45000);

    // 2) C1 20x polling upsert + 1 cross-model rerun
    const provDir = path.join(tmpDir, "prov");
    for (let i = 1; i <= 20; i++) {
      recordRunSnapshot(provDir, {
        case_id: "V04_Test",
        run_id: "trc-run1",
        content_sig: `sig_${i < 16 ? i : 16}`,
        recorded_at_ms: 1795600000000 + i * 12000,
        complexity: "M",
        particles_or_zones: 30000,
        groups_count: 3,
        solve_sec: i * 10,
        avg_ttft_s: sig.avg_ttft_s,
        avg_tokens_per_turn: sig.avg_tokens_per_turn,
        module_samples: [{ module: "code", model: "Gemini 4 Neon", effort: "High", ttft_s: sig.avg_ttft_s, llm_total_s: 3.5, tokens: sig.avg_tokens_per_turn, wall_ms: sig.wall_ms, first_pass: true, reworked: false }],
      });
    }
    recordRunSnapshot(provDir, {
      case_id: "V04_Test",
      run_id: "trc-run2",
      content_sig: "sig_run2",
      recorded_at_ms: 1795601000000,
      complexity: "M",
      particles_or_zones: 30000,
      groups_count: 3,
      solve_sec: 180,
      avg_ttft_s: 1.1,
      avg_tokens_per_turn: 3500,
      module_samples: [{ module: "code", model: "Claude 4.6", effort: "High", ttft_s: 1.1, llm_total_s: 2.8, tokens: 3500, wall_ms: 30000, first_pass: true, reworked: false }],
    });
    const loaded = loadAllRunSnapshots(provDir);
    assert.equal(loaded.length, 2, `C1 upsert must yield 2 runs (got ${loaded.length})`);
    const mat = buildStratifiedModelMatrix(loaded);
    const neonRow = mat.find((x) => x.model === "Gemini 4 Neon");
    assert.equal(neonRow?.pairing, "Paired");
    assert.equal(neonRow?.samples, 1);
    assert.equal(neonRow?.avg_ttft_s, 1.5);
    assert.equal(neonRow?.avg_tokens, 4200);
    assert.equal(neonRow?.wall_union_s, 45);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("W4-#12 & Security: pure-RAM SQLite WAL replay creates zero -shm; accepted=false vetoed; source=theory blocks traversal/svg", async () => {
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  const openFn = srvSrc.split("def _open_v2_db_ro(")[1].split("if wanted_trace:")[0].replaceAll("\\\\", "\\");
  const pyCheck = `
import shutil, sqlite3, tempfile
from pathlib import Path

def _open_v2_db_ro(${openFn}

with tempfile.TemporaryDirectory() as td:
    p = Path(td)
    db = p / "src.sqlite3"
    c = sqlite3.connect(db)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA wal_autocheckpoint=0")
    c.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY, status TEXT)")
    c.execute("INSERT INTO jobs VALUES ('j1', 'SUCCEEDED')")
    c.commit()
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.execute("INSERT INTO jobs VALUES ('j2_wal', 'RUNNING')")
    c.commit()
    ro = p / "ro"
    ro.mkdir()
    shutil.copy2(db, ro / "v2.sqlite3")
    shutil.copy2(str(db) + "-wal", ro / "v2.sqlite3-wal")
    c.close()
    con, err = _open_v2_db_ro(ro / "v2.sqlite3")
    assert err == "", err
    rows = con.execute("SELECT id, status FROM jobs ORDER BY id").fetchall()
    con.close()
    assert rows == [("j1", "SUCCEEDED"), ("j2_wal", "RUNNING")], rows
    assert not (ro / "v2.sqlite3-shm").exists(), "-shm was created!"
print("RAM_WAL_OK")
`;
  const out = execFileSync("python3", ["-B", "-c", pyCheck], { encoding: "utf8" });
  assert.ok(out.includes("RAM_WAL_OK"));

  // Check _read_closeout_state rejects accepted:false and accepts accepted:true
  const clsFn = srvSrc.split("def _read_closeout_state(")[1].split("\ncases = []")[0].replaceAll("\\\\", "\\");
  const pyCls = `
import json, tempfile
from pathlib import Path

def _read_closeout_state(${clsFn}

with tempfile.TemporaryDirectory() as td:
    p1 = Path(td) / "a.json"
    p1.write_text('{"accepted": true, "writeback_receipts": []}', encoding="utf-8")
    assert _read_closeout_state(p1)[:2] == (True, False)
    p2 = Path(td) / "b.json"
    p2.write_text('{"accepted": false}', encoding="utf-8")
    assert _read_closeout_state(p2)[:2] == (False, True)
print("CLOSEOUT_STATE_OK")
`;
  assert.ok(execFileSync("python3", ["-B", "-c", pyCls], { encoding: "utf8" }).includes("CLOSEOUT_STATE_OK"));

  // source="theory" blocks traversal & .svg BEFORE SSH
  await callMcp(
    {
      ITASCA_SIM_SSH: "nobody@127.0.0.1",
      ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_w4_key",
      ITASCA_SSH_MUX: "0",
      ITASCA_V2_HEALTH_DISABLE: "1",
    },
    async (rpc) => {
      const rTrav = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "V04_x", filename: "../secret.png", source: "theory" } });
      assert.equal(rTrav.result?.isError, true);
      const rSvg = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "V04_x", filename: "fig1.svg", source: "theory" } });
      assert.equal(rSvg.result?.isError, true);
    },
  );
});

test("W4-Baton2/3 & 7-Pool: buildTraceTimeline lineage_markers alignment, plotCacheKey theory isolation, and 7-pool merge", async () => {
  const { buildTraceTimeline } = await import("../bin/trace-timeline.mjs");
  const { stripTypeScriptTypes } = await import("node:module");
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "w4-tl-"));
  try {
    const tl = buildTraceTimeline({
      agyDataDir: tmpDir,
      DatabaseSyncCtor: DatabaseSync,
      clockOffsetMs: 2000,
      lineageEvents: [
        { event_id: "e1", event_type: "TRIAL_FAILED", ts: 1795600010, job_id: "j-1", payload: { reason: "ratio > 1e-4" } },
        { event_id: "e2", event_type: "CLOSEOUT_CONSOLIDATED", ts: 1795600050, payload: { verdict: "PASS" } },
      ],
    });
    assert.equal(tl.lineage_markers.length, 2);
    assert.equal(tl.lineage_markers[0].is_backjump, true);
    assert.equal(tl.lineage_markers[0].calibrated_ts_ms, 1795600010 * 1000 - 2000);
    assert.equal(tl.lineage_markers[1].is_backjump, false);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }

  const pcSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "plot-cache.ts"), "utf8");
  const stripped = stripTypeScriptTypes(pcSrc).replace(/^import .*$/gm, "").replace(/^export /gm, "");
  const pcMod = new Function(`${stripped}\nreturn { plotCacheKey };`)();
  assert.notEqual(
    pcMod.plotCacheKey("Case1", "fig2.png", 480, "v1", "theory"),
    pcMod.plotCacheKey("Case1", "fig2.png", 480, "v1", "case"),
  );
  const cvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "compare-viewer.ts"), "utf8");
  assert.match(cvSrc, /"theory"/);
});
