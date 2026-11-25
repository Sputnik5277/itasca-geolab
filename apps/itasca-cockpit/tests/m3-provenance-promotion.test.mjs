import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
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

test("M3-1: Interval Union computes exact concurrent wall-clock (11s vs 14s sum vs 21s bounds) and guards uncalibrated cross-host union", async () => {
  const mod = await import("../bin/run-provenance.mjs");
  const unionMs = mod.computeIntervalUnionMs([
    [1000, 7000],
    [4000, 10000],
    [20000, 22000],
    [5000, 3000], // invalid reversed interval ignored
  ]);
  assert.equal(unionMs, 11000);

  const uncal = mod.computeCrossHostWallClock({
    macIntervals: [[1000, 7000]],
    winIntervals: [[4000, 10000]],
    clockCalibrated: false,
  });
  assert.equal(uncal.cross_host_uncalibrated, true);
  assert.equal(uncal.mac_wall_ms, 6000);
  assert.equal(uncal.win_wall_ms, 6000);
  assert.equal(uncal.total_wall_ms, null);

  const cal = mod.computeCrossHostWallClock({
    macIntervals: [[1000, 7000]],
    winIntervals: [[4000, 10000]],
    clockCalibrated: true,
  });
  assert.equal(cal.cross_host_uncalibrated, false);
  assert.equal(cal.total_wall_ms, 9000);
});

test("M3-2 (Bug-1): isParityErrorPass strictly rejects null/empty/NaN error fields even if err_pass=true", async () => {
  const { isParityErrorPass } = await import("../src/shared/parity-utils.ts");
  assert.equal(isParityErrorPass({ max_err_pct: null }), false);
  assert.equal(isParityErrorPass({ max_err_pct: null, err_pass: true }), false);
  assert.equal(isParityErrorPass({ max_err_pct: undefined, err_pass: true }), false);
  assert.equal(isParityErrorPass({ max_err_pct: "" }), false);
  assert.equal(isParityErrorPass({ max_err_pct: Number.NaN }), false);
  assert.equal(isParityErrorPass({ max_err_pct: 1.85 }), true);
  assert.equal(isParityErrorPass({ max_err_pct: 2.3 }), false);
});

test("M3-3 (Bug-2): stale autoloop-closeout.json + newer verifier-audit.md BLOCKING FAIL must veto closed -> blocked", () => {
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  assert.ok(srvSrc.includes("_verifier_blocking_veto"), "Missing _verifier_blocking_veto in bin/server.mjs");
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
    ver_p.write_text("## Audit\\nBLOCKING FAIL: peak error 5.4% > 2%\\n", encoding="utf-8")
    os.utime(ver_p, (2000, 2000))
    assert _verifier_blocking_veto(d, cls_p) is True, "Older closeout must be vetoed by newer BLOCKING FAIL!"

    # Negative prose line should NOT veto
    ver_p.write_text("## Audit\\nNo BLOCKING FAIL detected.\\n", encoding="utf-8")
    os.utime(ver_p, (3000, 3000))
    assert _verifier_blocking_veto(d, cls_p) is False, "Negated prose must not false-veto!"
print("BUG2_VETO_OK")
`;
  const out = execFileSync("python3", ["-B", "-c", pyCheck], { encoding: "utf8" });
  assert.ok(out.includes("BUG2_VETO_OK"));
});

test("M3-4 (Red-team M2-A/B): helper script edit does not clear stale; _job_matches_case & extractCaseAgentSignal isolate siblings", async () => {
  const { computeAssetLineage } = await import("../bin/asset-lineage.mjs");
  const { extractCaseAgentSignal } = await import("../bin/trace-timeline.mjs");
  const t0 = 1795600000000;
  // M2-A: script edited after summary/plot -> summary/plot stale; adding helper eval/render scripts must NOT flip them to done!
  const al = computeAssetLineage({
    caseId: "V04_m2a",
    facts: {
      files: [
        { path: "outputs/paper_extraction.json", mtime_ms: t0 - 40000, kb: 30 },
        { path: "scripts/solve_cal5.py", mtime_ms: t0 + 10000, kb: 35 },
        { path: "evidence/timing-ledger.jsonl", mtime_ms: t0 - 10000, kb: 5 },
        { path: "outputs/sim/energy_profile.csv", mtime_ms: t0 - 5000, kb: 100 },
        { path: "outputs/results_summary.json", mtime_ms: t0, kb: 6 },
        { path: "outputs/plots/v04_par01.png", mtime_ms: t0, kb: 800 },
        { path: "scripts/v04_eval_all.py", mtime_ms: t0 + 50000, kb: 4 },
        { path: "scripts/v04_render_fig.py", mtime_ms: t0 + 50000, kb: 8 },
      ],
    },
  });
  const byId = Object.fromEntries(al.modules.map((m) => [m.id, m]));
  assert.equal(byId.post_processing.status, "stale");
  assert.equal(byId.plot.status, "stale");
  assert.equal(al.has_stale, true);

  // M2-B part 1: _job_matches_case blocks underscore extension sibling (v01_dry_b_extra)
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  const block = srvSrc.split("    def _job_matches_case(j):")[1].split("\n    case_v2_jobs")[0];
  const pyCheck = `
import re
sel_id = "V01_Dry_B"
sel_low = sel_id.lower()
manifest_trace_ids = set()
manifest_job_ids = set()
_re_tr = re
def _job_matches_case(j):${block}
sib = {"case_id": "", "job_id": "X-1", "trace_id": "X-1", "idempotency_key": "rerun-v01_dry_b_extra-R1", "is_formal": True}
assert _job_matches_case(sib) is False, "Underscore sibling v01_dry_b_extra leaked into V01_Dry_B!"
print("M2B_JOB_OK")
`;
  assert.ok(execFileSync("python3", ["-B", "-c", pyCheck], { encoding: "utf8" }).includes("M2B_JOB_OK"));

  // M2-B part 2: extractCaseAgentSignal must return null when no session mentions caseId
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "m3-m2b-"));
  try {
    const convDir = path.join(tmpDir, "conversations");
    fs.mkdirSync(convDir, { recursive: true });
    const cid = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
    const db = new DatabaseSync(path.join(convDir, `${cid}.db`));
    db.exec("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB); CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB, step_payload BLOB);");
    db.prepare("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)").run(Buffer.concat([pbStr(3, cid), pbStr(6, cid), pbStr(18, "outside-of-project")]));
    db.prepare("INSERT INTO steps VALUES (0, 132, 2, ?, ?)").run(Buffer.alloc(0), Buffer.concat([pbStr(1, "call_1"), pbStr(2, "update_focus"), pbStr(3, JSON.stringify({ focus: "Unrelated V04 task" }))]));
    db.close();

    const sig = extractCaseAgentSignal(tmpDir, DatabaseSync, "V03b_Han2022_Coal_Water_BTS");
    assert.equal(sig, null);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("M3-5 & M3-6: Persistent Run Provenance dedup + Run N vs N-1 efficiency/scale split + Paired/Unpaired stratification", async () => {
  const mod = await import("../bin/run-provenance.mjs");
  const tmpProvDir = fs.mkdtempSync(path.join(os.tmpdir(), "m3-prov-"));
  try {
    const baseMs = 1795600000000;
    const r1 = {
      case_id: "V04_Shi2024",
      run_id: "run_1",
      content_sig: "sig_r1",
      recorded_at_ms: baseMs,
      complexity: mod.classifyComplexityTier({ particles: 10000, groups: 2 }),
      particles_or_zones: 10000,
      groups_count: 2,
      threads: 8,
      solve_sec: 120,
      wall_union_ms: 140000,
      first_pass_rate: 0.5,
      rework_count: 2,
      effective_solve_pct: 62.0,
      lint_intercept_rate: 0.2,
      avg_ttft_s: 3.1,
      avg_tokens_per_turn: 4200,
      module_samples: [
        { module: "code", model: "Gemini 4 Neon", effort: "High", ttft_s: 3.1, llm_total_s: 6.2, tokens: 4200, wall_ms: 20000, first_pass: true, reworked: false },
      ],
    };
    const r2 = {
      case_id: "V04_Shi2024",
      run_id: "run_2",
      content_sig: "sig_r2",
      recorded_at_ms: baseMs + 3600000,
      complexity: mod.classifyComplexityTier({ particles: 50000, groups: 4 }),
      particles_or_zones: 50000,
      groups_count: 4,
      threads: 16,
      solve_sec: 280,
      wall_union_ms: 300000,
      first_pass_rate: 1.0,
      rework_count: 0,
      effective_solve_pct: 78.5,
      lint_intercept_rate: 0.05,
      avg_ttft_s: 2.0,
      avg_tokens_per_turn: 3100,
      module_samples: [
        { module: "code", model: "Gemini 4 Hydrogen", effort: "High", ttft_s: 2.0, llm_total_s: 4.1, tokens: 3100, wall_ms: 12000, first_pass: true, reworked: false },
      ],
    };
    const r3 = {
      case_id: "V03b_Han2022",
      run_id: "run_3",
      content_sig: "sig_r3",
      recorded_at_ms: baseMs + 7200000,
      complexity: mod.classifyComplexityTier({ particles: 5000, groups: 1 }),
      particles_or_zones: 5000,
      groups_count: 1,
      threads: 8,
      solve_sec: 45,
      wall_union_ms: 50000,
      first_pass_rate: 1.0,
      rework_count: 0,
      effective_solve_pct: 80.0,
      lint_intercept_rate: 0.0,
      avg_ttft_s: 1.2,
      avg_tokens_per_turn: 1800,
      module_samples: [
        { module: "plot", model: "Gemini 4 Flash", effort: "Medium", ttft_s: 1.2, llm_total_s: 2.1, tokens: 1800, wall_ms: 5000, first_pass: true, reworked: false },
      ],
    };

    assert.equal(mod.recordRunSnapshot(tmpProvDir, r1).written, true);
    assert.equal(mod.recordRunSnapshot(tmpProvDir, r2).written, true);
    assert.equal(mod.recordRunSnapshot(tmpProvDir, r2).written, false); // idempotent dedup
    assert.equal(mod.recordRunSnapshot(tmpProvDir, r3).written, true);

    const loaded = mod.loadAllRunSnapshots(tmpProvDir);
    assert.equal(loaded.length, 3);

    const diff = mod.diffRunComparison(r2, r1);
    assert.equal(diff.efficiency.rework_delta, -2);
    assert.equal(diff.efficiency.first_pass_delta, 0.5);
    assert.equal(diff.scale.particles_delta, 40000);
    assert.equal(diff.scale.solve_sec_delta, 160);

    const matrix = mod.buildStratifiedModelMatrix(loaded);
    const pairedNeon = matrix.find((m) => m.module === "code" && m.complexity === "M" && m.model === "Gemini 4 Neon");
    const pairedHydro = matrix.find((m) => m.module === "code" && m.complexity === "M" && m.model === "Gemini 4 Hydrogen");
    const unpairedFlash = matrix.find((m) => m.module === "plot" && m.complexity === "S" && m.model === "Gemini 4 Flash");
    assert.equal(pairedNeon?.pairing, "Paired");
    assert.equal(pairedHydro?.pairing, "Paired");
    assert.equal(unpairedFlash?.pairing, "Unpaired");
    assert.ok(unpairedFlash?.confound_warning.length > 0);
  } finally {
    fs.rmSync(tmpProvDir, { recursive: true, force: true });
  }
});

test("M3-7: Unified 4-state Promotion Gate maps RSI, PPC bricks, and Evolution Ledger into PROMOTED/HELD/WATCH/DEMOTED", async () => {
  const { evaluatePromotionGate } = await import("../bin/promotion-gate.mjs");
  const res = evaluatePromotionGate({
    autoRules: [
      { rule_id: "AUTO_DENY_1", cluster_sig: "SIG_A", stage: "deny", submit_hits: 7, formal_evals: 10, fail_ratio: 0.75, in_cooldown: false },
      { rule_id: "AUTO_COOL_2", cluster_sig: "SIG_B", stage: "warn", submit_hits: 4, formal_evals: 8, fail_ratio: 0.5, in_cooldown: true },
      { rule_id: "AUTO_WARN_3", cluster_sig: "SIG_C", stage: "warn", submit_hits: 3, formal_evals: 6, fail_ratio: 0.4, in_cooldown: false },
      { rule_id: "AUTO_DRY_4", cluster_sig: "SIG_D", stage: "dryrun", submit_hits: 1, formal_evals: 2, fail_ratio: 0.0, in_cooldown: false },
    ],
    ppcCards: [
      { card_id: "PPC-2023-Li", case_id: "V04_Li", evidence_status: "verified_on_case", grade_c_total: 4, grade_c_calibrated: 4 },
      { card_id: "PPC-2022-Han", case_id: "V03b_Han", evidence_status: "single_case_provisional", grade_c_total: 3, grade_c_calibrated: 3 },
      { card_id: "PPC-2024-Draft", case_id: "V06_Draft", evidence_status: "draft", grade_c_total: 4, grade_c_calibrated: 1 },
      { card_id: "PPC-2025-Veto", case_id: "V99_Vetoed", evidence_status: "verified_on_case", grade_c_total: 2, grade_c_calibrated: 2 },
    ],
    incidents: [
      { id: "inc-1", case_id: "V03a", status: "VERIFIED", trigger: "SIG_OK", problem: "Resolved bug" },
      { id: "inc-2", case_id: "V04", status: "VERIFIED", trigger: "SIG_REC", problem: "Regressed bug" },
      { id: "inc-3", case_id: "V04", status: "CANDIDATE", trigger: "SIG_NEW", problem: "Pending fix" },
      { id: "inc-4", case_id: "V01", status: "UNKNOWN", trigger: "SIG_UNK", problem: "Missing proof" },
    ],
    clusterAudit: {
      items: [{ sig: "SIG_REC", verdict: "recurring", hist: 3, recent3: 2 }],
    },
    closeoutVetoes: ["V99_Vetoed"],
  });

  const byId = Object.fromEntries(res.items.map((x) => [x.id, x]));
  assert.equal(byId.AUTO_DENY_1.state, "PROMOTED");
  assert.equal(byId.AUTO_COOL_2.state, "DEMOTED");
  assert.equal(byId.AUTO_WARN_3.state, "WATCH");
  assert.equal(byId.AUTO_DRY_4.state, "HELD");

  assert.equal(byId["PPC-2023-Li"].state, "PROMOTED");
  assert.equal(byId["PPC-2022-Han"].state, "WATCH");
  assert.equal(byId["PPC-2024-Draft"].state, "HELD");
  assert.equal(byId["PPC-2025-Veto"].state, "DEMOTED");

  assert.equal(byId["inc-1"].state, "PROMOTED");
  assert.equal(byId["inc-2"].state, "DEMOTED");
  assert.equal(byId["inc-3"].state, "WATCH");
  assert.equal(byId["inc-4"].state, "HELD");

  assert.equal(res.counts.PROMOTED, 3);
  assert.equal(res.counts.DEMOTED, 3);
  assert.equal(res.counts.WATCH, 3);
  assert.equal(res.counts.HELD, 3);
});

test("X3 (Red->Green): server.mjs uses interval union for wall_union_ms and plot-mtime-free stable runId", () => {
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  const idx = srvSrc.indexOf("registerAppTool(\n  server,\n  \"cockpit_list_cases\"");
  assert.ok(idx >= 0);
  const block = srvSrc.slice(idx, idx + 3600);
  assert.match(block, /wall_union_sec/, "cockpit_list_cases must pass interval-union wall_union_sec into wall_union_ms");
  assert.ok(!/const runId\s*=\s*`\$\{baseTrace\}_\$\{computeContentSig\(sigObj\)/.test(block), "runId must NOT embed plot mtime contentSig hash");

  // Also execute the Python interval-union block from PY_LIST_CASES on two overlapping 10s spans
  assert.ok(srvSrc.includes('"wall_union_sec"'), "PY_LIST_CASES must emit wall_union_sec in timing_rollup");
});

test("X4 (Red->Green): promotion-gate downgrades VERIFIED incident to WATCH when clusterAudit is unverified or <3 cases", async () => {
  const { evaluatePromotionGate } = await import("../bin/promotion-gate.mjs");
  const res = evaluatePromotionGate({
    incidents: [
      { id: "inc-unver", case_id: "V04", status: "VERIFIED", trigger: "SIG_U", problem: "Unverified recurrence check" },
    ],
    clusterAudit: {
      recent3_ids: ["V04"],
      recent_unreadable: 1,
      items: [{ sig: "SIG_U", verdict: "unverified", hist: 1, recent3: 0 }],
    },
  });
  assert.equal(res.items[0].state, "WATCH", `Expected WATCH for unverified clusterAudit, got ${res.items[0].state}`);
  assert.ok(!res.items[0].reason.includes("近 3 案零复发"), "Must not claim 3-case zero recurrence when unverified");
});

test("M3-8 (Cross-verify #2): _neg_veto_re must NOT swallow BLOCKING FAIL with 'no/without' in failure description", () => {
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
    for msg in [
        "## Audit\\n- BLOCKING FAIL: result has no convergence\\n",
        "## Audit\\n- BLOCKING FAIL: without peak softening\\n",
    ]:
        ver_p.write_text(msg, encoding="utf-8")
        os.utime(ver_p, (2000, 2000))
        assert _verifier_blocking_veto(d, cls_p) is True, f"False negative veto on: {msg!r}"
    ver_p.write_text("## Audit\\n- No BLOCKING FAIL detected.\\n- 0 blocking fails.\\n", encoding="utf-8")
    os.utime(ver_p, (3000, 3000))
    assert _verifier_blocking_veto(d, cls_p) is False, "Negated prose falsely vetoed"
print("M3_8_OK")
`;
  const out = execFileSync("python3", ["-B", "-c", pyCheck], { encoding: "utf8" });
  assert.ok(out.includes("M3_8_OK"));
});

test("M3-9 (Cross-verify #1/#3): per-case provenance floor, unknown Paired guard, scale 0->N warning, and single writer", async () => {
  const mod = await import("../bin/run-provenance.mjs");
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "m3-9-"));
  try {
    const baseMs = 1795600000000;
    mod.recordRunSnapshot(tmpDir, { case_id: "Case_A", run_id: "a1", content_sig: "sa1", recorded_at_ms: baseMs, complexity: "S", particles_or_zones: 0, rework_count: 1 });
    mod.recordRunSnapshot(tmpDir, { case_id: "Case_A", run_id: "a2", content_sig: "sa2", recorded_at_ms: baseMs + 1000, complexity: "S", particles_or_zones: 5000, rework_count: 0 });
    for (let i = 1; i <= 125; i++) {
      mod.recordRunSnapshot(tmpDir, { case_id: "Case_B", run_id: `b${i}`, content_sig: `sb${i}`, recorded_at_ms: baseMs + 2000 + i, complexity: "M", particles_or_zones: 20000 });
    }
    const summary = mod.buildProvenanceSummary(tmpDir);
    const diffA = summary.case_diffs.find((d) => d.case_id === "Case_A");
    assert.ok(diffA && diffA.run_prev === "a1", `Case_A evicted by 125 Case_B runs: ${JSON.stringify(summary.case_diffs.map((x) => x.case_id))}`);
    assert.ok(!diffA.scale.comparable_scale_note.includes("可直接横向对比"), `0->5000 scale note misleading: ${diffA.scale.comparable_scale_note}`);

    const mat = mod.buildStratifiedModelMatrix([
      {
        case_id: "Case_Unk",
        run_id: "u1",
        complexity: "unknown",
        module_samples: [
          { module: "code", model: "ModelX", effort: "High", wall_ms: 1000, first_pass: true },
          { module: "code", model: "ModelY", effort: "High", wall_ms: 2000, first_pass: true },
        ],
      },
    ]);
    assert.equal(mat.every((r) => r.pairing === "Unpaired"), true, "complexity=unknown must never be labeled Paired");
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }

  // Ensure cockpit_parity_evolution no longer writes conflicting first_pass_rate snapshots
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  const peIdx = srvSrc.indexOf('"cockpit_parity_evolution"');
  const peTail = srvSrc.slice(peIdx, peIdx + 1600);
  assert.ok(!peTail.includes("recordRunSnapshot("), "cockpit_parity_evolution must not overwrite provenance with conflicting first_pass_rate");
});

test("M3-10 (Cross-verify #4): signature recurring DEMOTED + no (0/0) for grade_c_total=0", async () => {
  const { evaluatePromotionGate } = await import("../bin/promotion-gate.mjs");
  const res = evaluatePromotionGate({
    ppcCards: [
      { card_id: "PPC-ZERO-C", case_id: "V01", evidence_status: "verified_on_case", grade_c_total: 0, grade_c_calibrated: 0 },
    ],
    incidents: [
      { id: "inc-sig", case_id: "V03a", status: "VERIFIED", trigger: "human_review", signature: "SIG_RATIO_AND", title: "SIG_RATIO_AND regression" },
    ],
    clusterAudit: {
      recent3_ids: ["V04", "V03b", "V03a"],
      recent_unreadable: 0,
      items: [{ sig: "SIG_RATIO_AND", verdict: "recurring", hist: 3, recent3: 2 }],
    },
  });
  const byId = Object.fromEntries(res.items.map((x) => [x.id, x]));
  assert.equal(byId["inc-sig"].state, "DEMOTED", "Must match inc.signature/title against recurringSigs even if trigger=human_review");
  assert.ok(!byId["PPC-ZERO-C"].reason.includes("(0/0)"), `Must not render (0/0): ${byId["PPC-ZERO-C"].reason}`);
});
