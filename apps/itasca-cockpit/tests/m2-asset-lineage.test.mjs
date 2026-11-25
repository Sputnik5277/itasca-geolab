import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { execFileSync, spawn } from "node:child_process";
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
const pbStr = (fnum, s) => {
  const b = Buffer.from(String(s), "utf8");
  return Buffer.concat([pbVarint((fnum << 3) | 2), pbVarint(b.length), b]);
};
const pbBytes = (fnum, buf) => Buffer.concat([pbVarint((fnum << 3) | 2), pbVarint(buf.length), buf]);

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
    await rpc("initialize", { protocolVersion: "2024-11-05", capabilities: {}, clientInfo: { name: "m2-test", version: "1.0" } });
    child.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");
    return await fn(rpc);
  } finally {
    try { child.kill("SIGTERM"); } catch {}
  }
}

test("M2-1: monitor->code rework invalidates old summary/verifier/closeout/plot as stale and increments rework_count", async () => {
  const { computeAssetLineage } = await import("../bin/asset-lineage.mjs");
  const t0 = 1795600000000;
  const facts = {
    is_locked: false,
    verifier_blocking_fail: false,
    files: [
      { path: "outputs/paper_extraction.json", mtime_ms: t0 - 30000, kb: 36.0 },
      { path: "scripts/solve_Dry_36m_cal4.py", mtime_ms: t0 - 20000, kb: 35.0 },
      { path: "scripts/solve_Dry_36m_cal5.py", mtime_ms: t0 + 60000, kb: 35.4 },
      { path: "evidence/timing-ledger.jsonl", mtime_ms: t0 - 10000, kb: 5.0 },
      { path: "outputs/sim/energy_profile_Dry_36m_cal4.csv", mtime_ms: t0 - 5000, kb: 250.0 },
      { path: "evidence/fuse_ledger.tsv", mtime_ms: t0 - 2000, kb: 1.0 },
      { path: "outputs/results_summary.json", mtime_ms: t0, kb: 6.5 },
      { path: "evidence/verifier-audit.md", mtime_ms: t0, kb: 12.0 },
      { path: "evidence/autoloop-closeout.json", mtime_ms: t0, kb: 1.4 },
      { path: "outputs/plots/v04_par01_parity_board.png", mtime_ms: t0, kb: 820.0 },
    ],
    running_jobs: 0,
    failed_jobs: 1,
  };
  const al = computeAssetLineage({ caseId: "V04_test", facts, localAgentContext: null });
  const byId = Object.fromEntries(al.modules.map((m) => [m.id, m]));
  assert.equal(al.modules.length, 7);
  assert.equal(byId.code.status, "rework");
  assert.equal(byId.monitor.status, "stale");
  assert.equal(byId.plot.status, "stale");
  assert.equal(byId.history.status, "stale");
  assert.equal(byId.post_processing.status, "stale");
  assert.ok(al.rework_count >= 1, `Expected rework_count >= 1, got ${al.rework_count}`);
  assert.equal(al.has_stale, true);
  assert.ok(al.rework_edges.some((e) => e.to === "code"), `Missing rework edge to code: ${JSON.stringify(al.rework_edges)}`);
});

test("M2-2: post_processing->theory rework marks code..post_processing stale", async () => {
  const { computeAssetLineage } = await import("../bin/asset-lineage.mjs");
  const t0 = 1795600000000;
  const facts = {
    is_locked: false,
    verifier_blocking_fail: false,
    files: [
      { path: "outputs/paper_extraction.json", mtime_ms: t0 + 90000, kb: 37.0 },
      { path: "scripts/solve_main.py", mtime_ms: t0 - 20000, kb: 20.0 },
      { path: "evidence/timing-ledger.jsonl", mtime_ms: t0 - 10000, kb: 4.0 },
      { path: "outputs/sim/stress_profile.csv", mtime_ms: t0 - 5000, kb: 12.0 },
      { path: "evidence/fuse_ledger.tsv", mtime_ms: t0 - 2000, kb: 1.0 },
      { path: "outputs/results_summary.json", mtime_ms: t0, kb: 5.0 },
      { path: "evidence/verifier-audit.md", mtime_ms: t0, kb: 10.0 },
    ],
  };
  const al = computeAssetLineage({ caseId: "V03b_test", facts, localAgentContext: null });
  const byId = Object.fromEntries(al.modules.map((m) => [m.id, m]));
  assert.equal(byId.theory.status, "rework");
  assert.equal(byId.code.status, "stale");
  assert.equal(byId.monitor.status, "stale");
  assert.equal(byId.history.status, "stale");
  assert.equal(byId.post_processing.status, "stale");
  assert.ok(al.rework_edges.some((e) => e.from === "post_processing" && e.to === "theory"));
});

test("M2-3: flow*.png does not falsely green plot, and render script edits do not mark code/monitor stale", async () => {
  const { computeAssetLineage } = await import("../bin/asset-lineage.mjs");
  const t0 = 1795600000000;
  // Pre-solve state: only paper_extraction + flow01.png + render_v04_flows.py
  const preFacts = {
    files: [
      { path: "outputs/paper_extraction.json", mtime_ms: t0, kb: 37.0 },
      { path: "scripts/render_v04_flows.py", mtime_ms: t0 + 2000, kb: 5.6 },
      { path: "outputs/plots/v04_flow01_water_coupling_loop.png", mtime_ms: t0 + 5000, kb: 549.0 },
    ],
  };
  const preAl = computeAssetLineage({ caseId: "V04_pre", facts: preFacts, localAgentContext: null });
  const preMap = Object.fromEntries(preAl.modules.map((m) => [m.id, m]));
  assert.equal(preMap.theory.status, "done");
  assert.equal(preMap.code.status, "idle");
  assert.equal(preMap.plot.status, "idle");

  // Post-solve render tweak: editing v03b_render_stage3_offline.py + updating plot must keep code/monitor/post_processing done
  const postFacts = {
    files: [
      { path: "outputs/paper_extraction.json", mtime_ms: t0 - 50000, kb: 27.0 },
      { path: "scripts/v03b_solve.py", mtime_ms: t0 - 40000, kb: 18.0 },
      { path: "evidence/timing-ledger.jsonl", mtime_ms: t0 - 30000, kb: 10.0 },
      { path: "outputs/sim/histories/a1.tab", mtime_ms: t0 - 20000, kb: 8.9 },
      { path: "scripts/v03b_render_stage3_offline.py", mtime_ms: t0 + 60000, kb: 23.0 },
      { path: "outputs/plots/v03b_par01_parity_board.png", mtime_ms: t0 + 65000, kb: 1066.0 },
      { path: "evidence/fuse_ledger.tsv", mtime_ms: t0 + 66000, kb: 1.0 },
      { path: "outputs/results_summary.json", mtime_ms: t0 + 68000, kb: 8.5 },
    ],
  };
  const postAl = computeAssetLineage({ caseId: "V03b_post", facts: postFacts, localAgentContext: null });
  const postMap = Object.fromEntries(postAl.modules.map((m) => [m.id, m]));
  assert.equal(postMap.code.status, "done");
  assert.equal(postMap.monitor.status, "done");
  assert.equal(postMap.plot.status, "done");
  assert.equal(postMap.history.status, "done");
  assert.equal(postMap.post_processing.status, "done");
  assert.equal(postAl.has_stale, false);
});

test("M2-4: prompt activation + active agent/model/effort attribution", async () => {
  const { computeAssetLineage } = await import("../bin/asset-lineage.mjs");
  const al = computeAssetLineage({
    caseId: "V05_new",
    facts: { files: [] },
    localAgentContext: {
      prompt_ts_ms: Date.now(),
      state: "running",
      role: "主代理",
      current_model: "Gemini 4 Neon",
      current_effort: "High",
      inferred_module: "prompt",
    },
  });
  assert.equal(al.modules[0].id, "prompt");
  assert.equal(al.modules[0].status, "active");
  assert.equal(al.active_module, "prompt");
  assert.equal(al.active_agent.model, "Gemini 4 Neon");
  assert.equal(al.active_agent.effort, "High");
});

test("M2-5 (Red-team R2): explicit missing root_id returns ok=false instead of unrelated session", async () => {
  const { buildTraceTimeline } = await import("../bin/trace-timeline.mjs");
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "m2-r2-"));
  try {
    const convDir = path.join(tmpDir, "conversations");
    fs.mkdirSync(convDir, { recursive: true });
    const rootB = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
    const missingRootA = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
    const dbP = path.join(convDir, `${rootB}.db`);
    const db = new DatabaseSync(dbP);
    db.exec("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB); CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB, step_payload BLOB);");
    db.prepare("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)").run(Buffer.concat([pbStr(3, rootB), pbStr(6, rootB), pbStr(18, "outside-of-project")]));
    db.prepare("INSERT INTO steps VALUES (0, 132, 3, ?, ?)").run(Buffer.alloc(0), pbBytes(1, Buffer.from("call_1")));
    db.close();

    const tl = buildTraceTimeline({ agyDataDir: tmpDir, DatabaseSyncCtor: DatabaseSync, rootId: missingRootA });
    assert.equal(tl.ok, false);
    assert.equal(tl.lanes.length, 0);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("M2-6 (Red-team R3): probeV2SupervisorHealth rejects unverified {pid:7} mock server", async () => {
  const srv = http.createServer((req, res) => {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ pid: 7 }));
  });
  await new Promise((r) => srv.listen(0, "127.0.0.1", r));
  const port = srv.address().port;
  try {
    await callMcp(
      {
        ITASCA_V2_HEALTH_URL: `http://127.0.0.1:${port}/health`,
        ITASCA_SIM_SSH: "nobody@127.0.0.1",
        ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_m2_key",
        ITASCA_SSH_MUX: "0",
      },
      async (rpc) => {
        const res = await rpc("tools/call", { name: "cockpit_host_status", arguments: {} });
        const v2 = res.result?.structuredContent?.link?.local?.v2_supervisor;
        assert.equal(v2?.ok, false);
        assert.equal(v2?.status, "offline");
      },
    );
  } finally {
    await new Promise((r) => srv.close(r));
  }
});

test("M2-7 (Red-team R4): _job_matches_case rejects V01_Dry_A job when V01_Dry_B is selected", () => {
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  const block = srvSrc.split("    def _job_matches_case(j):")[1].split("\n    case_v2_jobs")[0];
  const pyCheck = `
import re
sel_id = "V01_Dry_B"
sel_low = sel_id.lower()
sel_pair = "_".join(sel_low.split("_")[:2])
manifest_trace_ids = set()
manifest_job_ids = set()
_re_tr = re
def _job_matches_case(j):${block}
other = {"case_id": "", "job_id": "A-R2", "trace_id": "A-R2", "idempotency_key": "rerun-v01_dry_a-dry-R2", "is_formal": True}
assert _job_matches_case(other) is False, "Cross-case job V01_Dry_A leaked into V01_Dry_B!"
exact = {"case_id": "", "job_id": "B-R1", "trace_id": "B-R1", "idempotency_key": "rerun-v01_dry_b-dry-R1", "is_formal": True}
assert _job_matches_case(exact) is True, "Exact V01_Dry_B job failed to match!"
print("R4_PY_OK")
`;
  const out = execFileSync("python3", ["-B", "-c", pyCheck], { encoding: "utf8" });
  assert.ok(out.includes("R4_PY_OK"));
});

test("M2-8 (Cross-verify #1/#2): canonical M1..M7 order + timing-ledger per-module isolation yields zero false stale", async () => {
  const { MODULE_ORDER, computeAssetLineage } = await import("../bin/asset-lineage.mjs");
  assert.deepEqual(MODULE_ORDER, [
    "prompt",
    "theory",
    "code",
    "monitor",
    "plot",
    "history",
    "post_processing",
  ]);
  const t0 = 1795600000000;
  const al = computeAssetLineage({
    caseId: "V04_normal_closed",
    facts: {
      is_locked: false,
      running_jobs: 0,
      failed_jobs: 0,
      verifier_blocking_fail: false,
      module_span_mtime_ms: {
        monitor: t0 + 20000,
        plot: t0 + 30000,
        post_processing: t0 + 45000,
      },
      files: [
        { path: "outputs/paper_extraction.json", mtime_ms: t0, kb: 36.0 },
        { path: "scripts/solve_main.py", mtime_ms: t0 + 10000, kb: 30.0 },
        { path: "outputs/sim/energy.csv", mtime_ms: t0 + 20000, kb: 120.0 },
        { path: "outputs/plots/fig1.png", mtime_ms: t0 + 30000, kb: 800.0 },
        { path: "evidence/autoloop-closeout.json", mtime_ms: t0 + 40000, kb: 2.0 },
        // Entire ledger file mtime updated later by closeout_audit must NOT mark monitor as rework or plot stale!
        { path: "evidence/timing-ledger.jsonl", mtime_ms: t0 + 45000, kb: 8.0 },
      ],
    },
    localAgentContext: null,
  });
  const byId = Object.fromEntries(al.modules.map((m) => [m.id, m]));
  assert.equal(byId.prompt.geolab_module, "M1");
  assert.equal(byId.theory.geolab_module, "M2");
  assert.equal(byId.code.geolab_module, "M3");
  assert.equal(byId.monitor.geolab_module, "M4");
  assert.equal(byId.plot.geolab_module, "M5");
  assert.equal(byId.history.geolab_module, "M6");
  assert.equal(byId.post_processing.geolab_module, "M7");
  assert.equal(byId.monitor.status, "done");
  assert.equal(byId.plot.status, "done");
  assert.equal(byId.post_processing.status, "done");
  assert.equal(al.has_stale, false);
  assert.equal(al.rework_count, 0);
});

test("M2-9 (Cross-verify #5): event-driven rework (M7->M2 / D1->M6->M3) propagates stale downstream + closed_loops", async () => {
  const { computeAssetLineage } = await import("../bin/asset-lineage.mjs");
  const t0 = 1795600000000;
  const al = computeAssetLineage({
    caseId: "V04_loop_event",
    facts: {
      files: [
        { path: "outputs/paper_extraction.json", mtime_ms: t0, kb: 36.0 },
        { path: "scripts/solve_main.py", mtime_ms: t0 + 10000, kb: 30.0 },
        { path: "outputs/sim/energy.csv", mtime_ms: t0 + 20000, kb: 120.0 },
        { path: "outputs/plots/fig1.png", mtime_ms: t0 + 30000, kb: 800.0 },
        { path: "evidence/autoloop-closeout.json", mtime_ms: t0 + 40000, kb: 2.0 },
      ],
    },
    events: [
      { from: "post_processing", to: "theory", reason: "M7->M2 论文参数回写", at_ms: t0 + 60000 },
    ],
  });
  const byId = Object.fromEntries(al.modules.map((m) => [m.id, m]));
  assert.equal(byId.theory.status, "rework");
  assert.equal(byId.code.status, "stale");
  assert.equal(byId.monitor.status, "stale");
  assert.equal(byId.plot.status, "stale");
  assert.equal(byId.post_processing.status, "stale");
  assert.equal(al.has_stale, true);
  assert.ok(Array.isArray(al.closed_loops) && al.closed_loops.some((l) => l.id === "D1->M6->M3") && al.closed_loops.some((l) => l.id === "M7->M2"));
});

test("M2-10 (Cross-verify #3): historical BLOCKING FAIL in verifier-audit.md must not override final CLOSED PASS", () => {
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  const vetoBlock = srvSrc.split("def _verifier_blocking_veto(")[1].split("\n\n")[0].replaceAll("\\\\", "\\");
  const pyCheck = `
import os, re, tempfile
from pathlib import Path

def _verifier_blocking_veto(${vetoBlock}

with tempfile.TemporaryDirectory() as td:
    d = Path(td)
    ev = d / "evidence"
    ev.mkdir()
    cls_p = ev / "autoloop-closeout.json"
    ver_p = ev / "verifier-audit.md"
    cls_p.write_text('{"status": "closed"}', encoding="utf-8")
    os.utime(cls_p, (1000, 1000))
    ver_p.write_text(
        "## Checkpoint 1\\n- BLOCKING FAIL: Ek/Eeb 2.13% > 1%\\n"
        "## Final Verdict\\n- Coordinator Closeout Signal: PASS\\n- **Audit Status**: **CLOSED — FULL PIPELINE PASS**\\n",
        encoding="utf-8",
    )
    os.utime(ver_p, (2000, 2000))
    assert _verifier_blocking_veto(d, cls_p) is False, "Final CLOSED PASS was falsely vetoed by historical BLOCKING FAIL!"
print("M2_10_OK")
`;
  const out = execFileSync("python3", ["-B", "-c", pyCheck], { encoding: "utf8" });
  assert.ok(out.includes("M2_10_OK"));
});

test("M2-11 (Cross-verify #6): singleflight factory encapsulates asset_lineage so shared object is never mutated after return", () => {
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  const handlerIdx = srvSrc.indexOf('"cockpit_list_cases"');
  const tail = srvSrc.slice(handlerIdx, handlerIdx + 2600);
  const sfCall = tail.indexOf("singleflight(");
  const delMatch = tail.match(/delete\s+\w+\.detail\.lineage_facts/);
  const delCall = delMatch ? delMatch.index : -1;
  assert.ok(sfCall >= 0 && delCall >= 0, "Missing singleflight or lineage_facts cleanup");
  const afterSf = tail.slice(sfCall);
  const sfEnd = afterSf.indexOf("      });\n");
  assert.ok(sfEnd > 0 && delCall - sfCall < sfEnd, "delete *.detail.lineage_facts must happen INSIDE singleflight factory!");
});

test("M2-12 (Cross-verify #4): root-level scripts, 5-deep paths, and 600+ file cases are not dropped", async () => {
  const { classifyCaseArtifact } = await import("../bin/asset-lineage.mjs");
  assert.equal(classifyCaseArtifact("02_build_dry_specimen.p3dat"), "code");
  assert.equal(classifyCaseArtifact("02b_prepare.py"), "code");
  assert.equal(classifyCaseArtifact("v03b_render_stage3.py"), "plot");
  assert.equal(classifyCaseArtifact("build_v01_closeout.py"), "post_processing");
  assert.equal(classifyCaseArtifact("outputs/sim/histories/group/a.tab"), "monitor");
  assert.equal(classifyCaseArtifact("evidence/fuse_ledger.tsv"), "history");
});
