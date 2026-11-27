#!/usr/bin/env node
/**
 * Itasca Cockpit Mechanical Verification Gate (Zero External Dependencies)
 *
 * Modes:
 *   npm run verify:cockpit           -> Full live verification (G1-G5 + real simulation SSH)
 *   npm run verify:cockpit:offline   -> Offline deterministic gate (0 SSH to simulation host)
 *   node scripts/verify-cockpit.mjs --self-test -> Baseline + 4-mutation red-light proof on /tmp copies
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { performance } from "node:perf_hooks";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const PLUGIN_ROOT = path.resolve(path.dirname(__filename), "..");
const SERVER_PATH = path.join(PLUGIN_ROOT, "bin", "server.mjs");
const DEFAULT_HTML_PATH = path.join(PLUGIN_ROOT, "dist", "app.html");
const DEFAULT_OUT_DIR = "/tmp/itasca-cockpit-verify";
const APP_URI = "ui://itasca-cockpit/app.html";
const EXPECTED_MIME = "text/html;profile=mcp-app";
const MAX_HTML_BYTES = 10 * 1024 * 1024;
const MAX_RESULT_BYTES = 1 * 1024 * 1024;
const ZOD_EVAL_SNIPPET = 'try{let e=Function;return new e(""),!0}catch{return!1}';

const STRICT_CSP = [
  "default-src 'none'",
  "script-src 'unsafe-inline'",
  "style-src 'unsafe-inline'",
  "img-src data: blob:",
  "font-src data: blob:",
  "media-src data: blob:",
  "connect-src 'none'",
  "frame-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
  "object-src 'none'",
].join("; ");

const TINY_PNG =
  "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAoAAAAKCAYAAACNMs+9AAAAFUlEQVR42mNk+M9Qz0AEYBxVSF+FAP5FDvcfRYWgAAAAAElFTkSuQmCC";

function parseArgs(argv) {
  const opts = {
    offline: false,
    selfTest: false,
    noBuild: false,
    outDir: DEFAULT_OUT_DIR,
    htmlPath: DEFAULT_HTML_PATH,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--offline") opts.offline = true;
    else if (a === "--self-test") opts.selfTest = true;
    else if (a === "--no-build") opts.noBuild = true;
    else if (a === "--out" && argv[i + 1]) opts.outDir = path.resolve(argv[++i]);
    else if (a === "--html" && argv[i + 1]) opts.htmlPath = path.resolve(argv[++i]);
  }
  return opts;
}

const activeChildren = new Set();
const tempDirsToClean = new Set();
let shuttingDown = false;

async function terminateChild(child, graceMs = 1500) {
  if (!child || child.exitCode !== null) return;
  await new Promise((resolve) => {
    let settled = false;
    const done = () => {
      if (!settled) { settled = true; resolve(); }
    };
    child.once("exit", done);
    try { child.kill("SIGTERM"); } catch { done(); return; }
    setTimeout(() => {
      if (child.exitCode === null) {
        try { child.kill("SIGKILL"); } catch {}
      }
      setTimeout(done, 150);
    }, graceMs);
  });
}

async function gracefulCleanupAndExit(code) {
  if (shuttingDown) return;
  shuttingDown = true;
  await Promise.all(Array.from(activeChildren).map((c) => terminateChild(c, 1500)));
  activeChildren.clear();
  for (const dir of Array.from(tempDirsToClean)) {
    try {
      fs.rmSync(dir, { recursive: true, force: true });
      if (!fs.existsSync(dir)) tempDirsToClean.delete(dir);
    } catch {}
  }
  process.exit(code);
}

for (const sig of ["SIGINT", "SIGTERM"]) {
  process.once(sig, () => {
    void gracefulCleanupAndExit(130);
  });
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function listMuxTmpDirs() {
  try {
    return fs.readdirSync("/tmp").filter((x) => x.startsWith("ic-ssh-"));
  } catch {
    return [];
  }
}

function findChromeBinary() {
  const candidates = [
    process.env.COCKPIT_CHROME_BIN,
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
  ].filter(Boolean);
  const found = candidates.find((p) => fs.existsSync(p));
  assert(found, `Headless Chrome binary not found in: ${candidates.join(", ")}`);
  return found;
}

function walkSourceFiles(dir, exts) {
  const out = [];
  if (!fs.existsSync(dir)) return out;
  for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, ent.name);
    if (ent.isDirectory()) out.push(...walkSourceFiles(full, exts));
    else if (exts.some((ext) => ent.name.endsWith(ext))) out.push(full);
  }
  return out;
}

/** Locate the exact line & column of Zod v4's built-in allowsEval() feature probe inside app.html. */
function findExpectedZodEvalLocation(htmlText) {
  const idx = htmlText.indexOf(ZOD_EVAL_SNIPPET);
  if (idx < 0) return null;
  const newFnIdx = htmlText.indexOf('new e("")', idx);
  const targetIdx = newFnIdx >= 0 ? newFnIdx : idx;
  const before = htmlText.slice(0, targetIdx);
  const lines = before.split("\n");
  return {
    line: lines.length,
    col: lines[lines.length - 1].length + 1,
  };
}

/* ==================== MCP STDIO CLIENT ==================== */

async function withMcpServer(envExtra, fn) {
  const beforeMux = new Set(listMuxTmpDirs());
  const proc = spawn(process.execPath, [SERVER_PATH], {
    stdio: ["pipe", "pipe", "pipe"],
    env: { ...process.env, ...envExtra },
  });
  activeChildren.add(proc);

  let buf = "";
  let stderrText = "";
  const pending = new Map();
  proc.stderr.on("data", (d) => { stderrText += d.toString("utf8"); });
  proc.stdout.on("data", (d) => {
    buf += d.toString("utf8");
    let idx;
    while ((idx = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, idx).trim();
      buf = buf.slice(idx + 1);
      if (!line) continue;
      try {
        const msg = JSON.parse(line);
        if (msg.id && pending.has(msg.id)) {
          const entry = pending.get(msg.id);
          pending.delete(msg.id);
          entry.resolve({ msg, rawBytes: Buffer.byteLength(line, "utf8"), ms: +(performance.now() - entry.t0).toFixed(1) });
        }
      } catch {}
    }
  });

  let seq = 1;
  const rpc = (method, params = {}, timeoutMs = 20_000) =>
    new Promise((resolve, reject) => {
      const id = seq++;
      const t0 = performance.now();
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error(`RPC timeout (${timeoutMs}ms): ${method} ${JSON.stringify(params)}`));
      }, timeoutMs);
      pending.set(id, {
        resolve: (v) => { clearTimeout(timer); resolve(v); },
        reject: (err) => { clearTimeout(timer); reject(err); },
        t0,
      });
      proc.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
    });

  proc.once("exit", (code) => {
    for (const [, p] of pending) p.reject(new Error(`MCP server exited early (code=${code})`));
    pending.clear();
  });

  let result;
  let fnErr = null;
  try {
    await rpc("initialize", { protocolVersion: "2024-11-05", capabilities: {}, clientInfo: { name: "verify-cockpit", version: "1.0" } });
    proc.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");
    result = await fn(rpc);
  } catch (e) {
    fnErr = e;
  } finally {
    await terminateChild(proc, 2000);
    activeChildren.delete(proc);
  }
  const leaked = listMuxTmpDirs().filter((x) => !beforeMux.has(x));
  if (leaked.length > 0) {
    const leakErr = new Error(`Leaked /tmp/ic-ssh-* dirs after server exit: ${leaked.join(", ")} (stderr=${stderrText.slice(0, 120)})`);
    throw fnErr || leakErr;
  }
  if (fnErr) throw fnErr;
  return result;
}

/* ==================== DETERMINISTIC FALLBACK FIXTURES ==================== */

function makeDeterministicFixtures() {
  const host = {
    ok: true, sys_probe_ok: true, sys_probe_err: "", ts: "12:00:00", cpu_pct: 4.2,
    total_mem_gb: 63.8, free_mem_gb: 45.6, logical_cores: 32,
    mem_parts: { solver_gb: 0, mcp_gb: 0.4, sys_gb: 17.8, free_gb: 45.6 },
    disk_d: { total_gb: 3114.8, used_gb: 2623.5, free_gb: 491.3, used_pct: 84.2 },
    templates_count: 8, fts_rows: 104498, fts_gb: 0.92,
    solvers: [], mcps: [], bridges: { "9011": { up: false }, "9012": { up: false } },
    lock: { locked: false, owner: null, scope: null, rem_min: 0, ttl_min: 120 },
    budget: { mode: "auto", max_total_threads: 32, max_heavy_conc: 4, max_threads_per_worker: 8, active_solvers: 0 },
    git: { head: "8fd57f48", subject: "offline fixture commit", ahead: 0, dirty: 0 },
    repos: {
      geolab: { exists: true, path: "D:\\CodexSidecars\\itasca-geolab", branch: "main", head: "2a00706", subject: "bridge /health capability negotiation", dirty: 0, ms: 42 },
      itasca_mcp: { exists: true, path: "D:\\CodexSidecars\\itasca-mcp\\upstream", branch: "lu/main", head: "8fd57f48", subject: "retire rebase guide", ahead: 0, dirty: 0, ms: 31 },
    },
    spans_ms: { py_total_ms: 180.5, p9011_ms: 158.0, p9012_ms: 159.0, git_mcp_ms: 31.0, git_geo_ms: 42.0, w32_ms: 158.0, fts_ms: 3.4 },
    link: {
      observed_at: Date.now(),
      overall: "ok",
      error_hop: null,
      error_msg: "",
      local: {
        host_name: "Antigravity 宿主",
        mcp_name: "itasca-cockpit",
        mcp_version: "5.4.2",
        pid: 4242,
        transport: "stdio",
        tailscale: { state: "direct", label: "直连 P2P", cur_addr: "192.168.50.239:41641", relay: "hkg", peer_name: "SIMULATION-PC", self_ip: "100.119.77.36", online: true, active: true, probe_ms: 28, cache_age_s: 0, error: "" },
        v2_supervisor: { ok: true, status: "online", url: "http://100.68.108.108:19080/health", ms: 9, http_status: 200, service: "itasca-geolab-v2-supervisor", transport: "streamable_http_v2", pid: 31596, session_id: 1, tools_count: 7, active_kid: "v2-offline-mock", error: "" },
        ssh: { ok: true, target: "win@100.68.108.108", key_name: "id_ed25519_win", mux_requested: "mux", mux_effective: "mux", attempts: 1, rtt_ms: 368, error: "" },
      },
      remote: {
        reachable: true,
        host_label: "SIMULATION-PC",
        py_total_ms: 180.5,
        spans_ms: { py_total_ms: 180.5, p9011_ms: 158.0, p9012_ms: 159.0, w32_ms: 158.0, fts_ms: 3.4 },
        sys_backend: "win32",
        sys_probe_ok: true,
        sys_probe_err: "",
        bridges: {
          "9011": { port: "9011", default_label: "FLAC3D", product: "FLAC3D", up: false, proc_present: false, pid: null, mem_mb: null, status: "standby", ms: 158, tcp_ms: null, capabilities: [], error: "timed out" },
          "9012": { port: "9012", default_label: "PFC3D", product: "PFC3D", up: false, proc_present: false, pid: null, mem_mb: null, status: "standby", ms: 159, tcp_ms: null, capabilities: [], error: "timed out" },
        },
        solvers_count: 0,
        solvers_gb: 0,
        mcps_count: 0,
        lock: { locked: false, owner: null, scope: null, rem_min: 0, ttl_min: 120 },
        fts: { ok: true, rows: 104498, gb: 0.92, ms: 3.4, path: "D:\\CodexSidecars\\itasca-mcp\\local-overlay\\knowledge\\knowledge_fts_v2.sqlite3", error: "" },
        repos: {
          geolab: { exists: true, path: "D:\\CodexSidecars\\itasca-geolab", branch: "main", head: "2a00706", subject: "bridge /health capability negotiation", dirty: 0, ms: 42 },
          itasca_mcp: { exists: true, path: "D:\\CodexSidecars\\itasca-mcp\\upstream", branch: "lu/main", head: "8fd57f48", subject: "retire rebase guide", ahead: 0, dirty: 0, ms: 31 },
        },
      },
    },
    agents: {
      ok: true,
      observed_at: 1795605000000,
      probe_ms: 8,
      active_count: 1,
      default_root_id: "8ecf2563-4ad6-4d4d-bd8c-17add0effc28",
      roots: [
        {
          id: "8ecf2563-4ad6-4d4d-bd8c-17add0effc28",
          short_id: "8ecf2563",
          title: "煤柱水浸损伤复现超越任务单",
          state: "idle",
          state_label: "待命",
          age_s: 12,
          age_label: "12s前",
          last_ts_sec: 1795605000,
          step_count: 178,
          matches_lock: true,
          focus: "Preparing FLAC3D 9.00.184 scripts",
          steps: [
            { title: "Baseline check and lock", status: "done" },
            { title: "Extract paper parameters", status: "done" },
            { title: "Prepare FLAC3D scripts", status: "in_progress" },
            { title: "Run Phase A/B headless", status: "pending" },
          ],
          latest_tool: { name: "invoke_subagent", summary: "self · Worker-A FLAC3D Solver Engineer" },
          subagents: [
            {
              id: "452dbb12-fd4c-4a90-8175-02c5e47912be",
              short_id: "452dbb12",
              role: "Worker-A FLAC3D Solver Engineer",
              type_name: "self",
              model_opt: "inherit",
              state: "running",
              state_label: "思考生成中",
              age_s: 2,
              age_label: "刚刚",
              last_ts_sec: 1795605010,
              step_count: 96,
              focus: "Checking FLAC3D 9.00.184 zone Python API",
              latest_tool: { name: "run_command", summary: "Probe FLAC3D fluid syntax" },
            },
            {
              id: "ff7ddb8d-f7a9-4ea1-9b81-ed709166af46",
              short_id: "ff7ddb8d",
              role: "Simulation Verifier & Auditor",
              type_name: "sim_verifier",
              model_opt: "inherit",
              state: "scheduled",
              state_label: "定时巡检待命",
              age_s: 45,
              age_label: "45s前",
              last_ts_sec: 1795604967,
              step_count: 77,
              focus: "",
              latest_tool: { name: "call_mcp_tool", summary: "itasca-geolab-v2 · itasca_job · list" },
            },
          ],
        },
      ],
    },
  };
  const cases = {
    ok: true, selected: "V03a_Zhu2025_Water_BTS",
    cases: [
      { case_id: "V03a_Zhu2025_Water_BTS", stage: "closed", plot_count: 3, updated: "11-24 19:42", active_lock: false },
      { case_id: "V02_Ding2026_JRMGE_Imbi", stage: "verified", plot_count: 2, updated: "11-24 18:10", active_lock: false },
    ],
    detail: {
      case_id: "V03a_Zhu2025_Water_BTS",
      pipeline: { scripts: true, logs: true, summary: true, verifier: true, closeout: true },
      asset_lineage: {
        case_id: "V03a_Zhu2025_Water_BTS",
        active_module: "code",
        active_module_label: "M3 脚本",
        active_agent: { role: "主代理", state: "running", model: "Gemini 4 Neon", effort: "High", model_label: "Gemini 4 Neon (High)", inferred_module: "code" },
        rework_count: 2,
        has_stale: true,
        lineage_source: "v2_events",
        lineage_source_label: "v2 事件流确定性回放",
        rework_edges: [{ from: "monitor", to: "code", reason: "返工重调脚本", at_ms: 1795605100000 }],
        closed_loops: [
          { id: "D1->M6->M3", label: "RSI 失败聚类反哺", status: "active", count: 1, detail: "正在反哺脚本修正" },
          { id: "M7->M2", label: "论文↔Theory 回写", status: "done", count: 8, detail: "已回写 8 项结案指标" },
        ],
        causal_chain: {
          lineage_source: "v2_events",
          lineage_source_label: "v2 事件流确定性回放",
          prov_used: ["PPC-2025-Zhu-WaterBTS", "SB-CON-WDPB-FISH-01", "PRIOR-V03A"],
          loop_events: [
            { event_id: "ev1", event_type: "INTAKE_HYDRATED", ts_ms: 1795604000000, from: "M1", to: "M2", is_backjump: false, summary: "吸收 3 块旧砖" },
            { event_id: "ev2", event_type: "TRIAL_FAILED", ts_ms: 1795604900000, from: "M4", to: "M3", is_backjump: true, summary: "试算失败 ratio>1e-4", job_id: "j-fail-1" },
            { event_id: "ev3", event_type: "FORENSIC_TRIGGERED", ts_ms: 1795605000000, from: "M6", to: "M3", is_backjump: true, summary: "法医聚类触发修正" },
          ],
          writeback_receipts: [
            { module_id: "M1", substore: "prompt_presets", target_pool: "parity-bricks/presets", status: "HELD_CANDIDATE", tier: "HELD", record_id: "PRESET-BTS-WATER", sha256: "e4b90d06", fts_synced: null, skip_reason: null },
            { module_id: "M2", substore: "standoff_errata", target_pool: "parity-bricks/errata", status: "WATCH_ERRATA", tier: "WATCH", record_id: "ERRATA-V03A-TYPO-01", sha256: "91a82f11", fts_synced: true, skip_reason: null },
            { module_id: "M3", substore: "cases_feedback", target_pool: "parity-bricks/cases_feedback", status: "PASS_CASE_FEEDBACK", tier: "SILVER", record_id: "CFC-V03A_ZHU2025_WATER_BTS", sha256: "72cc041a", fts_synced: true, skip_reason: null },
            { module_id: "M3", substore: "contrastive_insights", target_pool: "parity-bricks/contrast", status: "HELD_CONTRAST", tier: "HELD", record_id: "CONTRAST-V03A-DRY", sha256: "31bb1004", fts_synced: true, skip_reason: null },
            { module_id: "M4", substore: "monitor_priors", target_pool: "parity-bricks/monitor_priors", status: "CONSOLIDATED", tier: "SILVER", record_id: "PRIOR-V03A", sha256: "44bd8891", fts_synced: null, skip_reason: null },
            { module_id: "M5", substore: "plot_gallery_assets", target_pool: "visual-gallery/registry", status: "VERIFIED_PLOTS", tier: "SILVER", record_id: "PLOTS-V03A", sha256: "bd117c22", fts_synced: null, skip_reason: null },
            { module_id: "M6", substore: "patterns", target_pool: "local-overlay/patterns", status: "PASS_PATTERN", tier: "SILVER", record_id: "sim-pattern:pfc3d:v03a", sha256: "ac723b5d", fts_synced: true, skip_reason: null },
            { module_id: "M7", substore: "postprocess_ro_crate", target_pool: "ro-crate-metadata.json", status: "PACKAGED_RO_CRATE", tier: "SILVER", record_id: "ROCRATE-V03A", sha256: "118fa902", fts_synced: null, skip_reason: null },
          ],
          prov_was_derived_from: ["CFC-V03A_ZHU2025_WATER_BTS", "ERRATA-V03A-TYPO-01", "PRIOR-V03A", "PLOTS-V03A", "ROCRATE-V03A"],
        },
        modules: [
          { id: "prompt", geolab_module: "M1", label: "指令", status: "done", is_rework: false, latest_mtime_ms: 1795604000000, updated_hms: "18:53:20", artifact_count: 1, artifacts: [], stale_by: "", stale_reason: "", note: "", agent_role: "", agent_model: "", agent_effort: "" },
          { id: "theory", geolab_module: "M2", label: "理论", status: "done", is_rework: false, latest_mtime_ms: 1795604100000, updated_hms: "18:55:00", artifact_count: 2, artifacts: [{ path: "outputs/paper_extraction.json", mtime_ms: 1795604100000, kb: 27.4 }], stale_by: "", stale_reason: "", note: "", agent_role: "", agent_model: "", agent_effort: "" },
          { id: "code", geolab_module: "M3", label: "脚本", status: "rework", is_rework: true, latest_mtime_ms: 1795605100000, updated_hms: "19:11:40", artifact_count: 2, artifacts: [{ path: "scripts/solve_cal5.py", mtime_ms: 1795605100000, kb: 35.4 }], stale_by: "", stale_reason: "", note: "M4 监控已有旧产物，回退更新「M3 脚本」", agent_role: "主代理", agent_model: "Gemini 4 Neon", agent_effort: "High" },
          { id: "monitor", geolab_module: "M4", label: "监控", status: "stale", is_rework: false, latest_mtime_ms: 1795604800000, updated_hms: "19:06:40", artifact_count: 1, artifacts: [{ path: "outputs/sim/energy.csv", mtime_ms: 1795604800000, kb: 5.0 }], stale_by: "code", stale_reason: "上游「M3 脚本」更新晚于本模块产物", note: "上游「M3 脚本」更新晚于本模块产物", agent_role: "", agent_model: "", agent_effort: "" },
          { id: "plot", geolab_module: "M5", label: "成图", status: "stale", is_rework: false, latest_mtime_ms: 1795604950000, updated_hms: "19:09:10", artifact_count: 3, artifacts: [], stale_by: "code", stale_reason: "上游「M3 脚本」更新晚于本模块产物", note: "上游「M3 脚本」更新晚于本模块产物", agent_role: "", agent_model: "", agent_effort: "" },
          { id: "history", geolab_module: "M6", label: "经验", status: "stale", is_rework: false, latest_mtime_ms: 1795604810000, updated_hms: "19:06:50", artifact_count: 1, artifacts: [], stale_by: "code", stale_reason: "上游「M3 脚本」更新晚于本模块产物", note: "上游「M3 脚本」更新晚于本模块产物", agent_role: "", agent_model: "", agent_effort: "" },
          { id: "post_processing", geolab_module: "M7", label: "收口", status: "stale", is_rework: false, latest_mtime_ms: 1795604900000, updated_hms: "19:08:20", artifact_count: 2, artifacts: [], stale_by: "code", stale_reason: "上游「M3 脚本」更新晚于本模块产物", note: "上游「M3 脚本」更新晚于本模块产物", agent_role: "", agent_model: "", agent_effort: "" },
        ],
      },
      physics: {
        title: "含水煤岩巴西劈裂标定算例",
        kpis: [
          { label: "峰值强度", value: 6.82, unit: "MPa" },
          { label: "干燥抗拉 BTS", value: 6.82, unit: "MPa" },
        ],
        cracks: { total: 9695, tension: 9695, shear: 0, tension_pct: 100, shear_pct: 0 },
        energy: { strain_pct: 50, slip_pct: 6.2, damp_pct: 14.5, ek_eb_pct: 0.0001 },
        groups: [
          { label: "Dry", water: 0, target: 6.81, actual: 6.816, err_pct: 0.09, cracks: { total: 9695, tension: 9695, shear: 0, tension_pct: 100, shear_pct: 0 }, ek_eb_pct: 0.18, quasistatic_ok: true, ae_aki_b: 0.79 },
          { label: "Natural", water: 0.82, target: 5.04, actual: 5.098, err_pct: 1.15, cracks: { total: 9934, tension: 9934, shear: 0, tension_pct: 100, shear_pct: 0 }, ek_eb_pct: 0.04, quasistatic_ok: true, ae_aki_b: 0.75 },
          { label: "Saturated", water: 2.04, target: 3.41, actual: 3.554, err_pct: 4.22, cracks: { total: 10538, tension: 10538, shear: 0, tension_pct: 100, shear_pct: 0 }, ek_eb_pct: 0.05, quasistatic_ok: true, ae_aki_b: 0.69 },
        ],
      },
      summary_kv: [],
      log_name: "run_bts.log", err_count: 0,
      log_lines: [
        { n: 1, t: "model new", err: false },
        { n: 2, t: "solve ratio-average 1e-5", err: false },
        { n: 3, t: "peak_bts_mpa = 6.816", err: false },
      ],
      plots: [
        { name: "v03a_par01_parity_board.png", kb: 184.5, updated: "11-24 19:42" },
        { name: "v03a_mon04_aperture.png", kb: 132.1, updated: "11-24 19:42" },
        { name: "v03a_mon01_3d_ae.png", kb: 158.0, updated: "11-24 19:42" },
      ],
      transparent_cards: {
        theory: {
          available: true,
          title: "Zhu2025 煤岩水化拉强软化理论推导",
          paper_id: "PPC-2025-Zhu-WaterBTS",
          derivation_summary: "## Eq-1 有效平行黏结抗拉折减\nsigma_t(w) = sigma_t0 * exp(-alpha * w)",
          eq_ids: ["EQ-WDPB-01", "EQ-BTS-02"],
          errata_ids: ["ERRATA-V03A-TYPO-01"],
          handoff_slots: ["S3_pb_ten=sigma_t(w)", "S4_probe=PRB-CRACK-MODE"],
          required_monitor_probes: ["PRB-ENERGY-BALANCE", "PRB-CRACK-MODE"],
          pending_c_tier: ["pb_ten_wet_scale"],
          theory_plots: [
            { name: "fig2_theory_softening_band.png", kb: 94.2, ver: "1795616000001:94", source: "theory" },
          ],
        },
        assembly: {
          available: true,
          engine: "pfc3d",
          loading_mode: "brazilian_bts",
          backbone_id: "BB-PFC3D-FIVE-SLOT-V1",
          s3_plugin_ids: ["SB-CON-WDPB-FISH-01", "SB-BC-PLATEN-VEL-01"],
          eq_ids_bound: ["EQ-WDPB-01", "EQ-BTS-02"],
          gate_passed: true,
          script_filename: "compiled_v03a_bts.py",
          sha256: "9b33e288aa112233",
          spans: [
            { slot: "S1_INIT", brick_id: "BB-INIT-01", line_start: 1, line_end: 28, eq_ids: [] },
            { slot: "S3_CONSTITUTIVE", brick_id: "SB-CON-WDPB-FISH-01", line_start: 65, line_end: 132, eq_ids: ["EQ-WDPB-01"] },
          ],
        },
        probes: {
          available: true,
          engine: "pfc3d",
          probe_ids: ["PRB-ENERGY-BALANCE", "PRB-CRACK-MODE", "PRB-FORCE-DISP"],
          available_quantities: ["peak_bts_mpa", "ek_eb_pct", "crack_tension", "crack_shear"],
          requested_quantities: ["peak_bts_mpa", "ek_eb_pct"],
          unfulfilled_quantities: [],
          auto_injected_flags: ["CRACK_INDEX_ALIGNMENT"],
          reserved_history_ids: ["h_bts_force", "h_ek", "h_eb"],
          gate_passed: true,
        },
        plot_plan: {
          available: true,
          plot_mode: "reproduce",
          process_patterns: ["monotonic_degradation", "tensile_split"],
          emphasis_tags: ["isrm_sign", "neutral_mid"],
          missing_quantities: [],
          slot_validator_ok: true,
          figures: [
            { fig_id: "par01", paper_fig_id: "Fig.6", plot_mode: "reproduce", observable: "peak_bts_mpa", layer: "L2", colormap: "cividis" },
          ],
        },
      },
      roadmap: {
        available: true,
        ir_hash: "1a2b3c4d5e6f7890abcdef1234567890",
        png: "roadmap_1a2b3c4d.png",
        svg: "roadmap_1a2b3c4d.svg",
        nodes: 7,
        edges: 8,
        back_edges: 2,
        crossings: 0,
        overlaps: 0,
        generated_at: "2026-11-25 22:10:00",
        template: "flow02_floor",
        items: [
          { source: "case", kind: "FLOW-01", label: "方法耦合环 (FLOW-01)", png: "flow01_water_weakening_loop.png", ver: "1730000001:250", kb: 250.0, updated: "11-24 19:40" },
          { source: "roadmap", kind: "FLOW-ADAPTIVE", label: "自适应拓展路线图", png: "roadmap_1a2b3c4d.png", ver: "1a2b3c4d5e6f7890abcdef1234567890", svg: "roadmap_1a2b3c4d.svg", crossings: 0, overlaps: 0, generated_at: "2026-11-25 22:10:00" },
        ],
      },
    },
    v2_jobs: [
      { job_id: "3d66cf14f8a94380", idempotency_key: "v03a_zhu2025_dry_r1", is_formal: true, ts: "11:47", product: "pfc3d", driver: "ConsoleBatchDriver", operation: "solve", status: "SUCCEEDED", exit_code: 0, output_cas_sha: "340f609a8b12", err_hint: "", updated_at: 1795578460 },
      { job_id: "dd06e2685a714a28", idempotency_key: "", is_formal: false, ts: "11:13", product: "pfc2d", driver: "GuiRenderSidecarDriver", operation: "render", status: "FAILED", exit_code: -1, output_cas_sha: null, err_hint: "simulated sidecar rc=-1", updated_at: 1795576422 },
    ],
  };
  const parity = {
    ok: true, incident_total: 25, cfc_total: 2,
    status_counts: { VERIFIED: 12, CANDIDATE: 10, ACCEPTED: 1, UNKNOWN: 2 },
    cluster_audit: {
      recent3_ids: ["V03a_Zhu2025_Water_BTS", "V02_Ding2026_JRMGE_Imbi"],
      items: [
        { sig: "AE_CLUSTER_COLLAPSED", hist: 0, recent3: 1, verdict: "recurring", hint: "Use adaptive dt_thresh" },
        { sig: "CORRUPT_SAV_BYTEPACK", hist: 1, recent3: 0, verdict: "resolved", hint: "Flush Wave M1 CSVs" },
      ],
      exp_total: 279, exp_noise: 170, exp_clean: 109,
    },
    matrix: [
      { case_id: "V03a_Zhu2025_Water_BTS", stage: "closed", peak_mpa: 6.82, e_gpa: 12.1, tension_pct: 100, max_err_pct: 0.24, plots: 3, has_cfc: true, mtime: 200 },
      { case_id: "V02_Ding2026_JRMGE_Imbi", stage: "verified", peak_mpa: 14.5, e_gpa: 8.4, tension_pct: 88.2, max_err_pct: 1.45, plots: 2, has_cfc: true, mtime: 150 },
    ],
    trigger_dist: [{ trigger: "calibration_drift", count: 2 }],
    recent_incidents: [
      { case_id: "V03a_Zhu2025_Water_BTS", trigger: "calibration_drift", status: "VERIFIED", ts: "11-24", problem: "initial tensile strength overshoot" },
      { case_id: "V02_Ding2026_JRMGE_Imbi", trigger: "closeout_rejection", status: "CANDIDATE", ts: "11-24", problem: "missing closeout json" },
    ],
    recent_cfcs: [{ id: "CFC-01", updated: "11-24", title: "Water weakening bond factor closure" }],
    promotion_gate: {
      counts: { PROMOTED: 1, HELD: 1, WATCH: 1, DEMOTED: 1 },
      total: 4,
      items: [
        { id: "AUTO_DENY_1", source: "rsi", title: "AUTO_DENY_1 (SIG_A)", state: "PROMOTED", reason: "正式拦截规则生效", gap: "", case_id: "" },
        { id: "AUTO_COOL_2", source: "rsi", title: "AUTO_COOL_2 (SIG_B)", state: "DEMOTED", reason: "2 次绕过降级冷却", gap: "待冷却结束", case_id: "" },
        { id: "PPC-2022-Han", source: "bricks", title: "Han2022 BTS", state: "WATCH", reason: "single_case_provisional", gap: "缺 holdout 验证", case_id: "V03b" },
        { id: "ERRATA-V03A-TYPO-01", source: "errata", evidence_tier: "paper_self_contradiction", title: "Zhu2025 Table 2 typo", state: "WATCH", reason: "勘误证据层级=paper_self_contradiction", gap: "待跨算例验证", case_id: "V03a" },
        { id: "inc-4", source: "ledger", title: "Unresolved probe", state: "HELD", reason: "缺少闭环证据", gap: "待补充定位", case_id: "V01" },
      ],
    },
    asset_catalog: {
      total_assets: 289,
      total_intake_hits: 14,
      promo_counts: { PROMOTED: 119, WATCH: 19, HELD: 151, DEMOTED: 0 },
      latest_delta: { case_id: "V03a_Zhu2025_Water_BTS", ts_ms: 1795631800000, added_count: 8, items: ["CFC-V03A", "PRIOR-V03A"] },
      pools: [
        { id: "M1", label: "指令母版", host: "win", count: 1, subpools: { presets: 1 }, promo_counts: { PROMOTED: 0, WATCH: 0, HELD: 1, DEMOTED: 0 }, intake_hits: 2, latest_mtime_ms: 1795631800000, top_items: [{ id: "PRESET-PILLAR", subpool: "presets", title: "Water pillar preset", tier: "HELD", hits: 2 }] },
        { id: "M2", label: "理论与勘误", host: "win", count: 88, subpools: { theory: 35, errata: 19, papers: 34 }, promo_counts: { PROMOTED: 3, WATCH: 19, HELD: 66, DEMOTED: 0 }, intake_hits: 5, latest_mtime_ms: 1795631800000, top_items: [{ id: "ERRATA-V03A-TYPO-01", subpool: "errata", title: "Zhu2025 typo", tier: "WATCH", evidence_tier: "paper_self_contradiction", hits: 3 }] },
        { id: "M3", label: "脚本与槽位", host: "win", count: 54, subpools: { cases_feedback: 40, sim: 14 }, promo_counts: { PROMOTED: 40, WATCH: 0, HELD: 14, DEMOTED: 0 }, intake_hits: 4, latest_mtime_ms: 1795631800000, top_items: [{ id: "SB-CON-WDPB-FISH-01", subpool: "sim", title: "Water weakening FISH", tier: "PROMOTED", hits: 4 }] },
        { id: "M4", label: "监控与探针", host: "win", count: 5, subpools: { monitor_priors: 5 }, promo_counts: { PROMOTED: 5, WATCH: 0, HELD: 0, DEMOTED: 0 }, intake_hits: 3, latest_mtime_ms: 1795631800000, top_items: [{ id: "PRIOR-V03A", subpool: "monitor_priors", title: "V03a timing prior", tier: "PROMOTED", hits: 3 }] },
        { id: "M5", label: "永久视觉画廊", host: "mac", count: 92, subpools: { "S-工程标准": 12, "A-精品": 80 }, promo_counts: { PROMOTED: 66, WATCH: 0, HELD: 26, DEMOTED: 0 }, intake_hits: 0, latest_mtime_ms: 1795631800000, top_items: [{ id: "STD-01", subpool: "visual-gallery", title: "原生 GUI 3c+2curve", tier: "PROMOTED", hits: 0 }] },
        { id: "M6", label: "经验与对照", host: "win", count: 28, subpools: { contrast: 3, evolution_ledger: 25 }, promo_counts: { PROMOTED: 0, WATCH: 0, HELD: 28, DEMOTED: 0 }, intake_hits: 0, latest_mtime_ms: 1795631800000, top_items: [{ id: "CONTRAST-V04-DRY", subpool: "contrast", title: "Dry 30M contrast", tier: "HELD", hits: 0 }] },
        { id: "M7", label: "结案归档", host: "win", count: 21, subpools: { "ro-crate": 21 }, promo_counts: { PROMOTED: 5, WATCH: 0, HELD: 16, DEMOTED: 0 }, intake_hits: 0, latest_mtime_ms: 1795631800000, top_items: [{ id: "ROCRATE-V03A", subpool: "ro-crate", title: "V03a crate", tier: "PROMOTED", hits: 0 }] },
      ],
    },
    latest_case_whitebox: {
      case_id: "V03a_Zhu2025_Water_BTS",
      updated: "11-24 19:42",
      cards: { theory: true, assembly: true, probes: true, plot_plan: true },
      lit_count: 4,
      roadmap_available: true,
    },
    provenance_summary: {
      total_runs: 3,
      total_cases: 2,
      paired_count: 1,
      unpaired_count: 1,
      latest_diff: {
        case_id: "V03a_Zhu2025_Water_BTS",
        run_n: "run_2",
        run_prev: "run_1",
        baseline_only: false,
        efficiency: {
          first_pass_rate: 1.0, rework_count: 0, effective_solve_pct: 78.5, lint_intercept_rate: 0.05,
          avg_ttft_s: 2.0, avg_tokens_per_turn: 3100, wall_union_s: 300,
          first_pass_delta: 0.5, rework_delta: -2, effective_solve_delta: 16.5, lint_delta: -0.15, ttft_delta: -1.1, tokens_delta: -1100,
        },
        scale: {
          complexity: "M", particles_or_zones: 50000, solve_sec: 280, threads: 16, groups_count: 4,
          particles_delta: 40000, solve_sec_delta: 160, comparable_scale_note: "规模跨度变化（S → M），请勿将求解秒数直接当作模型效率对比",
        },
      },
      case_diffs: [],
      stratified_matrix: [
        { module: "code", complexity: "M", model: "Gemini 4 Neon", effort: "High", samples: 2, case_count: 1, avg_ttft_s: 2.8, avg_llm_total_s: 5.1, avg_tokens: 3900, wall_union_s: 120, first_pass_rate: 1.0, rework_rate: 0, pairing: "Paired", confound_warning: "" },
        { module: "plot", complexity: "S", model: "Gemini 4 Flash", effort: "Medium", samples: 1, case_count: 1, avg_ttft_s: 1.2, avg_llm_total_s: 2.1, avg_tokens: 1800, wall_union_s: 5, first_pass_rate: 1.0, rework_rate: 0, pairing: "Unpaired", confound_warning: "跨算例观察，存在算例难度混淆" },
      ],
    },
  };
  const fts = {
    ok: true, count: 1, elapsed_ms: 4, sw_dist: { pfc3d: 1 },
    hits: [{ id: "doc-1", title: "contact model flatjoint", software: "pfc3d", version: "9.0", path: "pfc3d/flatjoint.md" }],
  };
  return { host, cases, parity, fts };
}

function makeHeavyHost(baseHost) {
  const h = structuredClone(baseHost);
  h.cpu_pct = 98.4;
  h.free_mem_gb = 3.8;
  h.total_mem_gb = 64;
  h.mem_parts = { solver_gb: 42.6, mcp_gb: 2.1, sys_gb: 15.5, free_gb: 3.8 };
  h.lock = { locked: true, owner: "simulation-win", scope: "cases/V03a_Zhu2025_Water_BTS_HeavyRun", pid: 4120, rem_min: 74.5, ttl_min: 120 };
  h.budget = { mode: "auto", max_total_threads: 32, max_heavy_conc: 1, max_threads_per_worker: 4, active_solvers: 4 };
  h.bridges = { "9011": { up: true }, "9012": { up: true } };
  h.solvers = [
    { pid: 10244, name: "pfc3d900_console_worker_long_run_01.exe", mem_mb: 11240.5 },
    { pid: 10812, name: "flac3d900_coupled_seepage_worker_02.exe", mem_mb: 10890.2 },
    { pid: 11408, name: "pfc3d900_bts_water_calib_worker_03.exe", mem_mb: 10420.0 },
    { pid: 12996, name: "3dec900_joint_shear_benchmark_04.exe", mem_mb: 10050.8 },
  ];
  return h;
}

/* ==================== HEADLESS CHROME HARNESS ==================== */

const safeInlineJson = (v) =>
  JSON.stringify(v).replace(/</g, "\\u003c").replace(/>/g, "\\u003e").replace(/\u2028/g, "\\u2028").replace(/\u2029/g, "\\u2029");

async function runChromeGates({ appHtml, outDir, fixtures, skipShots = false }) {
  const heavyHost = makeHeavyHost(fixtures.host);
  const expectedZodEval = findExpectedZodEvalLocation(appHtml);

  const harnessHtml = `<!doctype html><html><body style="margin:0;background:#111">
<iframe id="f" src="/app.html" style="border:0;width:1120px;height:760px;display:block"></iframe>
<script>
window.__calls = [];
window.__rpcMethods = [];
window.__cspViolations = [];
window.__navGen = 1;
window.__inFlight = 0;
window.__maxInFlight = 0;
window.__theme = "dark";
window.__caps = { serverTools: {}, updateModelContext: {} };
window.__hostMode = "normal"; // normal | heavy | fail | sys_degraded | bridge_9011_fault | derp_degraded
window.__casesMode = "normal"; // normal | fail
window.__parityMode = "normal"; // normal | fail
window.__plotDelayMs = 25;

const REAL_HOST = ${safeInlineJson(fixtures.host)};
const HEAVY_HOST = ${safeInlineJson(heavyHost)};
const REAL_CASES = ${safeInlineJson(fixtures.cases)};
const REAL_PARITY = ${safeInlineJson(fixtures.parity)};
const REAL_FTS = ${safeInlineJson(fixtures.fts)};

const frameEl = document.getElementById("f");
window.__reloadFrame = (query) => {
  window.__navGen++;
  window.__inFlight = 0;
  window.__cspViolations = [];
  window.__rpcMethods = [];
  frameEl.src = "/app.html?" + query + "&g=" + window.__navGen;
};

window.addEventListener("message", (ev) => {
  const m = ev.data;
  if (!m || typeof m !== "object" || m.jsonrpc !== "2.0") return;
  const gen = window.__navGen;
  const srcWin = ev.source;
  if (typeof m.method === "string") window.__rpcMethods.push(m.method);

  const reply = (result) => {
    if (gen !== window.__navGen || !srcWin || srcWin.closed) return;
    srcWin.postMessage({ jsonrpc: "2.0", id: m.id, result }, "*");
  };

  if (m.method === "ui/initialize") {
    reply({
      protocolVersion: m.params?.protocolVersion || "2026-01-26",
      hostInfo: { name: "verify-cockpit", version: "1.0" },
      hostCapabilities: window.__caps,
      hostContext: { theme: window.__theme }
    });
    return;
  }
  if (m.method === "ui/update-model-context") {
    reply({});
    return;
  }
  if (m.method === "tools/call") {
    window.__inFlight++;
    if (window.__inFlight > window.__maxInFlight) window.__maxInFlight = window.__inFlight;
    const name = m.params?.name;
    const args = m.params?.arguments || {};
    window.__calls.push({ t: performance.now(), gen, name, args });
    const finish = (sc, isError = false) => {
      if (gen !== window.__navGen) return;
      window.__inFlight = Math.max(0, window.__inFlight - 1);
      reply({ isError, content: [{ type: "text", text: JSON.stringify(sc) }], structuredContent: sc });
    };
    const delay = name === "cockpit_get_plot_image" ? window.__plotDelayMs : 25;
    setTimeout(() => {
      if (gen !== window.__navGen) return;
      if (name === "cockpit_host_status") {
        if (window.__hostMode === "fail") {
          const baseLocal = structuredClone(REAL_HOST.link?.local || {
            host_name: "Antigravity 宿主", mcp_name: "itasca-cockpit", mcp_version: "5.4.2", pid: 4242, transport: "stdio",
            tailscale: { state: "direct", label: "直连 P2P", cur_addr: "192.168.50.239:41641", relay: "hkg", peer_name: "SIMULATION-PC", online: true, active: true, probe_ms: 28, cache_age_s: 2 },
            v2_supervisor: { ok: true, status: "online", url: "http://100.68.108.108:19080/health", ms: 9, http_status: 200, service: "itasca-geolab-v2-supervisor", transport: "streamable_http_v2", pid: 31596, session_id: 1, tools_count: 7, error: "" },
            ssh: { ok: false, target: "win@100.68.108.108", key_name: "id_ed25519_win", mux_requested: "mux", mux_effective: "fallback_direct", attempts: 2, rtt_ms: 5012, error: "SSH probe failed: simulated outage" },
          });
          baseLocal.ssh = { ...(baseLocal.ssh || {}), ok: false, error: "SSH probe failed: simulated outage", attempts: 2, rtt_ms: 5012 };
          if (!baseLocal.v2_supervisor) {
            baseLocal.v2_supervisor = { ok: true, status: "online", url: "http://100.68.108.108:19080/health", ms: 9, http_status: 200, service: "itasca-geolab-v2-supervisor", transport: "streamable_http_v2", pid: 31596, session_id: 1, tools_count: 7, error: "" };
          }
          finish({
            ok: false,
            error: "SSH probe failed: simulated outage",
            link: {
              observed_at: Date.now(),
              overall: "fault",
              error_hop: "ssh_tunnel",
              error_msg: "SSH 遥测断链（但 19080 Streamable HTTP 主控正常 9ms · 网络与模拟机在线）：SSH probe failed: simulated outage",
              local: baseLocal,
              remote: { reachable: false, reason: "upstream_ssh_failed" },
            },
          }, true);
        } else if (window.__hostMode === "v2_offline") {
          const d = structuredClone(REAL_HOST);
          if (d.link?.local) {
            d.link.overall = "fault";
            d.link.error_hop = "v2_supervisor";
            d.link.error_msg = "19080 geolab_v2 Streamable HTTP 主控离线（SSH 正常）：ECONNREFUSED";
            d.link.local.v2_supervisor = { ok: false, status: "offline", url: "http://100.68.108.108:19080/health", ms: 120, error: "ECONNREFUSED" };
          }
          finish(d);
        } else if (window.__hostMode === "bridge_9011_online") {
          const d = structuredClone(REAL_HOST);
          if (d.link?.remote?.bridges?.["9011"]) {
            d.link.overall = "ok";
            d.link.error_hop = null;
            d.link.error_msg = "";
            d.link.remote.bridges["9011"] = {
              ...d.link.remote.bridges["9011"],
              up: true, proc_present: true, pid: 9011, mem_mb: 248, status: "online",
              bridge_version: "0.6.16", instance_id: "inst-9011-a",
              ms: 4.2, tcp_ms: 1.1,
              capabilities: ["instance_epoch", "structural_envelope", "plot_ast_guard", "stale_task_convergence"],
              error: "",
            };
          }
          finish(d);
        } else if (window.__hostMode === "bridge_9011_fault") {
          const d = structuredClone(REAL_HOST);
          if (d.link?.remote?.bridges?.["9011"]) {
            d.link.overall = "fault";
            d.link.error_hop = "bridge_9011";
            d.link.error_msg = "9011 (FLAC3D) 端口已监听但 /health 不可达";
            d.link.remote.bridges["9011"] = { ...d.link.remote.bridges["9011"], up: false, proc_present: true, pid: 8842, mem_mb: 312, tcp_ms: 1.4, status: "fault", error: "HTTP /health timeout" };
            d.link.remote.bridges["9012"] = { ...d.link.remote.bridges["9012"], up: false, proc_present: false, tcp_ms: null, status: "standby" };
          }
          finish(d);
        } else if (window.__hostMode === "derp_degraded") {
          const d = structuredClone(REAL_HOST);
          if (d.link?.local) {
            d.link.overall = "degraded";
            d.link.error_hop = "ssh_tunnel";
            d.link.error_msg = "SSH Mux 已降级直连（60s 冷却中）";
            d.link.local.tailscale = { ...(d.link.local.tailscale || {}), state: "derp", label: "DERP 中继 (hkg)", cur_addr: "", relay: "hkg", active: true, online: true };
            d.link.local.ssh = { ...(d.link.local.ssh || {}), ok: true, mux_effective: "fallback_direct", attempts: 2, rtt_ms: 812 };
          }
          finish(d);
        } else if (window.__hostMode === "sys_degraded") {
          const d = structuredClone(REAL_HOST);
          d.sys_probe_ok = false; d.sys_probe_err = "Simulated telemetry degraded"; d.cpu_pct = null; d.solvers = null;
          finish(d);
        } else finish(window.__hostMode === "heavy" ? HEAVY_HOST : REAL_HOST);
      } else if (name === "cockpit_list_cases") {
        if (window.__casesMode === "fail") finish({ ok: false, error: "SSH probe failed: cases timeout" }, true);
        else if (window.__casesMode === "prerun") {
          const d = structuredClone(REAL_CASES);
          const pv = window.__casesPreVer || "v1";
          d.detail.log_name = "";
          d.detail.locked_log = null;
          d.detail.log_lines = [];
          d.detail.pipeline.logs = false;
          d.detail.pre_run = {
            verifier_lines: ["## Checkpoint 0 Audit PASS", "Audit revision: " + pv],
            verifier_updated: "19:15:00",
            verifier_kb: 4.5,
            recent_files: [{ name: "outputs/paper_extraction.json", kb: 36.5, updated: "19:04:00", age_s: 60 }],
            ver: pv,
          };
          finish(d);
        }
        else if (args && args.trace_id) finish({
          ok: true,
          trace_detail: {
            trace_id: String(args.trace_id),
            job: { job_id: "j-mock-1", product: "pfc3d", status: "SUCCEEDED", threads_assigned: 8 },
            timing_spans: [{ phase: "loading_solve", duration_ms: 4200, threads: 8, status: "SUCCEEDED" }],
            decisions: [{ rule_id: "ADMISSION_CLEAN", verdict: "ALLOW" }],
            incidents: [],
          },
        });
        else finish(REAL_CASES);
      } else if (name === "cockpit_parity_evolution") {
        if (window.__parityMode === "fail") finish({ ok: false, error: "SSH probe failed: parity timeout" }, true);
        else if (args && args.pool) {
          const p = (REAL_PARITY.asset_catalog?.pools || []).find((x) => x.id === args.pool);
          finish({ ...REAL_PARITY, pool_detail: { pool_id: args.pool, label: p?.label || args.pool, host: p?.host || "win", total: p?.count || 0, items: p?.top_items || [] } });
        } else finish(REAL_PARITY);
      } else if (name === "cockpit_search_fts") {
        finish(REAL_FTS);
      } else if (name === "cockpit_get_plot_image") {
        finish({
          ok: true, data_uri: "${TINY_PNG}", case_id: args.case_id, filename: args.filename,
          ver: "1795616000000000000:184", width: 1100, height: 760, orig_kb: 184, win_path: "D:\\\\mock\\\\" + args.filename
        });
      } else if (name === "cockpit_get_plot_thumbs") {
        const items = Array.isArray(args.items) ? args.items : [];
        finish({
          ok: true,
          case_id: args.case_id,
          max_width: args.max_width || 480,
          cache_hits: 0,
          items: items.map((it) => ({
            ok: true,
            case_id: args.case_id,
            filename: it.filename,
            source: it.source || "case",
            ver: "1795616000000000000:184",
            width: 1100,
            height: 760,
            orig_kb: 184,
            sent_kb: 12,
            win_path: "D:\\\\mock\\\\" + it.filename,
            data_uri: "${TINY_PNG}",
          })),
        });
      } else if (name === "cockpit_trace_timeline") {
        const nowMs = Date.now();
        finish({
          ok: true,
          observed_at: nowMs,
          probe_ms: 8,
          root_id: String(args.root_id || "11111111-1111-4111-8111-111111111111"),
          skipped_wal_no_shm: 0,
          t_min_ms: nowMs - 90000,
          t_max_ms: nowMs,
          total_wall_s: 90,
          total_turns: 3,
          total_model_switches: 1,
          clock_calibration: { server_epoch_ms: nowMs + 2000, clock_offset_ms: 2000, rtt_ms: 6, calibrated_at: nowMs },
          lanes: [
            {
              id: "11111111-1111-4111-8111-111111111111",
              short_id: "11111111",
              parent_id: "",
              root_id: "11111111-1111-4111-8111-111111111111",
              depth: 0,
              is_sub: false,
              title: "V04 仿真主控会话",
              role: "",
              type_name: "main",
              model_opt: "",
              current_model: "Gemini 4 Hydrogen",
              current_effort: "High",
              current_model_label: "Gemini 4 Hydrogen (High)",
              state: "running",
              focus: "统筹 V04 仿真验证",
              step_count: 14,
              start_ts_ms: nowMs - 88000,
              end_ts_ms: nowMs - 42500,
              duration_s: 45.5,
              model_switches: 1,
              model_breakdown: [],
              turns: [
                {
                  turn_idx: 0, last_step_index: 1, model_label: "Gemini 4 Neon (High)", model: "Gemini 4 Neon", effort: "High",
                  ttft_s: 2.1, stream_s: 0.9, llm_total_s: 3.0,
                  tokens: { input_uncached: 1200, input_cached: 40000, output: 120, thinking: 240, total_out: 360 },
                  start_ts_ms: nowMs - 88000, end_ts_ms: nowMs - 85000,
                },
                {
                  turn_idx: 1, last_step_index: 5, model_label: "Gemini 4 Hydrogen (High)", model: "Gemini 4 Hydrogen", effort: "High",
                  ttft_s: 1.4, stream_s: 1.1, llm_total_s: 2.5,
                  tokens: { input_uncached: 800, input_cached: 60000, output: 90, thinking: 180, total_out: 270 },
                  start_ts_ms: nowMs - 45000, end_ts_ms: nowMs - 42500,
                },
              ],
              spans: [
                {
                  span_id: "call_m_1", call_id: "call_m_1", step_idx: 1, kind: "tool", tool_name: "itasca_submit",
                  summary: "pfc3d · V04", status: 3, start_ts_ms: nowMs - 80000, end_ts_ms: nowMs - 60000, duration_ms: 20000,
                  model: "Gemini 4 Neon", effort: "High", model_label: "Gemini 4 Neon (High)",
                },
              ],
            },
            {
              id: "22222222-2222-4222-8222-222222222222",
              short_id: "22222222",
              parent_id: "11111111-1111-4111-8111-111111111111",
              root_id: "11111111-1111-4111-8111-111111111111",
              depth: 1,
              is_sub: true,
              title: "物理验收子代理",
              role: "物理验收子代理",
              type_name: "self",
              model_opt: "inherit",
              current_model: "Gemini 4 Neon",
              current_effort: "High",
              current_model_label: "Gemini 4 Neon (High)",
              state: "running",
              focus: "校验 F6/F8/F9",
              step_count: 6,
              start_ts_ms: nowMs - 55000,
              end_ts_ms: nowMs - 52500,
              duration_s: 2.5,
              model_switches: 0,
              model_breakdown: [],
              turns: [
                {
                  turn_idx: 0, last_step_index: 2, model_label: "Gemini 4 Neon (High)", model: "Gemini 4 Neon", effort: "High",
                  ttft_s: 1.8, stream_s: 0.7, llm_total_s: 2.5,
                  tokens: { input_uncached: 600, input_cached: 12000, output: 70, thinking: 130, total_out: 200 },
                  start_ts_ms: nowMs - 55000, end_ts_ms: nowMs - 52500,
                },
              ],
              spans: [],
            },
            {
              id: "33333333-3333-4333-8333-333333333333",
              short_id: "33333333",
              parent_id: "22222222-2222-4222-8222-222222222222",
              root_id: "11111111-1111-4111-8111-111111111111",
              depth: 2,
              is_sub: true,
              title: "只读索引扫描",
              role: "只读索引扫描",
              type_name: "research",
              model_opt: "flash",
              current_model: "Gemini 4 Flash",
              current_effort: "Medium",
              current_model_label: "Gemini 4 Flash (Medium)",
              state: "idle",
              focus: "定位脚本行号",
              step_count: 3,
              start_ts_ms: nowMs - 51000,
              end_ts_ms: nowMs - 49000,
              duration_s: 2.0,
              model_switches: 0,
              model_breakdown: [],
              turns: [],
              spans: [
                {
                  span_id: "call_l2_1", call_id: "call_l2_1", step_idx: 0, kind: "tool", tool_name: "run_command",
                  summary: "rg scan", status: 3, start_ts_ms: nowMs - 51000, end_ts_ms: nowMs - 49000, duration_ms: 2000,
                },
              ],
            },
          ],
          span_links: [
            { kind: "schedule", from_lane_id: "11111111-1111-4111-8111-111111111111", call_id: "call_sched_1", step_idx: 2, ts_ms: nowMs - 58000, summary: "cron */5 * * * *" },
            { kind: "subagent", from_lane_id: "11111111-1111-4111-8111-111111111111", to_lane_id: "22222222-2222-4222-8222-222222222222", ts_ms: nowMs - 56000, summary: "物理验收子代理 (L1)" },
            { kind: "subagent", from_lane_id: "22222222-2222-4222-8222-222222222222", to_lane_id: "33333333-3333-4333-8333-333333333333", ts_ms: nowMs - 52000, summary: "只读索引扫描 (L2)" },
            { kind: "subagent_return", from_lane_id: "33333333-3333-4333-8333-333333333333", to_lane_id: "22222222-2222-4222-8222-222222222222", ts_ms: nowMs - 49000, duration_s: 3.0, summary: "只读索引扫描 归来 (3s)" },
          ],
          loop_rounds: 2,
          cycle_flow: [
            { kind: "start", round: 1, ts_ms: nowMs - 88000, label: "开始", detail: "V04 仿真主控会话" },
            { kind: "fork", round: 1, ts_ms: nowMs - 56000, label: "叉出 ↘", detail: "物理验收子代理 (L1)" },
            { kind: "return", round: 1, ts_ms: nowMs - 49000, label: "归来 ↗", detail: "只读索引扫描 归来 (3s)" },
            { kind: "loop_back", round: 2, ts_ms: nowMs - 46000, label: "FAIL→M3", detail: "ratio > 1e-4" },
            { kind: "end", round: 2, ts_ms: nowMs - 42500, label: "结束", detail: "V04 仿真主控会话 收口" },
          ],
          remote_spans: [
            {
              span_id: "sp_win_m4_1",
              case_id: "V04_Shi2024_SciRep_WaterPillar",
              phase: "loading_solve",
              status: "SUCCEEDED",
              duration_ms: 8000,
              start_epoch_ms: nowMs - 40000 + 2000,
              end_epoch_ms: nowMs - 32000 + 2000,
              calibrated_start_ms: nowMs - 40000,
              calibrated_end_ms: nowMs - 32000,
              clock_calibrated: true,
              geolab_module: "M4",
              parent_span_id: "call_l1_1",
              agent_id: "agent-win-m4",
            },
          ],
          lineage_markers: [
            {
              event_id: "mk-1",
              event_type: "TRIAL_FAILED",
              ts_ms: nowMs - 45000,
              calibrated_ts_ms: nowMs - 45000,
              is_backjump: true,
              from_stage: "M4",
              to_stage: "M3",
              badge: "FAIL→M3",
              summary: "ratio > 1e-4",
            },
          ],
        });
      } else {
        finish({ ok: true });
      }
    }, delay);
  }
});
</script></body></html>`;

  let server = null;
  let userDataDir = "";
  let chrome = null;
  let ws = null;
  let runErr = null;
  let runOut = null;

  try {
    server = http.createServer((req, res) => {
      if ((req.url || "").startsWith("/app.html")) {
        res.writeHead(200, {
          "content-type": "text/html; charset=utf-8",
          "content-security-policy": STRICT_CSP,
        });
        res.end(appHtml);
      } else {
        res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
        res.end(harnessHtml);
      }
    });
    await new Promise((r) => server.listen(0, "127.0.0.1", r));
    const port = server.address().port;

    const chromeBin = findChromeBinary();
    userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "ic-verify-chrome-"));
    tempDirsToClean.add(userDataDir);

    chrome = spawn(chromeBin, [
      "--headless=new", "--disable-gpu", "--no-sandbox", "--remote-debugging-port=0",
      `--user-data-dir=${userDataDir}`, "about:blank",
    ], { stdio: ["ignore", "pipe", "pipe"] });
    activeChildren.add(chrome);

    const wsUrl = await new Promise((resolve, reject) => {
      let errBuf = "";
      const t = setTimeout(() => reject(new Error(`Chrome startup timeout: ${errBuf.slice(0, 200)}`)), 12_000);
      chrome.once("exit", (code) => { clearTimeout(t); reject(new Error(`Chrome exited prematurely: code=${code}`)); });
      chrome.stderr.on("data", (d) => {
        errBuf += d.toString("utf8");
        const m = errBuf.match(/DevTools listening on (ws:\/\/[^\s]+)/);
        if (m) { clearTimeout(t); resolve(m[1]); }
      });
    });

    const targetsRes = await fetch(wsUrl.replace(/^ws:/, "http:").replace(/\/devtools\/browser\/.*/, "/json"), {
      signal: AbortSignal.timeout(5000),
    });
    const targets = await targetsRes.json();
    const pageTarget = targets.find((t) => t.type === "page");
    assert(pageTarget?.webSocketDebuggerUrl, "Chrome page target not found");

    ws = new WebSocket(pageTarget.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => {
      const t = setTimeout(() => reject(new Error("CDP WebSocket connect timeout (5000ms)")), 5000);
      ws.addEventListener("open", () => { clearTimeout(t); resolve(); }, { once: true });
      ws.addEventListener("error", (e) => { clearTimeout(t); reject(new Error(`CDP WebSocket error: ${e?.message || "connect failed"}`)); }, { once: true });
    });

    let cdpId = 1;
    const cdpPending = new Map();
    const runtimeErrors = [];
    const consoleErrors = [];
    const browserCspLogs = [];

    const rejectAllPending = (reason) => {
      for (const [, entry] of cdpPending) entry.reject(new Error(reason));
      cdpPending.clear();
    };
    ws.addEventListener("close", () => rejectAllPending("CDP WebSocket closed"));
    ws.addEventListener("error", () => rejectAllPending("CDP WebSocket error"));
    ws.addEventListener("message", (ev) => {
      const m = JSON.parse(ev.data);
      if (m.method === "Runtime.exceptionThrown") {
        runtimeErrors.push(m.params?.exceptionDetails?.exception?.description || m.params?.exceptionDetails?.text || "exception");
      } else if (m.method === "Runtime.consoleAPICalled" && m.params?.type === "error") {
        consoleErrors.push(JSON.stringify(m.params.args));
      } else if (m.method === "Log.entryAdded") {
        const txt = m.params?.entry?.text || "";
        if (/Content Security Policy|Refused to/i.test(txt)) {
          browserCspLogs.push({ text: txt, line: m.params?.entry?.lineNumber, url: m.params?.entry?.url });
        }
      } else if (m.id && cdpPending.has(m.id)) {
        const entry = cdpPending.get(m.id);
        cdpPending.delete(m.id);
        m.error ? entry.reject(new Error(m.error.message)) : entry.resolve(m.result);
      }
    });

    const cdp = (method, params = {}, timeoutMs = 10_000) =>
      new Promise((resolve, reject) => {
        const id = cdpId++;
        const timer = setTimeout(() => {
          cdpPending.delete(id);
          reject(new Error(`CDP timeout (${timeoutMs}ms): ${method}`));
        }, timeoutMs);
        cdpPending.set(id, {
          resolve: (v) => { clearTimeout(timer); resolve(v); },
          reject: (e) => { clearTimeout(timer); reject(e); },
        });
        ws.send(JSON.stringify({ id, method, params }));
      });

    const evalJS = async (expr) => {
      const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) {
        throw new Error(r.exceptionDetails.exception?.description || JSON.stringify(r.exceptionDetails));
      }
      return r.result?.value;
    };

    const shot = async (filename, w, h) => {
      await cdp("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 2, mobile: false });
      await evalJS(`(() => { const fr = document.getElementById("f"); fr.style.width = "${w}px"; fr.style.height = "${h}px"; })()`);
      await sleep(220);
      if (skipShots) return null;
      const res = await cdp("Page.captureScreenshot", { format: "png", clip: { x: 0, y: 0, width: w, height: h, scale: 1 } });
      const outPath = path.join(outDir, filename);
      fs.writeFileSync(outPath, Buffer.from(res.data, "base64"));
      return { file: outPath, bytes: fs.statSync(outPath).size };
    };

    const assertCspClean = (violations, phaseLabel) => {
      const isExpectedZodEval = (v) =>
        expectedZodEval !== null &&
        v.violated === "script-src" &&
        v.blocked === "eval" &&
        v.line === expectedZodEval.line &&
        Math.abs(Number(v.col || 0) - expectedZodEval.col) <= 24;

      const illegal = violations.filter((v) => !isExpectedZodEval(v));
      assert(illegal.length === 0, `[${phaseLabel}] Illegal CSP violation(s): ${JSON.stringify(illegal)}`);
      const zodEvals = violations.filter(isExpectedZodEval);
      assert(zodEvals.length <= 1, `[${phaseLabel}] Unexpected eval CSP count=${zodEvals.length} > 1`);
    };

    await cdp("Page.enable");
    await cdp("Runtime.enable");
    await cdp("Log.enable");

    // Pre-document CSP listener so startup-phase violations BEFORE iframe load are never missed!
    await cdp("Page.addScriptToEvaluateOnNewDocument", {
      source: `(() => {
        if (window.parent && window.parent !== window) {
          document.addEventListener("securitypolicyviolation", (e) => {
            try {
              window.parent.__cspViolations.push({
                violated: e.violatedDirective,
                effective: e.effectiveDirective,
                blocked: e.blockedURI,
                line: e.lineNumber,
                col: e.columnNumber,
              });
            } catch {}
          }, true);
        }
      })();`,
    });

    await cdp("Emulation.setDeviceMetricsOverride", { width: 1120, height: 760, deviceScaleFactor: 2, mobile: false });
    const screenshots = [];

    // --- G3A: 1120x760 Dark + 4-Tab Shortcuts + Lightbox + FTS Form + Strict CSP ---
    await cdp("Page.navigate", { url: `http://127.0.0.1:${port}/` });
    await sleep(400);
    const s1 = await shot("dark_1120_pulse.png", 1120, 760);
    if (s1) screenshots.push(s1);
    const darkPulse = await evalJS(`(async () => {
      const d = document.getElementById("f").contentDocument;
      const agentsCard = d.getElementById("p-agents-card");
      const agentsTxt = d.getElementById("p-agents-body")?.textContent || "";
      const restingCard = d.getElementById("pulse-resting-catalog");
      const restingTag = restingCard?.tagName || "";
      const restingVisible = Boolean(restingCard && !restingCard.hidden);
      const restingHasBtns = Boolean(d.getElementById("btn-resting-cases") && d.getElementById("btn-resting-catalog"));
      const restingText = restingCard?.textContent || "";
      const pollActive = Boolean(d.getElementById("btn-poll")?.classList.contains("active"));
      d.getElementById("btn-toggle-trace")?.click();
      await new Promise(r => setTimeout(r, 120));
      const tlHost = d.getElementById("p-trace-timeline");
      const tlVisible = Boolean(tlHost && !tlHost.hidden);
      const tlHasStory = Boolean(d.querySelector("#p-trace-timeline .story-timeline"));
      const tlStoryRounds = d.querySelectorAll("#p-trace-timeline .story-round").length;
      const tlStoryPaths = d.querySelectorAll("#p-trace-timeline .story-rail path").length;
      const tlTxt = tlHost?.textContent || "";
      const storyOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      return {
        storyOverflow,
        heroCount: d.querySelectorAll("#pane-pulse .hero-card").length,
        bluf: d.getElementById("bluf-text")?.textContent,
        agentsVisible: Boolean(agentsCard && !agentsCard.hidden),
        hasMainBadge: agentsTxt.includes("主代理"),
        hasStepsFrac: new RegExp("[0-9]+(?:/[0-9]+)? *步").test(agentsTxt),
        pollActive,
        tlVisible,
        tlHasStory,
        tlStoryRounds,
        tlStoryPaths,
        restingTag,
        restingVisible,
        restingHasBtns,
        restingHasAssets: new RegExp("[0-9]+").test(restingText),
        tlHasOffset: tlTxt.includes("Δt +2000ms"),
        tlHasL2: tlTxt.includes("L2"),
        tlHasWinM4: tlTxt.includes("模拟机") && tlTxt.includes("M4"),
        tlHasLoopMarker: tlTxt.includes("FAIL→M3"),
      };
    })()`);
    await shot("trace_timeline_wide.png", 1120, 760);
    const ganttToggleCheck = await evalJS(`(async () => {
      const d = document.getElementById("f").contentDocument;
      d.querySelector('#p-trace-timeline [data-trace-mode="gantt"]')?.click();
      await new Promise(r => setTimeout(r, 50));
      const tlLanes = d.querySelectorAll("#p-trace-timeline .trace-lane").length;
      const tlHasAxis = Boolean(d.querySelector("#p-trace-timeline .trace-axis"));
      const tlHasLife = d.querySelectorAll("#p-trace-timeline .trace-life").length >= 2;
      const tlHasCycle = Boolean(d.querySelector("#p-trace-timeline .trace-cycle-flow"));
      d.querySelector('#p-trace-timeline [data-trace-zoom="2"]')?.click();
      await new Promise(r => setTimeout(r, 40));
      const tlOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      d.querySelector('#p-trace-timeline [data-trace-mode="story"]')?.click();
      await new Promise(r => setTimeout(r, 40));
      d.getElementById("btn-toggle-trace")?.click();
      await new Promise(r => setTimeout(r, 50));
      const tlAfter = d.getElementById("p-trace-timeline");
      const tlCollapsedOk = Boolean(
        tlAfter &&
        tlAfter.hidden === true &&
        getComputedStyle(tlAfter).display === "none" &&
        tlAfter.getBoundingClientRect().height === 0
      );
      return { tlLanes, tlHasAxis, tlHasLife, tlHasCycle, tlOverflow, tlCollapsedOk };
    })()`);
    const expectedPollActive = Boolean(
      (fixtures.host?.solvers || []).length > 0 ||
      fixtures.host?.lock?.locked ||
      Number(fixtures.host?.agents?.active_count || 0) > 0,
    );
    const expectResting = (fixtures.host?.solvers || []).length === 0;
    assert(
      !darkPulse.storyOverflow &&
        !ganttToggleCheck.tlOverflow &&
        darkPulse.heroCount === 4 &&
        darkPulse.restingTag === "DIV" &&
        (expectResting ? (darkPulse.restingVisible && darkPulse.restingHasBtns && darkPulse.restingHasAssets) : !darkPulse.restingVisible) &&
        darkPulse.agentsVisible &&
        darkPulse.hasMainBadge &&
        darkPulse.hasStepsFrac &&
        darkPulse.pollActive === expectedPollActive &&
        darkPulse.tlVisible &&
        darkPulse.tlHasStory &&
        darkPulse.tlStoryRounds >= 2 &&
        darkPulse.tlStoryPaths >= 2 &&
        ganttToggleCheck.tlLanes >= 4 &&
        ganttToggleCheck.tlHasAxis &&
        ganttToggleCheck.tlHasLife &&
        ganttToggleCheck.tlHasCycle &&
        ganttToggleCheck.tlCollapsedOk &&
        darkPulse.tlHasLoopMarker &&
        darkPulse.tlHasOffset &&
        darkPulse.tlHasL2 &&
        darkPulse.tlHasWinM4,
      `Dark 1120x760 Pulse/Agents/Timeline check failed: ${JSON.stringify({ darkPulse, ganttToggleCheck })}`,
    );

    await shot("pulse_300_resting.png", 300, 780);
    const pulse300Rest = await evalJS(`(() => {
      const d = document.getElementById("f").contentDocument;
      const rc = d.getElementById("pulse-resting-catalog");
      return {
        overflowX: d.documentElement.scrollWidth > d.documentElement.clientWidth,
        restingVisible: Boolean(rc && !rc.hidden),
        hasBtns: Boolean(d.getElementById("btn-resting-cases") && d.getElementById("btn-resting-catalog")),
      };
    })()`);
    assert(!pulse300Rest.overflowX && (expectResting ? (pulse300Rest.restingVisible && pulse300Rest.hasBtns) : !pulse300Rest.restingVisible), `300px Pulse resting summary check failed: ${JSON.stringify(pulse300Rest)}`);
    await cdp("Emulation.setDeviceMetricsOverride", { width: 1120, height: 760, deviceScaleFactor: 2, mobile: false });
    await evalJS(`(() => { const f = document.getElementById("f"); f.style.width = "1120px"; f.style.height = "760px"; })()`);
    await sleep(60);

    const darkInteract = await evalJS(`(async () => {
      const w = document.getElementById("f").contentWindow;
      const d = document.getElementById("f").contentDocument;
      w.dispatchEvent(new KeyboardEvent("keydown", { key: "2", bubbles: true }));
      await new Promise(r => setTimeout(r, 150));
      const casesOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      const lineageSteps = d.querySelectorAll("#case-pipeline .pipe-step").length;
      const hasLineageRework = Boolean(d.querySelector("#case-pipeline .lineage-rework-banner") || !d.querySelector("#case-pipeline .lineage-grid"));
      const codeStepBtn = d.querySelector('#case-pipeline .pipe-step[data-lineage-mod="code"]');
      let lineageDetailOpened = true;
      if (codeStepBtn) {
        codeStepBtn.click();
        await new Promise(r => setTimeout(r, 40));
        lineageDetailOpened = Boolean(d.querySelector("#case-pipeline .lineage-detail-box"));
        codeStepBtn.click();
      }
      const bulletCount = d.querySelectorAll("#pane-cases .bullet-svg").length;
      const sparkCount = d.querySelectorAll("#pane-cases .spark-svg").length;
      // Test Brushing & Linking: click first group row -> active, click again -> cleared
      const gRow = d.querySelector("#pane-cases .group-row");
      let brushActive = false, brushCleared = false;
      if (gRow) {
        gRow.click();
        await new Promise(r => setTimeout(r, 60));
        brushActive = Boolean(d.querySelector("#pane-cases .group-row.brushed"));
        d.querySelector("#pane-cases .group-row.brushed")?.click();
        await new Promise(r => setTimeout(r, 60));
        brushCleared = !d.querySelector("#pane-cases .group-row.brushed");
      }
      // Test Single Viewer open (verify full-viewport width & height + 1x-6x zoom controls + dblclick toggle!) -> Esc close
      d.querySelector(".plot-card")?.click();
      await new Promise(r => setTimeout(r, 140));
      const lbOpen = Boolean(d.getElementById("lightbox")?.open);
      const lbSingleWidth = Math.round(d.querySelector("#lightbox .lb-box")?.getBoundingClientRect().width || 0);
      const lbViewportHeight = Math.round(d.querySelector("#lightbox .cmp-viewport")?.getBoundingClientRect().height || 0);
      const singleViewportTallOk = lbViewportHeight >= 420;
      let singleZoomOk = false;
      let singleZoomDebug = null;
      if (lbOpen) {
        d.getElementById("btn-zoom-in")?.click();
        const zInTxt = d.getElementById("btn-zoom-reset")?.textContent || "";
        d.querySelector('#lightbox [data-zoom-preset="3"]')?.click();
        const z3Txt = d.getElementById("btn-zoom-reset")?.textContent || "";
        const z3Tf = d.querySelector("#lightbox .cmp-zoom-layer")?.style.transform || "";
        const vpEl = d.querySelector("#lightbox .cmp-viewport");
        vpEl?.dispatchEvent(new w.MouseEvent("dblclick", { bubbles: true }));
        const zDblReset = d.getElementById("btn-zoom-reset")?.textContent || "";
        vpEl?.dispatchEvent(new w.MouseEvent("dblclick", { bubbles: true }));
        const zDblIn = d.getElementById("btn-zoom-reset")?.textContent || "";
        d.getElementById("btn-zoom-reset")?.click();
        singleZoomDebug = { zInTxt, z3Txt, z3Tf, zDblReset, zDblIn };
        singleZoomOk =
          zInTxt === "1.5×" &&
          z3Txt === "3×" &&
          z3Tf.includes("scale(3") &&
          zDblReset === "1×" &&
          zDblIn === "2.5×";
      }
      w.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await new Promise(r => setTimeout(r, 260));
      const lbClosed = !d.getElementById("lightbox")?.open;
      const rmCard = d.getElementById("case-roadmap-card");
      const hasRoadmapCard = Boolean(rmCard);
      let roadmapThumbCount = 0;
      let roadmapThumbLoaded = !hasRoadmapCard;
      if (rmCard) {
        rmCard.scrollIntoView({ block: "center" });
        for (let t = 0; t < 20; t++) {
          const slots = Array.from(d.querySelectorAll(".roadmap-thumb-btn .plot-thumb"));
          roadmapThumbCount = slots.length;
          const loadedCnt = slots.filter((s) => {
            const img = s.querySelector("img.thumb-img");
            return Boolean(img && img.classList.contains("loaded") && img.complete && img.naturalWidth > 0);
          }).length;
          if (roadmapThumbCount > 0 && loadedCnt === roadmapThumbCount) {
            roadmapThumbLoaded = true;
            break;
          }
          await new Promise(r => setTimeout(r, 100));
        }
      }
      let causalDrawerOpened = false;
      const causalBtn = d.getElementById("btn-toggle-causal-drawer");
      if (causalBtn) {
        causalBtn.click();
        await new Promise(r => setTimeout(r, 50));
        causalDrawerOpened = Boolean(d.getElementById("case-causal-drawer"));
        d.getElementById("btn-toggle-causal-drawer")?.click();
      }
      const hasTransparentCards = Boolean(d.getElementById("case-transparent-cards"));
      let theoryThumbLoaded = true;
      const thCard = d.querySelector(".theory-thumb-btn .plot-thumb");
      if (thCard) {
        theoryThumbLoaded = false;
        thCard.scrollIntoView({ block: "center" });
        for (let t = 0; t < 20; t++) {
          const img = thCard.querySelector("img.thumb-img");
          if (img && img.classList.contains("loaded") && img.complete && img.naturalWidth > 0) {
            theoryThumbLoaded = true;
            break;
          }
          await new Promise(r => setTimeout(r, 100));
        }
      }
      const wave4CasesOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      let desktopCasesToggleOk = false;
      const clBox = d.querySelector(".case-list");
      const clBtn = d.getElementById("btn-toggle-cases");
      if (clBox && clBtn) {
        const before = clBox.classList.contains("collapsed");
        clBtn.click();
        await new Promise(r => setTimeout(r, 30));
        const mid = clBox.classList.contains("collapsed");
        clBtn.click();
        await new Promise(r => setTimeout(r, 30));
        const after = clBox.classList.contains("collapsed");
        desktopCasesToggleOk = (mid !== before) && (after === before);
      }
      return { casesOverflow: casesOverflow || wave4CasesOverflow, desktopCasesToggleOk, lineageSteps, hasLineageRework, lineageDetailOpened, causalDrawerOpened, hasTransparentCards, theoryThumbLoaded, hasRoadmapCard, roadmapThumbCount, roadmapThumbLoaded, bulletCount, sparkCount, brushActive, brushCleared, lbOpen, lbSingleWidth, lbViewportHeight, singleViewportTallOk, singleZoomOk, singleZoomDebug, lbClosed };
    })()`);
    assert(!darkInteract.casesOverflow, "Dark 1120x760 Cases overflowX=true");
    assert(darkInteract.desktopCasesToggleOk, "Dark 1120x760 desktop #btn-toggle-cases click had no visual collapse effect");
    assert((darkInteract.lineageSteps === 7 || darkInteract.lineageSteps === 5) && darkInteract.hasLineageRework && darkInteract.lineageDetailOpened && darkInteract.causalDrawerOpened, `Cases 7-module lineage / causal drawer check failed: ${JSON.stringify(darkInteract)}`);
    if (fixtures.cases?.detail?.transparent_cards?.theory?.available) {
      assert(darkInteract.hasTransparentCards && darkInteract.theoryThumbLoaded, `Cases Baton 2/3 transparent_cards / source=theory check failed: ${JSON.stringify(darkInteract)}`);
    }
    if (fixtures.cases?.detail?.roadmap?.available) {
      assert(darkInteract.hasRoadmapCard && darkInteract.roadmapThumbCount > 0 && darkInteract.roadmapThumbLoaded, `Cases roadmap real image check failed (S3): ${JSON.stringify(darkInteract)}`);
    }
    assert(darkInteract.bulletCount > 0, `Expected Bullet Graph SVGs > 0, got ${darkInteract.bulletCount}`);
    assert(darkInteract.brushActive && darkInteract.brushCleared, `Brushing & Linking toggle failed: ${JSON.stringify(darkInteract)}`);
    assert(darkInteract.lbOpen && darkInteract.lbClosed && darkInteract.lbSingleWidth >= 400 && darkInteract.singleViewportTallOk && darkInteract.singleZoomOk, `Lightbox open/width/viewportTall/singleZoom/Esc failed: ${JSON.stringify(darkInteract)}`);
    const s2 = await shot("dark_1120_cases.png", 1120, 760);
    if (s2) screenshots.push(s2);

    // Test Dual-Image Compare Workbench (Pin A -> Compare B -> 2-up screenshot -> Blink Space -> Swipe -> Diff -> Esc)
    const cmpOpenCheck = await evalJS(`(async () => {
      const d = document.getElementById("f").contentDocument;
      const pinBtn = d.querySelector('.plot-pin-btn[data-pin-act="pin"]');
      pinBtn?.click();
      await new Promise(r => setTimeout(r, 80));
      const cmpBtn = d.querySelector('.plot-pin-btn[data-pin-act="compare"]');
      cmpBtn?.click();
      await new Promise(r => setTimeout(r, 180));
      return {
        open: Boolean(d.getElementById("lightbox")?.open),
        hasSide2Up: d.querySelectorAll(".cmp-pane").length === 2,
        overflowX: d.documentElement.scrollWidth > d.documentElement.clientWidth,
      };
    })()`);
    assert(cmpOpenCheck.open && cmpOpenCheck.hasSide2Up && !cmpOpenCheck.overflowX, `Compare 2-up check failed: ${JSON.stringify(cmpOpenCheck)}`);
    const sCmp = await shot("dark_1120_compare.png", 1120, 760);
    if (sCmp) screenshots.push(sCmp);

    const cmpModesCheck = await evalJS(`(async () => {
      const w = document.getElementById("f").contentWindow;
      const d = document.getElementById("f").contentDocument;
      // Check filmstrip rendered + clicking third item switches B image identity
      const films = [...d.querySelectorAll("#cmp-filmstrip .film-item")];
      const filmCount = films.length;
      const beforeTitle = d.querySelector(".lb-fn")?.textContent || "";
      if (films.length >= 3) {
        films[2].click();
        await new Promise(r => setTimeout(r, 120));
      }
      const afterFilmTitle = d.querySelector(".lb-fn")?.textContent || "";
      const filmSwitched = films.length < 3 || afterFilmTitle !== beforeTitle;

      // Check real transform scale(2.000) & dblclick reset scale(1)
      d.querySelector('[data-zoom-preset="2"]')?.click();
      await new Promise(r => setTimeout(r, 40));
      const zoomedTxt = d.getElementById("btn-zoom-reset")?.textContent || "";
      const zoomedTransform = d.querySelector(".cmp-zoom-layer")?.style.transform || "";
      d.querySelector(".cmp-viewport")?.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
      await new Promise(r => setTimeout(r, 40));
      const resetTxt = d.getElementById("btn-zoom-reset")?.textContent || "";
      const resetTransform = d.querySelector(".cmp-zoom-layer")?.style.transform || "";

      d.querySelector('[data-cmp-mode="blink"]')?.click();
      await new Promise(r => setTimeout(r, 50));
      const bBefore = d.querySelector(".cmp-badge")?.textContent || "";
      w.dispatchEvent(new KeyboardEvent("keydown", { key: " ", bubbles: true }));
      await new Promise(r => setTimeout(r, 50));
      const bAfter = d.querySelector(".cmp-badge")?.textContent || "";

      d.querySelector('[data-cmp-mode="swipe"]')?.click();
      await new Promise(r => setTimeout(r, 60));
      const hasSwipe = Boolean(d.getElementById("cmp-swipe-range"));
      // Direct pointer drag on swipe divider knob to ~72%
      const knob = d.getElementById("cmp-swipe-knob");
      const ov = d.getElementById("cmp-swipe-overlay");
      let swipeDraggedNum = -1;
      if (knob && ov) {
        const rect = ov.getBoundingClientRect();
        const x72 = rect.left + rect.width * 0.72;
        knob.dispatchEvent(new PointerEvent("pointerdown", { clientX: x72, pointerId: 1, bubbles: true }));
        knob.dispatchEvent(new PointerEvent("pointermove", { clientX: x72, pointerId: 1, bubbles: true }));
        knob.dispatchEvent(new PointerEvent("pointerup", { clientX: x72, pointerId: 1, bubbles: true }));
        await new Promise(r => setTimeout(r, 60));
        swipeDraggedNum = parseInt(d.getElementById("cmp-swipe-val")?.textContent || "-1", 10);
      }

      d.querySelector('[data-cmp-mode="diff"]')?.click();
      await new Promise(r => setTimeout(r, 50));
      const hasDiff = Boolean(d.querySelector(".cmp-diff-top"));
      w.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await new Promise(r => setTimeout(r, 260));
      const closed = !d.getElementById("lightbox")?.open;
      return { filmCount, filmSwitched, zoomedTxt, zoomedTransform, resetTxt, resetTransform, blinkToggled: bBefore !== bAfter, hasSwipe, swipeDraggedNum, hasDiff, closed };
    })()`);
    assert(
      cmpModesCheck.filmCount >= 2 &&
        cmpModesCheck.filmSwitched &&
        cmpModesCheck.zoomedTxt === "2×" &&
        /scale\(2(?:\.0+)?\)/.test(cmpModesCheck.zoomedTransform) &&
        cmpModesCheck.resetTxt === "1×" &&
        /scale\(1(?:\.0+)?\)/.test(cmpModesCheck.resetTransform) &&
        cmpModesCheck.blinkToggled &&
        cmpModesCheck.hasSwipe &&
        Math.abs(cmpModesCheck.swipeDraggedNum - 72) <= 3 &&
        cmpModesCheck.hasDiff &&
        cmpModesCheck.closed,
      `Compare modes/zoom/swipe check failed: ${JSON.stringify(cmpModesCheck)}`,
    );

    // Verify prefers-reduced-motion: reduce disables transitions cleanly
    await cdp("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
    const reducedOk = await evalJS(`(() => {
      const d = document.getElementById("f").contentDocument;
      return getComputedStyle(d.getElementById("toast")).transitionDuration === "0s";
    })()`);
    await cdp("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "no-preference" }] });
    assert(reducedOk, "prefers-reduced-motion: reduce did not disable transitions");

    const darkParity = await evalJS(`(async () => {
      const w = document.getElementById("f").contentWindow;
      const d = document.getElementById("f").contentDocument;
      w.dispatchEvent(new KeyboardEvent("keydown", { key: "3", bubbles: true }));
      await new Promise(r => setTimeout(r, 150));
      const hasPromoCard = Boolean(d.getElementById("parity-promo-card"));
      const hasProvCard = Boolean(d.getElementById("parity-prov-card"));
      const promoFilterBtns = d.querySelectorAll("#parity-promo-card [data-promo-filter]").length;
      const allPromoRows = d.querySelectorAll("#parity-promo-card .promo-row").length;
      d.querySelector('#parity-promo-card [data-promo-filter="DEMOTED"]')?.click();
      await new Promise(r => setTimeout(r, 40));
      d.querySelector('#parity-promo-card [data-promo-filter="ALL"]')?.click();
      await new Promise(r => setTimeout(r, 40));
      const restoredPromoRows = d.querySelectorAll("#parity-promo-card .promo-row").length;
      const parityOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      return { parityOverflow, parityRows: d.querySelectorAll("#pane-parity tbody tr").length, hasPromoCard, hasProvCard, promoFilterBtns, allPromoRows, restoredPromoRows };
    })()`);
    assert(!darkParity.parityOverflow, "Dark 1120x760 Parity overflowX=true");
    assert(darkParity.parityRows > 0 && darkParity.hasPromoCard && darkParity.hasProvCard && darkParity.promoFilterBtns === 5 && darkParity.allPromoRows >= 1 && darkParity.restoredPromoRows === darkParity.allPromoRows, `Dark 1120x760 Parity M3 check failed: ${JSON.stringify(darkParity)}`);
    const s3 = await shot("dark_1120_parity.png", 1120, 760);
    if (s3) screenshots.push(s3);

    const darkFts = await evalJS(`(async () => {
      const w = document.getElementById("f").contentWindow;
      const d = document.getElementById("f").contentDocument;
      w.dispatchEvent(new KeyboardEvent("keydown", { key: "/", bubbles: true }));
      await new Promise(r => setTimeout(r, 140));
      const poolCardsCount = d.querySelectorAll("#fts-asset-catalog .pool-card").length;
      let poolDetailOpened = false;
      let poolDetailInline = false;
      const firstPool = d.querySelector('#fts-asset-catalog [data-pool-id="M2"]');
      if (firstPool) {
        firstPool.click();
        await new Promise(r => setTimeout(r, 120));
        const box = d.getElementById("pool-detail-box");
        poolDetailOpened = Boolean(box);
        const selCard = d.querySelector('#fts-asset-catalog .pool-card.selected');
        poolDetailInline = Boolean(selCard && selCard.nextElementSibling === box);
      }
      // Test Spotlight quick-query starter pill triggers search directly
      const quickChip = d.querySelector("[data-quick-q]");
      const hasQuickChips = d.querySelectorAll("[data-quick-q]").length >= 3;
      let ftsSubmitNotDisabled = true;
      if (quickChip) {
        quickChip.click();
        ftsSubmitNotDisabled = !d.getElementById("fts-submit")?.disabled;
      } else {
        const inp = d.getElementById("fts-input");
        inp.value = "flatjoint";
        inp.dispatchEvent(new Event("input"));
        d.getElementById("fts-submit")?.click();
        ftsSubmitNotDisabled = !d.getElementById("fts-submit")?.disabled;
      }
      await new Promise(r => setTimeout(r, 140));
      const ftsOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      const ftsHits = d.querySelectorAll(".fts-item").length;
      // Clear search -> smoothly restores 7-pool resting catalog with quick chips preserved
      d.getElementById("fts-clear")?.click();
      await new Promise(r => setTimeout(r, 80));
      const restoredCatalog = Boolean(d.getElementById("fts-asset-catalog"));
      const restoredQuickChips = d.querySelectorAll("[data-quick-q]").length >= 3;
      const restoredOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      return { hasQuickChips, poolCardsCount, poolDetailOpened, poolDetailInline, ftsSubmitNotDisabled, ftsOverflow: ftsOverflow || restoredOverflow, ftsHits, restoredCatalog, restoredQuickChips };
    })()`);
    assert(darkFts.hasQuickChips && darkFts.restoredQuickChips && darkFts.ftsSubmitNotDisabled && !darkFts.ftsOverflow && darkFts.ftsHits > 0 && darkFts.restoredCatalog, `Dark 1120x760 FTS / 7-pool catalog check failed: ${JSON.stringify(darkFts)}`);
    if (fixtures.parity?.asset_catalog) {
      assert(darkFts.poolCardsCount === 7 && darkFts.poolDetailOpened && darkFts.poolDetailInline, `7-pool catalog inline accordion failed: ${JSON.stringify(darkFts)}`);
    }
    const sFtsWide = await shot("dark_1120_fts.png", 1120, 760);
    if (sFtsWide) screenshots.push(sFtsWide);

    const darkLinks = await evalJS(`(async () => {
      const w = document.getElementById("f").contentWindow;
      const d = document.getElementById("f").contentDocument;
      w.dispatchEvent(new KeyboardEvent("keydown", { key: "1", bubbles: true }));
      await new Promise(r => setTimeout(r, 80));
      // Test Pulse 1-line link strip jumps cleanly to 5·链路
      d.getElementById("pulse-link-strip")?.click();
      await new Promise(r => setTimeout(r, 100));
      const linksActive = Boolean(d.getElementById("pane-links")?.classList.contains("active"));
      const linksNodes = d.querySelectorAll("#pane-links .topo-node").length;
      const linksSwimlanes = d.querySelectorAll("#pane-links .sw-lane").length;
      const scenarioChips = d.querySelectorAll('#pane-links [data-link-scenario]').length;
      d.querySelector('#pane-links [data-link-scenario="v2"]')?.click();
      await new Promise(r => setTimeout(r, 40));
      const v2DimmedSsh = Boolean(d.querySelector('#pane-links .topo-node[data-node-id="ssh"].topo-dim'));
      d.querySelector('#pane-links [data-link-scenario="all"]')?.click();
      await new Promise(r => setTimeout(r, 40));
      const paneEl = d.getElementById("pane-links");
      const linksOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth || (paneEl ? paneEl.scrollWidth > paneEl.clientWidth + 1 : false);
      d.querySelector('#pane-links .topo-node[data-node-id="repos"]')?.click();
      await new Promise(r => setTimeout(r, 50));
      const drawerOpened = Boolean(d.getElementById("topo-inspector")?.classList.contains("open"));
      const reposInspTxt = d.getElementById("topo-inspector")?.textContent || "";
      d.getElementById("btn-drawer-close")?.click();
      await new Promise(r => setTimeout(r, 40));
      const drawerClosed = !Boolean(d.getElementById("topo-inspector")?.classList.contains("open"));
      return { linksActive, linksNodes, linksSwimlanes, drawerOpened, drawerClosed, scenarioChips, v2DimmedSsh, linksOverflow, reposInspOk: reposInspTxt.includes("itasca-geolab") && reposInspTxt.includes("itasca-mcp"), reposInspHead: reposInspTxt.replace(/\s+/g, " ").trim().slice(0, 90) };
    })()`);
    assert(darkLinks.linksActive && darkLinks.linksNodes === 11 && darkLinks.linksSwimlanes === 3 && darkLinks.drawerOpened && darkLinks.drawerClosed && darkLinks.scenarioChips === 4 && darkLinks.v2DimmedSsh && !darkLinks.linksOverflow && darkLinks.reposInspOk, `Dark 1120x760 5·链路 check failed: ${JSON.stringify(darkLinks)}`);
    const sLinksWide = await shot("dark_1120_links.png", 1120, 760);
    if (sLinksWide) screenshots.push(sLinksWide);

    // Fault-injection checks on 5·链路: (A) 9011 online -> hung fault vs 9012 standby + manual override, (B) Tailscale DERP + SSH fallback degraded
    const linkFaultChecks = await evalJS(`(async () => {
      const d = document.getElementById("f").contentDocument;
      window.__hostMode = "bridge_9011_online";
      d.getElementById("btn-links-recheck")?.click();
      await new Promise(r => setTimeout(r, 100));
      const b9011Online = Boolean(d.querySelector('.topo-node[data-node-id="b9011"].tone-ok'));
      d.querySelector('.topo-node[data-node-id="b9011"]')?.click();
      await new Promise(r => setTimeout(r, 40));
      const b9011OnlineInsp = d.getElementById("topo-inspector")?.textContent || "";
      const b9011CapsOk = b9011OnlineInsp.includes("v0.6.16") && b9011OnlineInsp.includes("inst-9011-a") && b9011OnlineInsp.includes("plot_ast_guard");

      window.__hostMode = "bridge_9011_fault";
      d.getElementById("btn-links-recheck")?.click();
      await new Promise(r => setTimeout(r, 100));
      const b9011Fault = Boolean(d.querySelector('.topo-node[data-node-id="b9011"].tone-fault'));
      const b9012Standby = Boolean(d.querySelector('.topo-node[data-node-id="b9012"].tone-standby'));
      const b9011Selected = Boolean(d.querySelector('.topo-node[data-node-id="b9011"].active'));
      // Verify manual inspection is NOT hijacked by ongoing error_hop
      d.querySelector('.topo-node[data-node-id="host"]')?.click();
      await new Promise(r => setTimeout(r, 40));
      const manualHostOverrideOk = Boolean(d.querySelector('.topo-node[data-node-id="host"].active'));

      window.__hostMode = "derp_degraded";
      d.getElementById("btn-links-recheck")?.click();
      await new Promise(r => setTimeout(r, 100));
      const tsWarn = Boolean(d.querySelector('.topo-node[data-node-id="tailscale"].tone-warn'));
      const sshWarn = Boolean(d.querySelector('.topo-node[data-node-id="ssh"].tone-warn'));
      const winStillOk = Boolean(d.querySelector('.topo-node[data-node-id="win"].tone-ok'));

      window.__hostMode = "v2_offline";
      d.getElementById("btn-links-recheck")?.click();
      await new Promise(r => setTimeout(r, 100));
      const v2Fault = Boolean(d.querySelector('.topo-node[data-node-id="v2_supervisor"].tone-fault'));
      const v2Selected = Boolean(d.querySelector('.topo-node[data-node-id="v2_supervisor"].active'));
      const sshStillOkDuringV2Outage = Boolean(d.querySelector('.topo-node[data-node-id="ssh"].tone-ok'));

      window.__hostMode = "normal";
      d.getElementById("btn-links-recheck")?.click();
      await new Promise(r => setTimeout(r, 90));
      return {
        b9011Fault, b9012Standby, b9011Selected, manualHostOverrideOk, tsWarn, sshWarn, winStillOk, b9011Online, b9011CapsOk,
        v2Fault, v2Selected, sshStillOkDuringV2Outage,
        cspViolations: window.__cspViolations,
        maxInFlight: window.__maxInFlight,
      };
    })()`);
    assert(
      linkFaultChecks.b9011Fault &&
        linkFaultChecks.b9012Standby &&
        linkFaultChecks.b9011Selected &&
        linkFaultChecks.manualHostOverrideOk &&
        linkFaultChecks.tsWarn &&
        linkFaultChecks.sshWarn &&
        linkFaultChecks.winStillOk &&
        linkFaultChecks.b9011Online &&
        linkFaultChecks.b9011CapsOk &&
        linkFaultChecks.v2Fault &&
        linkFaultChecks.v2Selected &&
        linkFaultChecks.sshStillOkDuringV2Outage,
      `5·链路 fault-injection assertions failed: ${JSON.stringify(linkFaultChecks)}`,
    );
    assertCspClean(linkFaultChecks.cspViolations, "dark-1120");
    assert(linkFaultChecks.maxInFlight <= 4, `Exceeded Antigravity 4-in-flight cap: ${linkFaultChecks.maxInFlight}`);

    // --- G3B: 360x780 Light Theme + 4-Solver Heavy Load + @container Narrow Adaptation ---
    await evalJS(`(() => {
      window.__theme = "light";
      window.__hostMode = "heavy";
      window.__caps = { serverTools: {}, updateModelContext: {} };
      window.__reloadFrame("run=light360");
    })()`);
    await sleep(400);
    const s4 = await shot("light_360_heavy_pulse.png", 360, 780);
    if (s4) screenshots.push(s4);
    const lightHeavy = await evalJS(`(() => {
      const d = document.getElementById("f").contentDocument;
      const pane = d.getElementById("pane-pulse");
      pane.scrollTop = pane.scrollHeight;
      const pidTh = d.querySelector("#p-proc-table th.col-hide-sm");
      return {
        dataTheme: d.documentElement.getAttribute("data-theme"),
        bodyBg: getComputedStyle(d.body).backgroundColor,
        overflowX: d.documentElement.scrollWidth > d.documentElement.clientWidth,
        solverRows: d.querySelectorAll("#p-proc-table tbody tr").length,
        pidHidden: pidTh ? getComputedStyle(pidTh).display === "none" : false,
      };
    })()`);
    assert(lightHeavy.dataTheme === "light", `Expected data-theme=light, got ${lightHeavy.dataTheme}`);
    assert(lightHeavy.bodyBg === "rgb(245, 247, 251)", `Light fallback bodyBg mismatch: ${lightHeavy.bodyBg}`);
    assert(!lightHeavy.overflowX, "Light 360x780 Heavy Pulse overflowX=true");
    assert(lightHeavy.solverRows === 4 && lightHeavy.pidHidden, `Heavy solver @container check failed: ${JSON.stringify(lightHeavy)}`);
    const s5 = await shot("light_360_heavy_solvers.png", 360, 780);
    if (s5) screenshots.push(s5);

    // --- G4A: SWR/SIE Stale Bar + Singleflight Double-Click Dedupe ---
    await evalJS(`(() => {
      document.getElementById("f").contentDocument.querySelector('.tab-btn[data-tab="cases"]')?.click();
    })()`);
    await sleep(220);
    await evalJS(`(() => {
      window.__casesMode = "fail";
      document.getElementById("f").contentDocument.getElementById("btn-refresh")?.click();
    })()`);
    await sleep(220);
    const staleCheck = await evalJS(`(() => {
      const d = document.getElementById("f").contentDocument;
      return {
        overflowX: d.documentElement.scrollWidth > d.documentElement.clientWidth,
        hasStaleBar: Boolean(d.querySelector("#pane-cases .stale-bar")),
        keptRows: d.querySelectorAll("#case-rows .case-row").length,
      };
    })()`);
    assert(!staleCheck.overflowX, "Light 360x780 Cases Stale overflowX=true");
    assert(staleCheck.hasStaleBar && staleCheck.keptRows > 0, `Cases SWR/SIE stale check failed: ${JSON.stringify(staleCheck)}`);
    const s6 = await shot("light_360_cases_stale.png", 360, 780);
    if (s6) screenshots.push(s6);

    await evalJS(`(() => {
      window.__casesMode = "normal";
      window.__plotDelayMs = 400;
      window.__calls = [];
      const d = document.getElementById("f").contentDocument;
      const btn = d.querySelector(".plot-card");
      if (btn) { btn.click(); btn.click(); }
    })()`);
    await sleep(160);
    const lightCspAndSf = await evalJS(`({
      sfCalls: window.__calls.filter(c => c.name === "cockpit_get_plot_image" && c.args.max_width === 1100).length,
      cspViolations: window.__cspViolations,
      maxInFlight: window.__maxInFlight,
    })`);
    assert(lightCspAndSf.sfCalls === 1, `Expected singleflight @1100 calls=1, got ${lightCspAndSf.sfCalls}`);
    // Wait for singleflight dialog & close it, then verify 360x780 Narrow Compare Modal + Pinch-to-Zoom + Host CSS Variable Override
    await sleep(320);
    await evalJS(`document.getElementById("f").contentWindow.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }))`);
    await sleep(260);
    const narrowCmpCheck = await evalJS(`(async () => {
      window.__plotDelayMs = 25;
      const d = document.getElementById("f").contentDocument;
      d.querySelector('.plot-pin-btn[data-pin-act="pin"]')?.click();
      await new Promise(r => setTimeout(r, 80));
      d.querySelector('.plot-pin-btn[data-pin-act="compare"]')?.click();
      await new Promise(r => setTimeout(r, 180));
      const open = Boolean(d.getElementById("lightbox")?.open);
      const isBlinkDefault = Boolean(d.querySelector('[data-cmp-mode="blink"].active'));
      const vp = d.querySelector(".cmp-viewport");
      const parseScale = () => {
        const tf = d.querySelector(".cmp-zoom-layer")?.style.transform || "";
        const m = tf.match(/scale\\(([-+0-9.eE]+)\\)/);
        return m ? Number(m[1]) : NaN;
      };
      const pinchEv = new WheelEvent("wheel", { deltaY: -30, ctrlKey: true, cancelable: true, bubbles: true });
      const pinchPrevented = !vp?.dispatchEvent(pinchEv);
      await new Promise(r => setTimeout(r, 30));
      const scaleAfterPinch = parseScale();
      const pinchZoomTxt = d.getElementById("btn-zoom-reset")?.textContent || "";
      // Horizontal trackpad scroll (deltaY === 0) must NOT change zoom
      vp?.dispatchEvent(new WheelEvent("wheel", { deltaX: 40, deltaY: 0, ctrlKey: false, cancelable: true, bubbles: true }));
      const scaleAfterZeroDelta = parseScale();
      // Extreme pinch must clamp at <= 6 and stay finite; then restore to pinch scale for clean screenshot
      vp?.dispatchEvent(new WheelEvent("wheel", { deltaY: -500, ctrlKey: true, cancelable: true, bubbles: true }));
      vp?.dispatchEvent(new WheelEvent("wheel", { deltaY: -500, ctrlKey: true, cancelable: true, bubbles: true }));
      vp?.dispatchEvent(new WheelEvent("wheel", { deltaY: -500, ctrlKey: true, cancelable: true, bubbles: true }));
      const scaleClampedMax = parseScale();
      d.getElementById("btn-zoom-reset")?.click();
      vp?.dispatchEvent(new WheelEvent("wheel", { deltaY: -30, ctrlKey: true, cancelable: true, bubbles: true }));
      await new Promise(r => setTimeout(r, 30));
      const overflowX = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      return { open, isBlinkDefault, pinchPrevented, scaleAfterPinch, scaleAfterZeroDelta, scaleClampedMax, pinchZoomTxt, overflowX };
    })()`);
    assert(
      narrowCmpCheck.open &&
        narrowCmpCheck.isBlinkDefault &&
        narrowCmpCheck.pinchPrevented &&
        Number.isFinite(narrowCmpCheck.scaleAfterPinch) &&
        narrowCmpCheck.scaleAfterPinch > 1.05 &&
        narrowCmpCheck.scaleAfterPinch <= 6 &&
        narrowCmpCheck.scaleAfterZeroDelta === narrowCmpCheck.scaleAfterPinch &&
        Number.isFinite(narrowCmpCheck.scaleClampedMax) &&
        narrowCmpCheck.scaleClampedMax <= 6.001 &&
        narrowCmpCheck.scaleClampedMax >= 5.9 &&
        /^\d+(?:\.\d)?×$/.test(narrowCmpCheck.pinchZoomTxt) &&
        !narrowCmpCheck.overflowX,
      `360px Compare modal / pinch-zoom check failed: ${JSON.stringify(narrowCmpCheck)}`,
    );
    const s7 = await shot("light_360_compare.png", 360, 780);
    if (s7) screenshots.push(s7);

    const hostVarCheck = await evalJS(`(async () => {
      const w = document.getElementById("f").contentWindow;
      const d = document.getElementById("f").contentDocument;
      w.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await new Promise(r => setTimeout(r, 260));
      w.postMessage({
        jsonrpc: "2.0",
        method: "ui/notifications/host-context-changed",
        params: {
          theme: "light",
          styles: { variables: { "--color-background-primary": "#eef2f6", "--color-background-secondary": "#fcfdff", "--color-text-primary": "#111827" } },
        },
      }, "*");
      await new Promise(r => setTimeout(r, 80));
      return {
        bodyBg: getComputedStyle(d.body).backgroundColor,
        overflowX: d.documentElement.scrollWidth > d.documentElement.clientWidth,
        cspViolations: window.__cspViolations,
        maxInFlight: window.__maxInFlight,
      };
    })()`);
    assert(hostVarCheck.bodyBg === "rgb(238, 242, 246)" && !hostVarCheck.overflowX, `Host CSS variable override failed: ${JSON.stringify(hostVarCheck)}`);
    // 360px Light SSH-outage fault isolation test on 5·链路
    const narrowLinkFault = await evalJS(`(async () => {
      const d = document.getElementById("f").contentDocument;
      d.querySelector('.tab-btn[data-tab="links"]')?.click();
      await new Promise(r => setTimeout(r, 90));
      window.__hostMode = "fail";
      d.getElementById("btn-links-recheck")?.click();
      await new Promise(r => setTimeout(r, 120));
      const hostOk = Boolean(d.querySelector('.topo-node[data-node-id="host"].tone-ok'));
      const mcpOk = Boolean(d.querySelector('.topo-node[data-node-id="mcp"].tone-ok'));
      const v2StillOk = Boolean(d.querySelector('.topo-node[data-node-id="v2_supervisor"].tone-ok'));
      const sshFault = Boolean(d.querySelector('.topo-node[data-node-id="ssh"].tone-fault'));
      const visibleVpipes = Array.from(d.querySelectorAll('#pane-links .topo-vpipe-svg')).filter((el) => el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0).length;
      const unreachableCnt = d.querySelectorAll('#pane-links .topo-node.tone-unreachable').length;
      const paneEl = d.getElementById("pane-links");
      const overflowX = d.documentElement.scrollWidth > d.documentElement.clientWidth || (paneEl ? paneEl.scrollWidth > paneEl.clientWidth + 1 : false);
      return { hostOk, mcpOk, v2StillOk, sshFault, visibleVpipes, unreachableCnt, overflowX, cspViolations: window.__cspViolations, maxInFlight: window.__maxInFlight };
    })()`);
    assert(
      narrowLinkFault.hostOk &&
        narrowLinkFault.mcpOk &&
        narrowLinkFault.v2StillOk &&
        narrowLinkFault.sshFault &&
        narrowLinkFault.visibleVpipes >= 3 &&
        narrowLinkFault.unreachableCnt === 6 &&
        !narrowLinkFault.overflowX,
      `360px 5·链路 SSH fault isolation failed: ${JSON.stringify(narrowLinkFault)}`,
    );
    const sLinksFault360 = await shot("light_360_links_fault.png", 360, 780);
    if (sLinksFault360) screenshots.push(sLinksFault360);

    // 360px Light 4·知识库 visual & overflow check
    const narrowFtsCheck = await evalJS(`(async () => {
      const d = document.getElementById("f").contentDocument;
      d.querySelector('.tab-btn[data-tab="fts"]')?.click();
      await new Promise(r => setTimeout(r, 80));
      const inp = d.getElementById("fts-input");
      if (inp) {
        inp.value = "flatjoint";
        inp.dispatchEvent(new Event("input"));
      }
      d.getElementById("fts-submit")?.click();
      await new Promise(r => setTimeout(r, 140));
      return {
        ftsHits: d.querySelectorAll(".fts-item").length,
        overflowX: d.documentElement.scrollWidth > d.documentElement.clientWidth,
      };
    })()`);
    assert(narrowFtsCheck.ftsHits > 0 && !narrowFtsCheck.overflowX, `360px 4·知识库 check failed: ${JSON.stringify(narrowFtsCheck)}`);
    const sFts360 = await shot("light_360_fts.png", 360, 780);
    if (sFts360) screenshots.push(sFts360);
    await evalJS(`(async () => {
      const d = document.getElementById("f").contentDocument;
      d.querySelector('.tab-btn[data-tab="links"]')?.click();
      await new Promise(r => setTimeout(r, 60));
    })()`);
    // 480px split-pane + reduced-motion SVG flow check
    await cdp("Emulation.setDeviceMetricsOverride", { width: 480, height: 780, deviceScaleFactor: 2, mobile: false });
    await evalJS(`(() => { const f = document.getElementById("f"); f.style.width = "480px"; f.style.height = "780px"; })()`);
    await cdp("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
    await sleep(90);
    const split480Check = await evalJS(`(() => {
      const d = document.getElementById("f").contentDocument;
      const visibleVpipes = Array.from(d.querySelectorAll('#pane-links .topo-vpipe-svg')).filter((el) => el.getBoundingClientRect().width > 0).length;
      const flowEl = d.querySelector('#pane-links .topo-flow-down');
      const animName = flowEl ? getComputedStyle(flowEl).animationName : "none";
      const overflowX = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      return { visibleVpipes, animName, overflowX };
    })()`);
    assert(split480Check.visibleVpipes >= 3 && split480Check.animName === "none" && !split480Check.overflowX, `480px split-pane / reduced-motion check failed: ${JSON.stringify(split480Check)}`);
    await cdp("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "no-preference" }] });
    // Ultra-narrow 300x780 check: page must stay overflowX=false across 5-tab bar, 1·脉搏 Agents card, and 2·算例 pre_run fallback
    await cdp("Emulation.setDeviceMetricsOverride", { width: 300, height: 780, deviceScaleFactor: 2, mobile: false });
    await evalJS(`(() => { const f = document.getElementById("f"); f.style.width = "300px"; f.style.height = "780px"; })()`);
    await sleep(100);
    const pulse300Pre = await evalJS(`(async () => {
      const d = document.getElementById("f").contentDocument;
      const linksOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      d.querySelector('.tab-btn[data-tab="pulse"]')?.click();
      await new Promise(r => setTimeout(r, 70));
      d.getElementById("btn-toggle-trace")?.click();
      await new Promise(r => setTimeout(r, 120));
      const pulseOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      const pulseAgentsVisible = Boolean(d.getElementById("p-agents-card") && !d.getElementById("p-agents-card").hidden);
      const pulseTimelineVisible = Boolean(d.getElementById("p-trace-timeline") && !d.getElementById("p-trace-timeline").hidden);
      const pulseTimelineHasStory = Boolean(d.querySelector("#p-trace-timeline .story-timeline") && d.querySelector("#p-trace-timeline .story-round"));
      return { linksOverflow, pulseOverflow, pulseAgentsVisible, pulseTimelineVisible, pulseTimelineHasStory };
    })()`);
    assert(
      !pulse300Pre.linksOverflow &&
        !pulse300Pre.pulseOverflow &&
        pulse300Pre.pulseAgentsVisible &&
        pulse300Pre.pulseTimelineVisible &&
        pulse300Pre.pulseTimelineHasStory,
      `300px trace timeline check failed: ${JSON.stringify(pulse300Pre)}`,
    );
    await shot("trace_timeline_300.png", 300, 780);
    const ultraNarrowCheck = await evalJS(`(async () => {
      const d = document.getElementById("f").contentDocument;
      const tabCount = d.querySelectorAll("#top-tabs .tab-btn").length;
      const pulseOverflow = ${pulse300Pre.pulseOverflow};
      const pulseAgentsVisible = ${pulse300Pre.pulseAgentsVisible};
      const pulseTimelineVisible = ${pulse300Pre.pulseTimelineVisible};
      d.getElementById("btn-toggle-trace")?.click();
      const linksOverflow = ${pulse300Pre.linksOverflow};
      window.__casesMode = "prerun";
      window.__casesPreVer = "v1";
      d.querySelector('.tab-btn[data-tab="cases"]')?.click();
      await new Promise(r => setTimeout(r, 80));
      d.getElementById("btn-refresh")?.click();
      await new Promise(r => setTimeout(r, 140));
      d.querySelector('.seg-btn[data-sub="log"]')?.click();
      await new Promise(r => setTimeout(r, 80));
      const preRun1 = d.querySelector(".prerun-wrap")?.textContent || "";
      const hasAttachBtn1 = Boolean(d.getElementById("btn-attach-log"));
      window.__casesPreVer = "v2";
      d.getElementById("btn-refresh")?.click();
      await new Promise(r => setTimeout(r, 140));
      const preRun2 = d.querySelector(".prerun-wrap")?.textContent || "";
      const hasAttachBtn2 = Boolean(d.getElementById("btn-attach-log"));
      const preRunOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      d.querySelector('.tab-btn[data-tab="parity"]')?.click();
      await new Promise(r => setTimeout(r, 90));
      const parityNarrowOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      d.querySelector('.tab-btn[data-tab="fts"]')?.click();
      await new Promise(r => setTimeout(r, 90));
      const ftsNarrowOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      window.__casesMode = "normal";
      d.querySelector('.tab-btn[data-tab="cases"]')?.click();
      await new Promise(r => setTimeout(r, 80));
      d.getElementById("btn-refresh")?.click();
      await new Promise(r => setTimeout(r, 140));
      d.querySelector('.seg-btn[data-sub="overview"]')?.click();
      await new Promise(r => setTimeout(r, 60));
      d.getElementById("btn-toggle-causal-drawer")?.click();
      await new Promise(r => setTimeout(r, 50));
      const casesDrawerNarrowOverflow = d.documentElement.scrollWidth > d.documentElement.clientWidth;
      d.getElementById("btn-toggle-causal-drawer")?.click();
      return {
        tabCount,
        overflowX: linksOverflow || pulseOverflow || preRunOverflow || parityNarrowOverflow || ftsNarrowOverflow || casesDrawerNarrowOverflow,
        pulseAgentsVisible,
        pulseTimelineVisible,
        preRun1Ok: preRun1.includes("Audit revision: v1"),
        preRun2Ok: preRun2.includes("Audit revision: v2") && !preRun2.includes("暂无日志输出"),
        hasAttachBtn: hasAttachBtn1 || hasAttachBtn2,
      };
    })()`);
    assert(
      ultraNarrowCheck.tabCount === 5 &&
        !ultraNarrowCheck.overflowX &&
        ultraNarrowCheck.pulseAgentsVisible &&
        ultraNarrowCheck.pulseTimelineVisible &&
        ultraNarrowCheck.preRun1Ok &&
        ultraNarrowCheck.preRun2Ok &&
        !ultraNarrowCheck.hasAttachBtn,
      `300px ultra-narrow / Agents / pre_run check failed: ${JSON.stringify(ultraNarrowCheck)}`,
    );
    await cdp("Emulation.setDeviceMetricsOverride", { width: 360, height: 780, deviceScaleFactor: 2, mobile: false });
    await evalJS(`(() => { const f = document.getElementById("f"); f.style.width = "360px"; f.style.height = "780px"; })()`);
    // Verify light-360 phase CSP AFTER all light-360 fault injections!
    assertCspClean(narrowLinkFault.cspViolations, "light-360");
    assert(narrowLinkFault.maxInFlight <= 4, `Exceeded Antigravity 4-in-flight cap: ${narrowLinkFault.maxInFlight}`);

    // --- G4B: Global View (No updateModelContext) + Initial Cases Fatal Card + Circuit Breaker ---
    await evalJS(`(() => {
      window.__caps = { serverTools: {} };
      window.__hostMode = "normal";
      window.__casesMode = "fail";
      window.__plotDelayMs = 25;
      window.__reloadFrame("run=global_fatal");
    })()`);
    await sleep(360);
    const fatalAndGlobal = await evalJS(`(async () => {
      const d = document.getElementById("f").contentDocument;
      d.querySelector('.tab-btn[data-tab="cases"]')?.click();
      await new Promise(r => setTimeout(r, 150));
      const hasFatalCard = Boolean(d.querySelector("#pane-cases .fatal-err-card"));
      const hasRetryBtn = Boolean(d.getElementById("btn-retry-cases"));
      window.__casesMode = "normal";
      d.getElementById("btn-retry-cases")?.click();
      await new Promise(r => setTimeout(r, 180));
      const recoveredRows = d.querySelectorAll("#case-rows .case-row").length;
      d.querySelector('.seg-btn[data-sub="log"]')?.click();
      await new Promise(r => setTimeout(r, 80));
      const c1 = d.querySelectorAll("#pane-cases .btn-action").length;
      d.querySelector('.tab-btn[data-tab="parity"]')?.click();
      await new Promise(r => setTimeout(r, 140));
      const c2 = d.querySelectorAll("#pane-parity .btn-action, #pane-parity [data-inc]").length;
      d.querySelector('.tab-btn[data-tab="fts"]')?.click();
      await new Promise(r => setTimeout(r, 80));
      const inp = d.getElementById("fts-input");
      inp.value = "flatjoint"; inp.dispatchEvent(new Event("input"));
      d.getElementById("fts-submit")?.click();
      await new Promise(r => setTimeout(r, 140));
      const c3 = d.querySelectorAll("#pane-fts .btn-action").length;

      window.__hostMode = "fail";
      for (let i = 0; i < 3; i++) {
        d.getElementById("btn-refresh")?.click();
        await new Promise(r => setTimeout(r, 90));
      }
      const after3Fails = d.getElementById("btn-poll")?.textContent;
      const pollErrStyled = Boolean(d.getElementById("btn-poll")?.classList.contains("err") && !d.getElementById("btn-poll")?.classList.contains("active"));
      const errBarVisible = !d.getElementById("error-bar")?.hidden;
      const blufNotOk = !d.getElementById("bluf-dot")?.className.includes("ok");
      d.getElementById("btn-refresh")?.click();
      await new Promise(r => setTimeout(r, 90));
      const afterHalfOpenFail = d.getElementById("btn-poll")?.textContent;

      window.__hostMode = "sys_degraded";
      d.getElementById("btn-refresh")?.click();
      await new Promise(r => setTimeout(r, 100));
      const degradedBannerVisible = !d.getElementById("error-bar")?.hidden;
      const degradedBlufWarn = d.getElementById("bluf-dot")?.className.includes("warn");

      return {
        hasFatalCard, hasRetryBtn, recoveredRows,
        globalContextBtns: c1 + c2 + c3,
        globalContextRpcCalls: window.__rpcMethods.filter(m => m === "ui/update-model-context").length,
        after3Fails, pollErrStyled, afterHalfOpenFail, errBarVisible, blufNotOk,
        degradedBannerVisible, degradedBlufWarn,
        cspViolations: window.__cspViolations,
        maxInFlight: window.__maxInFlight,
      };
    })()`);
    assert(fatalAndGlobal.hasFatalCard && fatalAndGlobal.hasRetryBtn && fatalAndGlobal.recoveredRows > 0, `Cases fatal/recover failed: ${JSON.stringify(fatalAndGlobal)}`);
    assert(fatalAndGlobal.globalContextBtns === 0, `Global view leaked ${fatalAndGlobal.globalContextBtns} updateModelContext button(s)`);
    assert(fatalAndGlobal.globalContextRpcCalls === 0, `Global view sent ${fatalAndGlobal.globalContextRpcCalls} ui/update-model-context RPC(s)`);
    assert(fatalAndGlobal.after3Fails === "● 已熔断" && fatalAndGlobal.pollErrStyled && fatalAndGlobal.afterHalfOpenFail === "● 已熔断", `Circuit breaker failed: ${JSON.stringify(fatalAndGlobal)}`);
    assert(fatalAndGlobal.errBarVisible && fatalAndGlobal.blufNotOk, "Host failure did not display honest error state");
    assert(fatalAndGlobal.degradedBannerVisible && fatalAndGlobal.degradedBlufWarn, "sys_probe_ok=false did not degrade honestly");
    assertCspClean(fatalAndGlobal.cspViolations, "global-fatal");
    assert(fatalAndGlobal.maxInFlight <= 4, `Exceeded Antigravity 4-in-flight cap: ${fatalAndGlobal.maxInFlight}`);

    // Cross-check independent browser Log.entryAdded CSP logs (excluding only Zod eval probe if logged)
    const unexpectedBrowserCsp = browserCspLogs.filter((l) => !/unsafe-eval/i.test(l.text));
    assert(unexpectedBrowserCsp.length === 0, `Browser CSP log violation(s): ${JSON.stringify(unexpectedBrowserCsp)}`);
    assert(runtimeErrors.length === 0, `Chrome runtime exceptions: ${runtimeErrors.join(" | ")}`);
    assert(consoleErrors.length === 0, `Chrome console errors: ${consoleErrors.join(" | ")}`);

    runOut = {
      maxInFlight: fatalAndGlobal.maxInFlight,
      lightBodyBg: lightHeavy.bodyBg,
      screenshots,
    };
  } catch (e) {
    runErr = e;
  } finally {
    try { ws?.close(); } catch {}
    if (chrome) {
      await terminateChild(chrome, 1500);
      activeChildren.delete(chrome);
    }
    if (server) {
      await new Promise((resolve) => server.close(() => resolve()));
    }
    if (userDataDir) {
      let cleanErr = null;
      try {
        fs.rmSync(userDataDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 80 });
        if (fs.existsSync(userDataDir)) cleanErr = new Error(`Failed to remove Chrome profile dir: ${userDataDir}`);
        else tempDirsToClean.delete(userDataDir);
      } catch (e) {
        cleanErr = new Error(`Chrome profile cleanup failed (${userDataDir}): ${e.message}`);
      }
      if (cleanErr && !runErr) runErr = cleanErr;
    }
  }
  if (runErr) throw runErr;
  return runOut;
}

/* ==================== MAIN VERIFICATION PIPELINE ==================== */

async function runVerification(opts) {
  fs.mkdirSync(opts.outDir, { recursive: true });
  const gates = [];
  const tAll = performance.now();

  async function runGate(id, name, fn) {
    const t0 = performance.now();
    try {
      const detail = await fn();
      gates.push({ id, name, pass: true, ms: Math.round(performance.now() - t0), detail });
      return detail;
    } catch (e) {
      gates.push({ id, name, pass: false, ms: Math.round(performance.now() - t0), error: e.message });
      throw e;
    }
  }

  let protoRes = null;
  let liveFixtures = null;
  let failed = false;

  try {
    // G1: Static & Build
    await runGate("G1", "Static guards & UI build", async () => {
      if (!opts.noBuild) {
        execFileSync("npm", ["run", "build:ui"], { cwd: PLUGIN_ROOT, stdio: "pipe" });
      }
      const srcFiles = [
        SERVER_PATH,
        path.join(PLUGIN_ROOT, "plugin.json"),
        path.join(PLUGIN_ROOT, "mcp_config.json"),
        path.join(PLUGIN_ROOT, "package.json"),
        ...walkSourceFiles(path.join(PLUGIN_ROOT, "src"), [".ts", ".mjs"]),
      ];
      const crlfFiles = srcFiles.filter((f) => fs.readFileSync(f).includes("\r\n")).map((f) => path.relative(PLUGIN_ROOT, f));
      assert(crlfFiles.length === 0, `CRLF detected in: ${crlfFiles.join(", ")}`);

      const tabsDir = path.join(PLUGIN_ROOT, "src", "tabs");
      const fsdViolations = [];
      for (const f of fs.readdirSync(tabsDir).filter((x) => x.endsWith(".ts"))) {
        const raw = fs.readFileSync(path.join(tabsDir, f), "utf8");
        const stripped = raw.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
        const specRe = /(?:(?:import|export)\s+(?:[^"'`]*?\s+from\s+)?|import\s*\(\s*)["']([^"']+)["']/g;
        for (const m of stripped.matchAll(specRe)) {
          const spec = m[1];
          if (!spec.startsWith(".")) continue;
          const resolved = path.resolve(tabsDir, spec);
          if (resolved === tabsDir || resolved.startsWith(tabsDir + path.sep)) {
            fsdViolations.push(`${f} -> ${spec}`);
          }
        }
      }
      assert(fsdViolations.length === 0, `FSD cross-tab import violation: ${fsdViolations.join(", ")}`);

      const srvTxt = fs.readFileSync(SERVER_PATH, "utf8");
      const writeMatches = srvTxt.match(/\.(?:write_text|write_bytes|unlink|mkdir)\(|open\([^)]*["'][wa]/g) || [];
      assert(writeMatches.length === 0, `Remote write call detected in server.mjs: ${writeMatches.join(", ")}`);
      assert(srvTxt.includes("-B -X utf8 -"), "server.mjs missing python -B read-only flag");
      assert(srvTxt.includes("--no-optional-locks"), "server.mjs missing git --no-optional-locks flag");

      const htmlBuf = fs.readFileSync(opts.htmlPath);
      const htmlTxt = htmlBuf.toString("utf8");
      assert(htmlBuf.length > 0 && htmlBuf.length < MAX_HTML_BYTES, `app.html size invalid: ${htmlBuf.length} B`);
      assert(!/<(?:script|link)\b[^>]+(?:src|href)\s*=\s*["']https?:\/\//i.test(htmlTxt), "External script/link detected in app.html");

      // Apple GPU motion gate: strict allowlist for both transition shorthand and transition-property longhand
      const ALLOWED_TRANSITION_PROPS = new Set([
        "opacity", "transform", "clip-path", "stroke-dashoffset",
        "background-color", "color", "border-color", "visibility", "none",
      ]);
      const TRANSITION_NON_PROP = new Set([
        "linear", "ease", "ease-in", "ease-out", "ease-in-out", "step-start", "step-end", "normal", "allow-discrete",
      ]);
      const splitTopLevelCommas = (s) => {
        const out = [];
        let depth = 0, start = 0;
        for (let i = 0; i < s.length; i++) {
          const ch = s[i];
          if (ch === "(") depth++;
          else if (ch === ")" && depth > 0) depth--;
          else if (ch === "," && depth === 0) {
            out.push(s.slice(start, i));
            start = i + 1;
          }
        }
        out.push(s.slice(start));
        return out;
      };
      const tokenizeTopLevel = (s) => {
        const toks = [];
        let depth = 0, cur = "";
        for (const ch of s) {
          if (ch === "(") { depth++; cur += ch; }
          else if (ch === ")") { if (depth > 0) depth--; cur += ch; }
          else if (/\s/.test(ch) && depth === 0) { if (cur) { toks.push(cur); cur = ""; } }
          else cur += ch;
        }
        if (cur) toks.push(cur);
        return toks;
      };
      const buildUiTxt = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "build-ui.mjs"), "utf8");
      const cssMatch = buildUiTxt.match(/const css = `([\s\S]*?)`;/);
      assert(cssMatch, "Failed to extract CSS block from src/build-ui.mjs");
      const htmlStyles = Array.from(htmlTxt.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/gi)).map((m) => m[1]).join("\n");
      const combinedCss = `${cssMatch[1]}\n${htmlStyles}`;
      const badTransitions = [];
      for (const m of combinedCss.matchAll(/transition(-property)?\s*:\s*([^;}{]+);/gi)) {
        const isLonghand = Boolean(m[1]);
        const decl = m[2].replace(/!important/gi, "").trim();
        for (const seg of splitTopLevelCommas(decl)) {
          const toks = tokenizeTopLevel(seg.trim());
          if (toks.length === 0) continue;
          const propTok = isLonghand
            ? toks[0].toLowerCase()
            : (toks.find((t) => {
                const lt = t.toLowerCase();
                if (/^[+-]?(?:\d+\.?\d*|\.\d+)m?s$/.test(lt)) return false;
                if (lt.includes("(") || TRANSITION_NON_PROP.has(lt)) return false;
                return true;
              })?.toLowerCase() || "all");
          if (!ALLOWED_TRANSITION_PROPS.has(propTok)) badTransitions.push(propTok);
        }
      }
      assert(badTransitions.length === 0, `Non-allowlisted CSS transition property forbidden: ${badTransitions.join(", ")}`);
      const srvSource = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
      assert(!/\b_tok_match\b/.test(srvSource), "Forbidden undefined _tok_match reference in bin/server.mjs");
      assert(/\bMAX_THUMBS_URI_CHARS\b/.test(srvSource), "cockpit_get_plot_thumbs missing <1 MiB aggregate budget cap (MAX_THUMBS_URI_CHARS)");
      const cvSource = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "compare-viewer.ts"), "utf8");
      assert(/dragstart.*preventDefault/.test(cvSource), "Lightbox viewport missing dragstart preventDefault anti-ghost guard");
      assert(/draggable="false"/.test(cvSource), "Lightbox <img> missing draggable=\"false\" anti-ghost guard");
      assert(/!tileEl\.hidden/.test(cvSource), "ROI tile scheduler missing !tileEl.hidden re-hydration guard");
      const uiBuildSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "build-ui.mjs"), "utf8");
      assert(/\.lb-single \.lb-img-wrap img[^}]*-webkit-user-drag:\s*none/.test(uiBuildSrc), "Single lightbox img missing -webkit-user-drag: none");
      assert(!/\.cmp-zoom-layer\s*\{[^}]*will-change:\s*transform/.test(uiBuildSrc), ".cmp-zoom-layer must not pin will-change: transform (causes blurry 1x GPU upscale)");
      return { htmlBytes: htmlBuf.length, checkedFiles: srcFiles.length };
    });

    // G2A: MCP Protocol + Security + Resource Integrity + Local SSH Negative Case
    protoRes = await runGate("G2A", "MCP protocol, path-traversal & SSH failure negative gate", async () => {
      const diskHtml = fs.readFileSync(opts.htmlPath, "utf8");
      const proto = await withMcpServer({ ITASCA_COCKPIT_HTML: opts.htmlPath }, async (rpc) => {
        const list = await rpc("tools/list");
        assert(!list.msg.error && list.msg.result, `tools/list JSON-RPC error: ${JSON.stringify(list.msg.error)}`);
        const tools = list.msg.result.tools || [];
        assert(tools.length === 8, `Expected 8 MCP tools, got ${tools.length}`);

        const openTool = tools.find((t) => t.name === "open_itasca_cockpit");
        assert(openTool, "Missing open_itasca_cockpit");
        assert((openTool.inputSchema?.required || []).length === 0, "open_itasca_cockpit must accept empty {}");
        assert(openTool._meta?.ui?.resourceUri === APP_URI, "open_itasca_cockpit resourceUri mismatch");
        const eps = (openTool._meta?.["com.google.antigravity/ui"]?.entrypoints || []).map((e) => e.type);
        assert(eps.includes("aux_pane") && eps.includes("global"), `Missing entrypoints: ${eps.join(",")}`);

        for (const t of tools.filter((x) => x.name !== "open_itasca_cockpit")) {
          assert(JSON.stringify(t._meta?.ui?.visibility) === '["app"]', `${t.name} visibility must be ["app"]`);
        }

        const res = await rpc("resources/read", { uri: APP_URI });
        assert(!res.msg.error && res.msg.result, `resources/read JSON-RPC error: ${JSON.stringify(res.msg.error)}`);
        const item = res.msg.result.contents?.[0];
        assert(item?.uri === APP_URI, `Resource URI mismatch: ${item?.uri}`);
        assert(item?.mimeType === EXPECTED_MIME, `Resource MIME mismatch: ${item?.mimeType}`);
        assert(typeof item?.text === "string" && item.text.length > 0, "Resource HTML text is empty");
        assert(item.text === diskHtml, "Resource HTML returned by server does not match built app.html");
        assert(Buffer.byteLength(item.text, "utf8") < MAX_HTML_BYTES, "Resource HTML exceeds 10 MiB");

        const openCall = await rpc("tools/call", { name: "open_itasca_cockpit", arguments: {} });
        assert(!openCall.msg.error && openCall.msg.result, `open_itasca_cockpit({}) JSON-RPC error: ${JSON.stringify(openCall.msg.error)}`);
        assert(openCall.msg.result.isError !== true, "open_itasca_cockpit({}) returned isError=true");
        assert(Array.isArray(openCall.msg.result.content) && openCall.msg.result.content.length > 0, "open_itasca_cockpit({}) missing content");
        assert(openCall.msg.result.structuredContent?.initialTab === "pulse", `Unexpected default initialTab: ${JSON.stringify(openCall.msg.result.structuredContent)}`);
        assert(openCall.rawBytes < MAX_RESULT_BYTES, "open_itasca_cockpit result exceeds 1 MiB");

        const trav = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "../etc", filename: "a.png" } });
        assert(!trav.msg.error && trav.msg.result?.isError === true, "Path traversal ../etc was not blocked");
        const dotdot = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "..", filename: "a.png" } });
        assert(!dotdot.msg.error && dotdot.msg.result?.isError === true, "Parent-directory traversal .. was not blocked");
        const badRoot = await rpc("tools/call", { name: "cockpit_trace_timeline", arguments: { root_id: "../bad" } });
        assert(!badRoot.msg.error && badRoot.msg.result?.isError === true, "Invalid root_id in cockpit_trace_timeline was not blocked");
        const badRmSvg = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "V04_x", filename: "roadmap.svg", source: "roadmap" } });
        assert(!badRmSvg.msg.error && badRmSvg.msg.result?.isError === true, "roadmap.svg preview was not blocked");
        const badTheoryTrav = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "V04_x", filename: "../etc.png", source: "theory" } });
        assert(!badTheoryTrav.msg.error && badTheoryTrav.msg.result?.isError === true, "theory path traversal ../etc.png was not blocked");
        const badTheorySvg = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "V04_x", filename: "bad.svg", source: "theory" } });
        assert(!badTheorySvg.msg.error && badTheorySvg.msg.result?.isError === true, "theory .svg extension was not blocked");
        const badGalleryTrav = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "__gallery__", filename: "../etc.png", source: "gallery" } });
        assert(!badGalleryTrav.msg.error && badGalleryTrav.msg.result?.isError === true, "gallery path traversal ../etc.png was not blocked");
        const badGallerySvg = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "__gallery__", filename: "bad.svg", source: "gallery" } });
        assert(!badGallerySvg.msg.error && badGallerySvg.msg.result?.isError === true, "gallery .svg extension was not blocked");
        const badGalleryUnreg = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "__gallery__", filename: "__nonexistent_unregistered_999.png", source: "gallery" } });
        assert(!badGalleryUnreg.msg.error && badGalleryUnreg.msg.result?.isError === true, "unregistered gallery asset was not blocked");
        return { toolCount: tools.length, openMs: openCall.ms, resourceHtml: item.text };
      });

      const neg = await withMcpServer(
        { ITASCA_SIM_SSH: "nobody@127.0.0.1", ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_verify_key", ITASCA_SSH_MUX: "0" },
        async (rpc) => {
          const failHost = await rpc("tools/call", { name: "cockpit_host_status", arguments: {} });
          assert(!failHost.msg.error && failHost.msg.result, "SSH failure should return tool isError result, not transport crash");
          const sc = failHost.msg.result.structuredContent;
          assert(failHost.msg.result.isError === true, "SSH failure must return isError=true");
          assert(sc && sc.ok === false, "SSH failure must return structuredContent.ok=false");
          assert(sc.cpu_pct === undefined && sc.solvers === undefined, `SSH failure fabricated telemetry: ${JSON.stringify(sc)}`);
          assert(
            sc.link && sc.link.overall === "fault" && sc.link.error_hop === "ssh_tunnel" && sc.link.local?.pid > 0 && sc.link.remote?.reachable === false,
            `SSH failure missing local_hops fault isolation link payload: ${JSON.stringify(sc.link)}`,
          );
          return { negHostMs: failHost.ms };
        },
      );

      // Synthetic SQLite boundary gate for probeLocalAgents (isolation, canary non-leakage, WAL-no-SHM safety, unknown schema)
      let agyBoundaryMs = 0;
      const tmpAgyDir = fs.mkdtempSync(path.join(os.tmpdir(), "cockpit-agy-boundary-"));
      try {
        const { DatabaseSync } = await import("node:sqlite");
        const convDir = path.join(tmpAgyDir, "conversations");
        const annDir = path.join(tmpAgyDir, "annotations");
        fs.mkdirSync(convDir, { recursive: true });
        fs.mkdirSync(annDir, { recursive: true });

        const pbVarint = (n) => {
          let v = BigInt(n);
          const out = [];
          while (v >= 0x80n) { out.push(Number((v & 0x7fn) | 0x80n)); v >>= 7n; }
          out.push(Number(v));
          return Buffer.from(out);
        };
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
        const nowSec = Math.floor(Date.now() / 1000);
        const makeMetaTs = (sec) => pbBytes(1, pbVarint(sec));

        const createConvDb = (cid, tmbBuf, rows, opts = {}) => {
          const dbP = path.join(convDir, `${cid}.db`);
          const db = new DatabaseSync(dbP);
          db.exec("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB); CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB, step_payload BLOB);");
          db.prepare("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)").run(tmbBuf);
          const ins = db.prepare("INSERT INTO steps VALUES (?, ?, ?, ?, ?)");
          for (const r of rows) ins.run(r.idx, r.type, r.status, r.meta, r.pay);
          db.close();
          if (opts.walNoShm) {
            fs.writeFileSync(`${dbP}-wal`, Buffer.from("stale-wal-bytes"));
            try { fs.unlinkSync(`${dbP}-shm`); } catch {}
          }
        };

        const r1 = "11111111-1111-4111-8111-111111111111";
        const s1 = "22222222-2222-4222-8222-222222222222";
        const r2 = "33333333-3333-4333-8333-333333333333";
        const s2 = "44444444-4444-4444-8444-444444444444";
        const walBad = "55555555-5555-4555-8555-555555555555";
        const unkBad = "66666666-6666-4666-8666-666666666666";

        fs.writeFileSync(path.join(annDir, `${r1}.pbtxt`), 'title:"V04 仿真主控会话"\n', "utf8");
        fs.writeFileSync(path.join(annDir, `${r2}.pbtxt`), 'title:"另一独立仿真会话"\n', "utf8");

        createConvDb(r1, makeTmb({ initId: r1, rootId: r1 }), [
          { idx: 0, type: 132, status: 3, meta: makeMetaTs(nowSec - 20), pay: makeToolPayload("call_1001", "update_focus", { focus: "Root1 running focus" }) },
          { idx: 1, type: 132, status: 3, meta: makeMetaTs(nowSec - 10), pay: makeToolPayload("call_1002", "invoke_subagent", { TypeName: "self", Role: "Shared Worker", Prompt: "CANARY_SECRET_XYZ_999" }) },
        ]);
        createConvDb(s1, makeTmb({ initId: s1, parentId: r1, rootId: r1, typeName: "self", role: "Shared Worker", modelOpt: "inherit" }), [
          { idx: 0, type: 132, status: 8, meta: makeMetaTs(nowSec - 2), pay: makeToolPayload("call_2001", "run_command", { CommandLine: "echo CANARY_SECRET_XYZ_999", toolSummary: "Tree1 safe summary" }) },
        ]);
        createConvDb(r2, makeTmb({ initId: r2, rootId: r2 }), [
          { idx: 0, type: 132, status: 3, meta: makeMetaTs(nowSec - 30), pay: makeToolPayload("call_3001", "update_focus", { focus: "Root2 separate focus" }) },
        ]);
        createConvDb(s2, makeTmb({ initId: s2, parentId: r2, rootId: r2, typeName: "self", role: "Shared Worker", modelOpt: "inherit" }), [
          { idx: 0, type: 132, status: 3, meta: makeMetaTs(nowSec - 15), pay: makeToolPayload("call_4001", "update_focus", { focus: "Tree2 subagent focus" }) },
        ]);
        createConvDb(walBad, makeTmb({ initId: walBad, rootId: walBad }), [
          { idx: 0, type: 132, status: 2, meta: makeMetaTs(nowSec - 1), pay: makeToolPayload("call_5001", "update_focus", { focus: "Should skip wal without shm" }) },
        ], { walNoShm: true });
        createConvDb(unkBad, Buffer.concat([pbStr(99, "unknown-v99-schema"), pbStr(100, "CANARY_SECRET_XYZ_999")]), [
          { idx: 0, type: 132, status: 2, meta: makeMetaTs(nowSec - 1), pay: makeToolPayload("call_6001", "update_focus", { focus: "Unknown schema focus" }) },
        ]);

        const agyCheck = await withMcpServer(
          { ITASCA_AGY_DIR: tmpAgyDir, ITASCA_SIM_SSH: "nobody@127.0.0.1", ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_verify_key", ITASCA_SSH_MUX: "0", ITASCA_V2_HEALTH_DISABLE: "1" },
          async (rpc) => {
            const res = await rpc("tools/call", { name: "cockpit_host_status", arguments: {} });
            const sc = res.msg.result?.structuredContent;
            const ag = sc?.agents;
            assert(ag?.ok === true && Array.isArray(ag.roots) && ag.roots.length === 2, `Expected exactly 2 clean roots, got ${JSON.stringify(ag)}`);
            const serialized = JSON.stringify(ag);
            assert(!serialized.includes("CANARY_SECRET_XYZ_999"), "Canary secret leaked into agents payload!");
            const outR1 = ag.roots.find((x) => x.id === r1);
            const outR2 = ag.roots.find((x) => x.id === r2);
            assert(outR1?.subagents?.length === 1 && outR1.subagents[0].id === s1, "Root 1 subagent isolation failed");
            assert(outR2?.subagents?.length === 1 && outR2.subagents[0].id === s2, "Root 2 subagent isolation failed");
            assert(!ag.roots.some((x) => x.id === walBad || x.id === unkBad), "WAL-no-SHM or unknown-schema DB leaked into roots");
            const tlRes = await rpc("tools/call", { name: "cockpit_trace_timeline", arguments: { root_id: r1 } });
            const tl = tlRes.msg.result?.structuredContent;
            assert(tl?.ok === true && Array.isArray(tl.lanes) && tl.lanes.length === 2, `Trace timeline isolation failed: ${JSON.stringify(tl)}`);
            assert(!JSON.stringify(tl).includes("CANARY_SECRET_XYZ_999"), "Canary secret leaked into trace timeline!");
            return { ms: res.ms };
          },
        );
        agyBoundaryMs = agyCheck.ms;
      } finally {
        fs.rmSync(tmpAgyDir, { recursive: true, force: true });
      }
      return { summary: { toolCount: proto.toolCount, openMs: proto.openMs, negHostMs: neg.negHostMs, agyBoundaryMs }, resourceHtml: proto.resourceHtml };
    });

    // G2B: Live 6-Tool E2E (skipped in --offline mode)
    if (!opts.offline) {
      liveFixtures = await runGate("G2B", "Live simulation 5-probe JSON-RPC E2E", async () => {
        return await withMcpServer({ ITASCA_COCKPIT_HTML: opts.htmlPath }, async (rpc) => {
          const rHost = await rpc("tools/call", { name: "cockpit_host_status", arguments: {} });
          const rCases = await rpc("tools/call", { name: "cockpit_list_cases", arguments: {} });
          assert(!rHost.msg.error && !rCases.msg.error, "Live JSON-RPC transport error");
          const host = rHost.msg.result?.structuredContent;
          const cases = rCases.msg.result?.structuredContent;
          assert(host?.ok === true && host?.sys_probe_ok === true, `Live host_status failed: ${JSON.stringify(host)}`);
          assert(host?.agents?.ok === true && Array.isArray(host?.agents?.roots), `Live agents probe failed: ${JSON.stringify(host?.agents)}`);
          for (const bp of ["9011", "9012"]) {
            const b = host.link?.remote?.bridges?.[bp];
            if (b && b.up === false && b.tcp_ms == null) {
              assert(b.status === "standby", `Bridge ${bp} not listening (tcp_ms=null) must be standby, got ${b.status}`);
            }
          }
          if (host.link?.local?.v2_supervisor?.ok === true && host.link?.local?.ssh?.ok === true) {
            assert(host.link?.overall !== "fault", `Live link must not be fault when 19080+SSH are healthy: ${JSON.stringify(host.link?.error_msg)}`);
          }
          assert(cases?.ok === true && Array.isArray(cases?.cases), `Live list_cases failed: ${JSON.stringify(cases)}`);
          assert(rHost.rawBytes < MAX_RESULT_BYTES && rCases.rawBytes < MAX_RESULT_BYTES, "Live result exceeded 1 MiB");

          const cid = cases.selected;
          const fn = cases.detail?.plots?.[0]?.name;
          let plotMs = null;
          if (cid && fn) {
            const rPlot = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: cid, filename: fn, max_width: 480 } });
            assert(!rPlot.msg.error && rPlot.msg.result?.structuredContent?.ok === true, "Live get_plot_image failed");
            assert(rPlot.rawBytes < MAX_RESULT_BYTES, "Plot result exceeded 1 MiB");
            plotMs = rPlot.ms;
          }

          const rParity = await rpc("tools/call", { name: "cockpit_parity_evolution", arguments: {} });
          const parity = rParity.msg.result?.structuredContent;
          assert(!rParity.msg.error && parity?.ok === true, "Live parity_evolution failed");
          assert(rParity.rawBytes < MAX_RESULT_BYTES, "Parity result exceeded 1 MiB");
          assert(Number(parity?.cluster_audit?.linter_max_rule || 0) >= 57, `Expected linter_max_rule >= 57, got ${parity?.cluster_audit?.linter_max_rule}`);
          assert(Array.isArray(parity?.admission_summary?.auto_rules), "Expected admission_summary.auto_rules array");

          const traceProbeId = cases.v2_jobs?.[0]?.trace_id || cases.v2_jobs?.[0]?.job_id;
          if (traceProbeId) {
            const rTr = await rpc("tools/call", { name: "cockpit_list_cases", arguments: { trace_id: traceProbeId } });
            assert(!rTr.msg.error && rTr.msg.result?.structuredContent?.ok === true, "Live trace_detail failed");
            assert(rTr.rawBytes < MAX_RESULT_BYTES, "Live trace_detail exceeded 1 MiB");
          }

          const rFts = await rpc("tools/call", { name: "cockpit_search_fts", arguments: { query: "bond", limit: 5 } });
          const fts = rFts.msg.result?.structuredContent;
          assert(!rFts.msg.error && fts?.ok === true, "Live search_fts failed");
          assert(rFts.rawBytes < MAX_RESULT_BYTES, "FTS result exceeded 1 MiB");

          return {
            summary: { hostMs: rHost.ms, casesMs: rCases.ms, plotMs, parityMs: rParity.ms, ftsMs: rFts.ms, meta: host._meta },
            fixtures: { host, cases, parity, fts },
          };
        });
      });
    }

    // G3 + G4 + G5: Headless Chrome using ACTUAL resource HTML returned by MCP server
    const detFix = makeDeterministicFixtures();
    const liveHasRichCase = Boolean(
      liveFixtures?.fixtures?.cases?.detail?.physics?.groups?.length > 0 &&
        (liveFixtures?.fixtures?.cases?.detail?.plots?.length || 0) >= 2,
    );
    const chromeFixtures = liveFixtures?.fixtures
      ? {
          ...liveFixtures.fixtures,
          // If a brand-new running/draft case is locked at #1 without plots yet, fall back to deterministic rich case for UI feature checks
          cases: liveHasRichCase ? liveFixtures.fixtures.cases : detFix.cases,
        }
      : detFix;
    await runGate("G3_G5", "Chrome strict-CSP, dual-viewport/theme, regressions & 2x screenshots", async () => {
      const res = await runChromeGates({
        appHtml: protoRes.resourceHtml,
        outDir: opts.outDir,
        fixtures: chromeFixtures,
        skipShots: false,
      });
      assert(res.screenshots.length === 12, `Expected 12 screenshots, got ${res.screenshots.length}`);
      for (const s of res.screenshots) {
        assert(s.bytes > 5000, `Screenshot too small/corrupt: ${s.file} (${s.bytes} B)`);
      }
      return res;
    });
  } catch {
    failed = true;
  }

  const report = {
    ok: !failed,
    mode: opts.offline ? "offline" : "live",
    timestamp: new Date().toISOString(),
    totalMs: Math.round(performance.now() - tAll),
    outDir: opts.outDir,
    gates: gates.map((g) => (g.detail?.summary ? { ...g, detail: g.detail.summary } : g)),
  };
  fs.writeFileSync(path.join(opts.outDir, "report.json"), JSON.stringify(report, null, 2) + "\n", "utf8");
  return report;
}

/* ==================== MUTATION SELF-TEST (BASELINE + 4 RED-LIGHT PROOFS) ==================== */

async function runSelfTest() {
  const mutDir = fs.mkdtempSync(path.join(os.tmpdir(), "ic-verify-selftest-"));
  tempDirsToClean.add(mutDir);

  let results = [];
  let baselineOk = false;
  try {
    // 0. Unmutated baseline MUST pass first so red-light mutations cannot pass on broken env!
    const baseRep = await runVerification({
      offline: true,
      selfTest: false,
      noBuild: false,
      outDir: path.join(mutDir, "baseline"),
      htmlPath: DEFAULT_HTML_PATH,
    });
    baselineOk = baseRep.ok;
    assert(baselineOk, `Self-test baseline failed: ${JSON.stringify(baseRep.gates.find((g) => !g.pass))}`);

    const origHtml = fs.readFileSync(DEFAULT_HTML_PATH, "utf8");
    const mutations = [
      {
        name: "overflowX_2000px_mutation",
        mutate: (h) => h.replace("</body>", `<div style="width:2000px;height:4px"></div></body>`),
        expectFailGate: "G3_G5",
        expectErrorRe: /(?:overflowX|storyOverflow|tlOverflow)["=:\s]+true/,
      },
      {
        name: "external_script_static_mutation",
        mutate: (h) => h.replace("</head>", `<script src="https://evil.test/x.js"></script></head>`),
        expectFailGate: "G1",
        expectErrorRe: /External script\/link/,
      },
      {
        name: "runtime_csp_connect_mutation",
        // Passes G1 static check; MUST be caught at runtime in Chrome by strict connect-src 'none'!
        mutate: (h) => h.replace("</body>", `<script>try{fetch("https://evil.test/ping").catch(()=>{});}catch{}</script></body>`),
        expectFailGate: "G3_G5",
        expectErrorRe: /Illegal CSP violation|connect-src|Browser CSP log/,
      },
      {
        name: "runtime_unauthorized_eval_mutation",
        // Passes G1 static check; MUST be caught at runtime because line/col != Zod v4 probe!
        mutate: (h) => h.replace("</body>", `<script>try{new Function("return 1");}catch{}</script></body>`),
        expectFailGate: "G3_G5",
        expectErrorRe: /Illegal CSP violation|Unexpected eval CSP/,
      },
      {
        name: "apple_gpu_transition_mutation",
        mutate: (h) => h.replace("</head>", `<style>body{transition:width 0.2s ease;}</style></head>`),
        expectFailGate: "G1",
        expectErrorRe: /Non-allowlisted CSS transition/,
      },
    ];

    for (const c of mutations) {
      const mutHtml = path.join(mutDir, `${c.name}.html`);
      const mutOut = path.join(mutDir, c.name);
      fs.writeFileSync(mutHtml, c.mutate(origHtml), "utf8");
      const rep = await runVerification({
        offline: true,
        selfTest: false,
        noBuild: true,
        outDir: mutOut,
        htmlPath: mutHtml,
      });
      const failedGate = rep.gates.find((g) => !g.pass);
      const caught = Boolean(
        !rep.ok &&
        failedGate?.id === c.expectFailGate &&
        c.expectErrorRe.test(failedGate?.error || ""),
      );
      results.push({
        mutation: c.name,
        caughtRed: caught,
        expectedGate: c.expectFailGate,
        actualFailedGate: failedGate?.id || null,
        error: failedGate?.error || null,
      });
    }
  } finally {
    fs.rmSync(mutDir, { recursive: true, force: true });
    if (!fs.existsSync(mutDir)) tempDirsToClean.delete(mutDir);
  }

  const allCaught = baselineOk && results.length === 5 && results.every((r) => r.caughtRed);
  console.log(JSON.stringify({ selfTestOk: allCaught, baselineOk, mutations: results }, null, 2));
  process.exit(allCaught ? 0 : 1);
}

/* ==================== ENTRYPOINT ==================== */

const opts = parseArgs(process.argv.slice(2));
if (opts.selfTest) {
  await runSelfTest();
} else {
  const report = await runVerification(opts);
  for (const g of report.gates) {
    const icon = g.pass ? "PASS" : "FAIL";
    console.log(`[${icon}] ${g.id} ${g.name} (${g.ms}ms)${g.error ? ` :: ${g.error}` : ""}`);
  }
  console.log(`Report: ${path.join(opts.outDir, "report.json")} | Total: ${report.totalMs}ms | Mode: ${report.mode}`);
  process.exit(report.ok ? 0 : 1);
}
