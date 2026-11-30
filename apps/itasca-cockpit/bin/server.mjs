#!/usr/bin/env node
import { execFile, execFileSync } from "node:child_process";
import fsSync from "node:fs";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { performance } from "node:perf_hooks";
import { fileURLToPath } from "node:url";

let _DatabaseSync = null;
try {
  ({ DatabaseSync: _DatabaseSync } = await import("node:sqlite"));
} catch {}
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  RESOURCE_MIME_TYPE,
  registerAppResource,
  registerAppTool,
} from "@modelcontextprotocol/ext-apps/server";
import {
  UUID_RE,
  SIM_ROOT_HINT_RE,
  extractCaseShortCode,
  extractCaseHintsFromText,
  scanConversationCandidates,
  sanitizeAgentText,
  collectMaxProtoTimestamp,
  parseTrajectoryMetadataBlob,
  parseToolCallStep,
  safeOpenReadonlyConvDb,
  readDbGenSummary,
  formatAgeLabel,
  readAnnotationTitle,
  matchesCaseHint,
  computeClockOffsetMs,
  buildTraceTimeline,
  extractCaseAgentSignal,
} from "./trace-timeline.mjs";
import { CODEX_ROOT_ID_RE, scanCodexRoots } from "./codex-sessions.mjs";
import { computeAssetLineage } from "./asset-lineage.mjs";
import {
  classifyComplexityTier,
  computeContentSig,
  recordRunSnapshot,
  buildProvenanceSummary,
  defaultProvenanceDir,
} from "./run-provenance.mjs";
import { evaluatePromotionGate } from "./promotion-gate.mjs";
import { z } from "zod";

const __filename = fileURLToPath(import.meta.url);
const PLUGIN_ROOT = path.resolve(path.dirname(__filename), "..");
const HTML_PATH = process.env.ITASCA_COCKPIT_HTML || path.join(PLUGIN_ROOT, "dist", "app.html");
const APP_URI = "ui://itasca-cockpit/app.html";

const SSH_TARGET = process.env.ITASCA_SIM_SSH || "win@100.68.108.108";
const SSH_KEY = process.env.ITASCA_SIM_SSH_KEY || "/Users/l/.ssh/id_ed25519_win";
const SIM_PY = process.env.ITASCA_SIM_PY || "D:/CodexSidecars/itasca-mcp/upstream/.venv/Scripts/python.exe";
const AGY_DATA_DIR = process.env.ITASCA_AGY_DIR || path.join(os.homedir(), ".gemini", "antigravity");
const CODEX_DATA_DIR = process.env.ITASCA_CODEX_DIR !== undefined
  ? process.env.ITASCA_CODEX_DIR
  : (process.env.ITASCA_AGY_DIR ? "" : path.join(os.homedir(), ".codex"));
const V2_HEALTH_DISABLE = process.env.ITASCA_V2_HEALTH_DISABLE === "1";
const V2_HEALTH_URL = process.env.ITASCA_V2_HEALTH_URL || "";
const UNSAFE_WIN_CHARS_RE = /[\/\\:*?"<>|\x00-\x1f]/;
const SAFE_IMG_EXT_RE = /\.(?:png|jpg|jpeg)$/i;
const SAFE_ROADMAP_PNG_RE = /^roadmap_[0-9a-f]{8,16}\.png$/i;
function isSafeCaseId(s) {
  if (typeof s !== "string") return false;
  if (s.length < 1 || s.length > 160) return false;
  if (s === "." || s === ".." || s.includes("..")) return false;
  if (s.trim() !== s || s.endsWith(".")) return false;
  if (UNSAFE_WIN_CHARS_RE.test(s)) return false;
  return true;
}
function isSafeImageName(s, source = "case") {
  if (!isSafeCaseId(s)) return false;
  if (source === "roadmap") return SAFE_ROADMAP_PNG_RE.test(s);
  return SAFE_IMG_EXT_RE.test(s);
}
const SSH_MUX_ENABLED = process.env.ITASCA_SSH_MUX !== "0";
const MUX_COOLDOWN_MS = 60_000;
let muxCooldownUntil = 0;
// Per-process private 0700 /tmp dir (short path < 104-byte Darwin sun_path limit, generation-isolated)
let activeMux = null; // { dir, path, users, retired }
const retiredMuxes = new Set();
let exitCleaned = false;

function ensureActiveMux() {
  if (!SSH_MUX_ENABLED) return null;
  if (activeMux && !activeMux.retired) {
    try {
      const st = fsSync.lstatSync(activeMux.dir);
      if (st.isDirectory() && !st.isSymbolicLink()) return activeMux;
    } catch {}
    retireMuxGeneration(activeMux);
  }
  try {
    const dir = fsSync.mkdtempSync("/tmp/ic-ssh-");
    activeMux = { dir, path: path.join(dir, "cm-%C"), users: 0, retired: false };
    return activeMux;
  } catch {
    activeMux = null;
    return null;
  }
}

function disposeMuxGenerationAsync(gen) {
  if (!gen || gen.disposed) return;
  gen.disposed = true;
  const exitArgs = ["-O", "exit", "-o", `ControlPath=${gen.path}`, SSH_TARGET];
  const rmDir = () => {
    try { fsSync.rmSync(gen.dir, { recursive: true, force: true }); } catch {}
    retiredMuxes.delete(gen);
  };
  try {
    execFile("ssh", exitArgs, { timeout: 1500 }, rmDir);
  } catch {
    rmDir();
  }
}

function retireMuxGeneration(gen) {
  if (!gen) return;
  gen.retired = true;
  if (activeMux === gen) activeMux = null;
  retiredMuxes.add(gen);
  // Only close the ControlMaster once all sibling in-flight probes on this generation have drained!
  if (gen.users <= 0) disposeMuxGenerationAsync(gen);
}

function cleanupAllMuxSync() {
  if (exitCleaned || !SSH_MUX_ENABLED) return;
  exitCleaned = true;
  const all = new Set(retiredMuxes);
  if (activeMux) all.add(activeMux);
  activeMux = null;
  retiredMuxes.clear();
  for (const gen of all) {
    const exitArgs = ["-O", "exit", "-o", `ControlPath=${gen.path}`, SSH_TARGET];
    try { execFileSync("ssh", exitArgs, { timeout: 1500, stdio: "ignore" }); } catch {}
    try { fsSync.rmSync(gen.dir, { recursive: true, force: true }); } catch {}
  }
}

for (const sig of ["SIGINT", "SIGTERM"]) {
  process.once(sig, () => {
    cleanupAllMuxSync();
    process.exit(0);
  });
}
process.once("exit", () => {
  cleanupAllMuxSync();
});

const inFlightProbes = new Map();
function singleflight(key, fn) {
  const existing = inFlightProbes.get(key);
  if (existing) return existing;
  const p = Promise.resolve()
    .then(fn)
    .finally(() => {
      if (inFlightProbes.get(key) === p) inFlightProbes.delete(key);
    });
  inFlightProbes.set(key, p);
  return p;
}

function execSimPythonOnce(wrapped, timeoutMs, muxGen) {
  return new Promise((resolve, reject) => {
    const muxOpts = muxGen?.path
      ? ["-o", "ControlMaster=auto", "-o", `ControlPath=${muxGen.path}`, "-o", "ControlPersist=90s"]
      : ["-o", "ControlMaster=no", "-o", "ControlPath=none"];
    const args = [
      "-T",
      "-i", SSH_KEY,
      "-o", "IdentitiesOnly=yes",
      "-o", "BatchMode=yes",
      "-o", "StrictHostKeyChecking=accept-new",
      "-o", "ConnectTimeout=5",
      "-o", "ServerAliveInterval=5",
      "-o", "ServerAliveCountMax=2",
      ...muxOpts,
      SSH_TARGET,
      `${SIM_PY} -B -X utf8 -`,
    ];
    const child = execFile(
      "ssh",
      args,
      { timeout: timeoutMs, maxBuffer: 4 * 1024 * 1024, encoding: "utf-8" },
      (err, stdout, stderr) => {
        if (err) {
          const wrappedErr = new Error(`SSH probe failed: ${stderr?.trim() || err.message}`);
          wrappedErr.sshCode = err.code;
          wrappedErr.killed = Boolean(err.killed);
          wrappedErr.stderrText = stderr || "";
          reject(wrappedErr);
          return;
        }
        const trimmed = (stdout || "").trim();
        const lastLine = trimmed.split(/\r?\n/).reverse().find((l) => l.trim().startsWith("{"));
        if (!lastLine) {
          reject(new Error(`Invalid JSON from simulation: ${trimmed.slice(0, 200)}`));
          return;
        }
        try {
          resolve(JSON.parse(lastLine));
        } catch (e) {
          reject(new Error(`JSON parse error: ${e.message}`));
        }
      },
    );
    // Guard against unhandled EPIPE when ssh exits before stdin write finishes
    child.stdin?.on("error", () => {});
    child.stdin?.end(wrapped, "utf-8");
  });
}

function isMuxRecoverableError(err) {
  const txt = `${err?.stderrText || ""} ${err?.message || ""}`;
  return Boolean(
    err?.killed ||
    err?.sshCode === 255 ||
    /ControlSocket|mux_client|Connection reset|Broken pipe|timed out|ETIMEDOUT/i.test(txt),
  );
}

const TAILSCALE_CACHE_TTL_MS = 60_000;
const TAILSCALE_DISABLE = process.env.ITASCA_TAILSCALE_DISABLE === "1";
let tailscaleBinResolved; // undefined = not resolved yet, null = unavailable, string = path
let tailscaleCache = null; // { at: number, data: object }
let tailscaleRefreshPromise = null;

function resolveTailscaleBin() {
  if (TAILSCALE_DISABLE) return null;
  if (tailscaleBinResolved !== undefined) return tailscaleBinResolved;
  const candidates = [
    process.env.ITASCA_TAILSCALE_BIN,
    "/usr/local/bin/tailscale",
    "/opt/homebrew/bin/tailscale",
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
  ].filter(Boolean);
  for (const p of candidates) {
    try {
      fsSync.accessSync(p, fsSync.constants.X_OK);
      tailscaleBinResolved = p;
      return p;
    } catch {}
  }
  tailscaleBinResolved = null;
  return null;
}

function extractSshHost(target) {
  const s = String(target || "").trim();
  const at = s.lastIndexOf("@");
  return at >= 0 ? s.slice(at + 1) : s;
}

function buildUnavailableTailscale(errMsg, probeMs = 0) {
  return {
    state: "unavailable",
    label: "CLI 不可用",
    cur_addr: "",
    relay: "",
    peer_name: "",
    self_ip: "",
    online: false,
    active: false,
    probe_ms: probeMs,
    observed_at: Date.now(),
    error: errMsg || "",
  };
}

function refreshTailscaleAsync() {
  if (tailscaleRefreshPromise) return tailscaleRefreshPromise;
  const bin = resolveTailscaleBin();
  if (!bin) {
    const snap = buildUnavailableTailscale(TAILSCALE_DISABLE ? "disabled" : "tailscale binary not found");
    tailscaleCache = { at: Date.now(), data: snap };
    return Promise.resolve(snap);
  }
  const targetHost = extractSshHost(SSH_TARGET);
  const t0 = performance.now();
  tailscaleRefreshPromise = new Promise((resolve) => {
    execFile(bin, ["status", "--json"], { timeout: 2500, maxBuffer: 2 * 1024 * 1024, encoding: "utf-8" }, (err, stdout, stderr) => {
      const probeMs = Math.round(performance.now() - t0);
      let snap;
      if (err) {
        snap = buildUnavailableTailscale((stderr || err.message || "tailscale status failed").trim().slice(0, 140), probeMs);
      } else {
        try {
          const d = JSON.parse(stdout || "{}");
          const backend = String(d?.BackendState || "");
          const selfIps = Array.isArray(d?.Self?.TailscaleIPs) ? d.Self.TailscaleIPs : [];
          const selfIp = selfIps[0] || "";
          if (backend !== "Running") {
            snap = {
              ...buildUnavailableTailscale(`BackendState=${backend || "unknown"}`, probeMs),
              label: backend ? `未运行 (${backend})` : "未运行",
              self_ip: selfIp,
            };
          } else {
            const peers = Object.values(d?.Peer || {});
            const peer = peers.find((p) => {
              const ips = Array.isArray(p?.TailscaleIPs) ? p.TailscaleIPs : [];
              const hn = String(p?.HostName || "").toLowerCase();
              const dns = String(p?.DNSName || "").replace(/\.$/, "").toLowerCase();
              const tgt = targetHost.toLowerCase();
              return ips.includes(targetHost) || hn === tgt || dns === tgt;
            });
            if (!peer) {
              snap = {
                ...buildUnavailableTailscale(`target ${targetHost} not in Tailscale peers`, probeMs),
                label: "非 Tailscale 目标",
                self_ip: selfIp,
              };
            } else {
              const online = Boolean(peer.Online);
              const active = Boolean(peer.Active);
              const curAddr = String(peer.CurAddr || "");
              const relay = String(peer.Relay || "");
              // Strictly follow Tailscale ipnstate.go semantics: Relay is ALWAYS populated as home DERP region even on direct LAN P2P!
              let state = "standby";
              let label = "隧道待机";
              if (!online) {
                state = "offline";
                label = "对端离线";
              } else if (active && curAddr) {
                state = "direct";
                label = "直连 P2P";
              } else if (active && !curAddr && relay) {
                state = "derp";
                label = `DERP 中继 (${relay})`;
              }
              snap = {
                state,
                label,
                cur_addr: curAddr,
                relay,
                peer_name: String(peer.HostName || targetHost),
                self_ip: selfIp,
                online,
                active,
                probe_ms: probeMs,
                observed_at: Date.now(),
                error: "",
              };
            }
          }
        } catch (parseErr) {
          snap = buildUnavailableTailscale(`parse error: ${parseErr.message}`.slice(0, 140), probeMs);
        }
      }
      tailscaleCache = { at: Date.now(), data: snap };
      resolve(snap);
    });
  }).finally(() => {
    tailscaleRefreshPromise = null;
  });
  return tailscaleRefreshPromise;
}

async function getTailscaleSnapshot(maxColdWaitMs = 260) {
  const now = Date.now();
  if (tailscaleCache && now - tailscaleCache.at < TAILSCALE_CACHE_TTL_MS) {
    return { ...tailscaleCache.data, cache_age_s: Math.max(0, Math.round((now - tailscaleCache.at) / 1000)) };
  }
  const p = refreshTailscaleAsync();
  if (tailscaleCache) {
    // Non-blocking SWR: return stale cache immediately while background refresh runs
    return { ...tailscaleCache.data, cache_age_s: Math.max(0, Math.round((now - tailscaleCache.at) / 1000)) };
  }
  const snap = await Promise.race([
    p,
    new Promise((r) => setTimeout(() => r(null), maxColdWaitMs)),
  ]);
  const res = snap || tailscaleCache?.data || buildUnavailableTailscale("probing", 0);
  return { ...res, cache_age_s: 0 };
}

let lastClockCalibration = {
  server_epoch_ms: null,
  clock_offset_ms: null,
  rtt_ms: 0,
  calibrated_at: 0,
};

async function probeV2SupervisorHealth() {
  const host = extractSshHost(SSH_TARGET);
  const url = V2_HEALTH_URL || `http://${host}:19080/health`;
  if (V2_HEALTH_DISABLE) {
    return { ok: false, status: "disabled", url, ms: 0, server_epoch_ms: null, clock_offset_ms: null, error: "disabled" };
  }
  const t0 = performance.now();
  const tReqStartMs = Date.now();
  try {
    const resp = await fetch(url, { signal: AbortSignal.timeout(1500) });
    const tReqEndMs = Date.now();
    const ms = Math.round(performance.now() - t0);
    if (resp.status === 401 || resp.status === 403) {
      return { ok: false, status: "auth_required", url, ms, http_status: resp.status, service: "", transport: "", server_epoch_ms: null, clock_offset_ms: null, error: `HTTP ${resp.status} (需鉴权，未校验服务身份)` };
    }
    if (!resp.ok) {
      return { ok: false, status: "offline", url, ms, http_status: resp.status, server_epoch_ms: null, clock_offset_ms: null, error: `HTTP ${resp.status}` };
    }
    let body = null;
    try {
      body = await resp.json();
    } catch {
      return { ok: false, status: "offline", url, ms, http_status: resp.status, server_epoch_ms: null, clock_offset_ms: null, error: "Non-JSON /health response" };
    }
    const bodyStatus = String(body?.status || "").toLowerCase();
    const svcStr = typeof body?.service === "string" ? body.service.trim() : "";
    const hasTrustedService = Boolean(svcStr && /geolab|itasca/i.test(svcStr));
    const hasV2Contract = typeof body?.tools_count === "number" && typeof body?.transport === "string" && body.transport.trim().length > 0;
    if (!body || typeof body !== "object" || Array.isArray(body) || (!hasTrustedService && !hasV2Contract)) {
      return { ok: false, status: "offline", url, ms, http_status: resp.status, server_epoch_ms: null, clock_offset_ms: null, error: "Unexpected /health service identity" };
    }
    if (bodyStatus === "degraded" || bodyStatus === "error" || bodyStatus === "unhealthy" || bodyStatus === "down") {
      return { ok: false, status: "offline", url, ms, http_status: resp.status, server_epoch_ms: null, clock_offset_ms: null, error: `Supervisor status=${bodyStatus}` };
    }
    const serverEpochMs = typeof body?.server_epoch_ms === "number" && Number.isFinite(body.server_epoch_ms)
      ? Math.round(body.server_epoch_ms)
      : null;
    const clockOffsetMs = serverEpochMs !== null ? computeClockOffsetMs(tReqStartMs, tReqEndMs, serverEpochMs) : null;
    lastClockCalibration = {
      server_epoch_ms: serverEpochMs,
      clock_offset_ms: clockOffsetMs,
      rtt_ms: ms,
      calibrated_at: tReqEndMs,
    };
    return {
      ok: true,
      status: "online",
      url,
      ms,
      http_status: resp.status,
      service: String(body?.service || "itasca-geolab-v2-supervisor"),
      transport: String(body?.transport || "streamable_http_v2"),
      pid: typeof body?.pid === "number" ? body.pid : null,
      session_id: typeof body?.session_id === "number" ? body.session_id : null,
      tools_count: typeof body?.tools_count === "number" ? body.tools_count : null,
      active_kid: String(body?.active_kid || ""),
      runtime_dir: String(body?.runtime_dir || ""),
      server_epoch_ms: serverEpochMs,
      clock_offset_ms: clockOffsetMs,
      error: "",
    };
  } catch (e) {
    return {
      ok: false,
      status: "offline",
      url,
      ms: Math.round(performance.now() - t0),
      server_epoch_ms: null,
      clock_offset_ms: null,
      error: String(e?.message || e || "unreachable").slice(0, 140),
    };
  }
}

function buildLinkTopologyPayload({ ok, sshMeta, tailscale, v2Supervisor, remoteData, errorMsg }) {
  const observedAt = Date.now();
  const keyName = path.basename(SSH_KEY || "id_ed25519");
  const ssh = {
    ok: Boolean(ok),
    target: SSH_TARGET,
    key_name: keyName,
    mux_requested: sshMeta?.mux_requested || (SSH_MUX_ENABLED ? "mux" : "direct"),
    mux_effective: sshMeta?.mux_effective || (SSH_MUX_ENABLED ? "mux" : "direct"),
    attempts: Number(sshMeta?.attempts || 1),
    rtt_ms: Number(sshMeta?.rtt_ms || 0),
    error: ok ? "" : String(errorMsg || sshMeta?.error || "SSH 连接失败"),
  };
  const v2 = v2Supervisor || { ok: false, status: "disabled", url: "", ms: 0, error: "" };
  const local = {
    host_name: "Antigravity 宿主",
    mcp_name: "itasca-cockpit",
    mcp_version: "5.5.0",
    pid: process.pid,
    transport: "stdio",
    tailscale,
    v2_supervisor: v2,
    ssh,
  };

  if (!ok || !remoteData) {
    const v2Alive = Boolean(v2?.ok);
    return {
      observed_at: observedAt,
      overall: "fault",
      error_hop: "ssh_tunnel",
      error_msg: v2Alive
        ? `SSH 遥测断链（但 19080 Streamable HTTP 主控正常 ${v2.ms}ms · 网络与模拟机在线）：${ssh.error}`
        : ssh.error,
      local,
      remote: {
        reachable: false,
        reason: "upstream_ssh_failed",
      },
    };
  }

  const mcps = Array.isArray(remoteData.mcps) ? remoteData.mcps : [];
  const solvers = Array.isArray(remoteData.solvers) ? remoteData.solvers : [];
  const rawBridges = remoteData.bridges || {};
  const parseSemver = (raw) => {
    const m = String(raw || "").match(/(\d+)\.(\d+)\.(\d+)/);
    return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : [0, 0, 0];
  };
  const verGte = (a, b) => a[0] !== b[0] ? a[0] > b[0] : a[1] !== b[1] ? a[1] > b[1] : a[2] >= b[2];
  const makeBridgeNode = (port, defaultLabel) => {
    const b = rawBridges[port] || {};
    const up = Boolean(b.up);
    const proc = mcps.find((m) => String(m?.port || "") === port) || null;
    const procPresent = Boolean(proc);
    const info = b.info && typeof b.info === "object" ? b.info : null;
    const detectedProduct = String(info?.product || info?.software || info?.engine || "").trim();
    // Mirror itasca-geolab/bridge_capabilities.py /health negotiation schema
    const bridgeVersion = info
      ? String(info.version || info.bridge_version || info.data?.version || "").trim()
      : "";
    const inst = (info?.instance && typeof info.instance === "object" ? info.instance : null)
      || (info?.bridge_instance && typeof info.bridge_instance === "object" ? info.bridge_instance : null);
    const instanceId = inst?.instance_id ? String(inst.instance_id) : "";
    const instPid = typeof inst?.pid === "number" ? inst.pid : null;
    const capSet = new Set(Array.isArray(info?.capabilities) ? info.capabilities.map(String) : []);
    if (up && info) {
      const sv = parseSemver(bridgeVersion);
      const hasEpoch = Boolean(instanceId) || capSet.has("instance_epoch");
      if (hasEpoch) capSet.add("instance_epoch");
      if (verGte(sv, [0, 6, 13])) {
        if (hasEpoch) capSet.add("structural_envelope");
        capSet.add("plot_ast_guard");
        capSet.add("stale_task_convergence");
      }
    }
    // Distinguish normal on-demand standby vs actual hung bridge listener:
    // itasca_personal.server is only a stdio MCP client wrapper (does not bind 9011/9012);
    // a real hung bridge accepts TCP (tcp_ms != null) but fails/times out on /health.
    const tcpListening = typeof b.tcp_ms === "number";
    const status = up ? "online" : tcpListening ? "fault" : "standby";
    return {
      port,
      default_label: defaultLabel,
      product: detectedProduct || defaultLabel,
      bridge_version: bridgeVersion,
      instance_id: instanceId,
      up,
      proc_present: procPresent,
      pid: instPid ?? proc?.pid ?? null,
      mem_mb: proc?.mem_mb ?? null,
      status,
      ms: typeof b.ms === "number" ? b.ms : null,
      tcp_ms: typeof b.tcp_ms === "number" ? b.tcp_ms : null,
      capabilities: Array.from(capSet).slice(0, 6),
      error: up ? "" : String(b.error || ""),
    };
  };

  const b9011 = makeBridgeNode("9011", "FLAC3D");
  const b9012 = makeBridgeNode("9012", "PFC3D");
  const spans = remoteData.spans_ms || {};
  const ftsOk = remoteData.fts_ok !== false;
  const ftsErr = String(remoteData.fts_err || "");
  const sysOk = remoteData.sys_probe_ok !== false;
  const sysErr = String(remoteData.sys_probe_err || "");
  const repos = remoteData.repos || {
    geolab: { exists: false, path: "D:\\CodexSidecars\\itasca-geolab" },
    itasca_mcp: {
      exists: Boolean(remoteData.git?.head),
      path: "D:\\CodexSidecars\\itasca-mcp\\upstream",
      branch: "lu/main",
      head: remoteData.git?.head || "",
      subject: remoteData.git?.subject || "",
      dirty: remoteData.git?.dirty || 0,
    },
  };

  let overall = "ok";
  let errorHop = null;
  let topErr = "";
  if (v2 && v2.status === "offline") {
    overall = "fault";
    errorHop = "v2_supervisor";
    topErr = `19080 geolab_v2 Streamable HTTP 主控离线（SSH 正常）：${v2.error || "unreachable"}`;
  } else if (v2 && v2.status === "auth_required") {
    overall = "fault";
    errorHop = "v2_supervisor";
    topErr = "19080 geolab_v2 主控需鉴权（HTTP 401/403，未校验服务身份）";
  } else if (b9011.status === "fault") {
    overall = v2 && v2.status === "online" ? "degraded" : "fault";
    errorHop = "bridge_9011";
    topErr = v2 && v2.status === "online"
      ? `9011 (${b9011.product}) 端口已监听但 /health 不可达（19080 主控正常）`
      : `9011 (${b9011.product}) 端口已监听但 /health 不可达`;
  } else if (b9012.status === "fault") {
    overall = v2 && v2.status === "online" ? "degraded" : "fault";
    errorHop = "bridge_9012";
    topErr = v2 && v2.status === "online"
      ? `9012 (${b9012.product}) 端口已监听但 /health 不可达（19080 主控正常）`
      : `9012 (${b9012.product}) 端口已监听但 /health 不可达`;
  } else if (!sysOk) {
    overall = "degraded";
    errorHop = "win_sys";
    topErr = sysErr || "模拟机系统遥测降级";
  } else if (!ftsOk) {
    overall = "degraded";
    errorHop = "fts_db";
    topErr = ftsErr || "FTS 知识库不可读";
  } else if (ssh.mux_effective === "fallback_direct") {
    overall = "degraded";
    errorHop = "ssh_tunnel";
    topErr = "SSH Mux 已降级直连（60s 冷却中）";
  } else if (tailscale?.state === "derp") {
    overall = "degraded";
    errorHop = "tailscale";
    topErr = `Tailscale 正经由 ${tailscale.relay} DERP 中继`;
  }

  return {
    observed_at: observedAt,
    overall,
    error_hop: errorHop,
    error_msg: topErr,
    local,
    remote: {
      reachable: true,
      host_label: tailscale?.peer_name || extractSshHost(SSH_TARGET),
      py_total_ms: typeof spans.py_total_ms === "number" ? spans.py_total_ms : null,
      spans_ms: spans,
      sys_backend: remoteData._meta?.sys_backend || "win32",
      sys_probe_ok: sysOk,
      sys_probe_err: sysErr,
      bridges: { "9011": b9011, "9012": b9012 },
      solvers_count: solvers.length,
      solvers_gb: Number(remoteData.mem_parts?.solver_gb || 0),
      mcps_count: mcps.length,
      lock: remoteData.lock || { locked: false },
      fts: {
        ok: ftsOk,
        rows: Number(remoteData.fts_rows || 0),
        gb: Number(remoteData.fts_gb || 0),
        ms: typeof spans.fts_ms === "number" ? spans.fts_ms : null,
        path: "D:\\CodexSidecars\\itasca-mcp\\local-overlay\\knowledge\\knowledge_fts_v2.sqlite3",
        error: ftsErr,
      },
      repos,
    },
  };
}

async function runSimPython(script, payload = {}, timeoutMs = 15000) {
  const wrapped =
    `import json, sys\n` +
    `sys.stdout.reconfigure(encoding='utf-8')\n` +
    `PAYLOAD = json.loads(${JSON.stringify(JSON.stringify(payload))})\n` +
    script;
  const t0 = performance.now();
  const muxGen = SSH_MUX_ENABLED && Date.now() >= muxCooldownUntil ? ensureActiveMux() : null;
  const muxRequested = muxGen ? "mux" : "direct";
  let muxMode = muxRequested;
  let attempts = 1;
  let result;
  if (muxGen) muxGen.users++;
  try {
    result = await execSimPythonOnce(wrapped, timeoutMs, muxGen);
  } catch (err) {
    if (muxGen) {
      muxGen.users = Math.max(0, muxGen.users - 1);
      if (isMuxRecoverableError(err)) {
        muxCooldownUntil = Date.now() + MUX_COOLDOWN_MS;
        retireMuxGeneration(muxGen);
        muxMode = "fallback_direct";
        attempts = 2;
        const elapsed = performance.now() - t0;
        const remBudget = Math.max(3000, Math.round(timeoutMs - elapsed));
        try {
          result = await execSimPythonOnce(wrapped, remBudget, null);
        } catch (err2) {
          err2.sshMeta = {
            mux_requested: muxRequested,
            mux_effective: muxMode,
            attempts,
            rtt_ms: Math.round(performance.now() - t0),
            error: err2.message,
          };
          throw err2;
        }
      } else {
        if (muxGen.retired && muxGen.users <= 0) disposeMuxGenerationAsync(muxGen);
        err.sshMeta = {
          mux_requested: muxRequested,
          mux_effective: muxMode,
          attempts,
          rtt_ms: Math.round(performance.now() - t0),
          error: err.message,
        };
        throw err;
      }
    } else {
      err.sshMeta = {
        mux_requested: muxRequested,
        mux_effective: muxMode,
        attempts,
        rtt_ms: Math.round(performance.now() - t0),
        error: err.message,
      };
      throw err;
    }
  } finally {
    if (muxGen && attempts === 1 && result !== undefined) {
      muxGen.users = Math.max(0, muxGen.users - 1);
      if (muxGen.retired && muxGen.users <= 0) disposeMuxGenerationAsync(muxGen);
    }
  }
  const rttMs = Math.round(performance.now() - t0);
  if (result && typeof result === "object" && !Array.isArray(result)) {
    const sysBackend = typeof result._sys_backend === "string" ? result._sys_backend : undefined;
    const cpuWindow = typeof result._cpu_window === "string" ? result._cpu_window : undefined;
    const accessDeniedPy = typeof result._access_denied_py === "number" ? result._access_denied_py : undefined;
    if ("_sys_backend" in result) delete result._sys_backend;
    if ("_cpu_window" in result) delete result._cpu_window;
    if ("_access_denied_py" in result) delete result._access_denied_py;
    if (Array.isArray(result._cpu_raw) && result._cpu_raw.length === 3 && result._cpu_raw.every((n) => typeof n === "number" && Number.isFinite(n))) {
      lastCpuSample = { raw: result._cpu_raw, at: Date.now() };
    }
    if ("_cpu_raw" in result) delete result._cpu_raw;
    if (sysBackend === "powershell_fallback" && !FORCE_PS_PROBE && Date.now() >= win32CooldownUntil) {
      win32CooldownUntil = Date.now() + WIN32_COOLDOWN_MS;
    } else if (sysBackend === "win32") {
      win32CooldownUntil = 0;
    }
    result._meta = {
      probe_ms: rttMs,
      mux: muxMode,
      mux_requested: muxRequested,
      attempts,
      ...(sysBackend ? { sys_backend: sysBackend } : {}),
      ...(cpuWindow ? { cpu_window: cpuWindow } : {}),
      ...(accessDeniedPy ? { access_denied_py: accessDeniedPy } : {}),
    };
  }
  return result;
}

const FORCE_PS_PROBE = process.env.ITASCA_FORCE_PS === "1";
const WIN32_COOLDOWN_MS = 60_000;
let win32CooldownUntil = 0;
let lastCpuSample = null; // { raw: [idle, kernel, user], at: number }

const PY_HOST_STATUS = `
import concurrent.futures, ctypes, ctypes.wintypes as wt, datetime, json, os, re, shutil, socket, sqlite3, struct, subprocess, time, urllib.request
from pathlib import Path
try:
    sys.path.insert(0, r"D:\\CodexSidecars\\itasca-geolab\\src")
    from itasca_geolab.code.batch_scheduler import probe_host_resources, compute_dynamic_thread_budget
except Exception:
    def probe_host_resources():
        return {"logical_cores": os.cpu_count() or 32, "avail_mem_gb": 0.0, "active_solvers": 0}
    def compute_dynamic_thread_budget(logical_cores=32, avail_mem_gb=0.0, active_solvers=0):
        avail_t = max(4, int(logical_cores) - int(active_solvers) * 8)
        conc = max(1, min(4, avail_t // 8))
        return {"mode": "fallback", "max_total_threads": int(logical_cores), "max_heavy_conc": conc, "max_threads_per_worker": max(4, min(8, avail_t // conc)), "active_solvers": int(active_solvers)}

res = {"ts": time.strftime("%H:%M:%S"), "ok": True}
t_py_start = time.perf_counter()
force_ps = bool(PAYLOAD.get("force_ps"))
prev_cpu_raw = PAYLOAD.get("prev_cpu_raw")
if not (isinstance(prev_cpu_raw, list) and len(prev_cpu_raw) == 3 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in prev_cpu_raw)):
    prev_cpu_raw = None
else:
    prev_cpu_raw = tuple(int(x) for x in prev_cpu_raw)

class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wt.DWORD), ("dwHighDateTime", wt.DWORD)]

class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]

class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [("Length", wt.USHORT), ("MaximumLength", wt.USHORT), ("Buffer", ctypes.c_void_p)]

def _ft_int(ft):
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

_SOLVER_RE = re.compile(r"^(pfc|flac|3dec|udec)", re.IGNORECASE)
_PY_RE = re.compile(r"^python", re.IGNORECASE)
_PORT_RE = re.compile(r"127\\.0\\.0\\.1:(\\d+)")

def _init_win32():
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        raise RuntimeError("x64 Windows required for SystemProcessInformation offsets")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
    k32.GetSystemTimes.argtypes = [ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME)]
    k32.GetSystemTimes.restype = wt.BOOL
    k32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MEMORYSTATUSEX)]
    k32.GlobalMemoryStatusEx.restype = wt.BOOL
    k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k32.OpenProcess.restype = wt.HANDLE
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CloseHandle.restype = wt.BOOL
    ntdll.NtQuerySystemInformation.argtypes = [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
    ntdll.NtQuerySystemInformation.restype = ctypes.c_long
    ntdll.NtQueryInformationProcess.argtypes = [wt.HANDLE, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
    ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    return k32, ntdll

def _sample_cpu_times(k32):
    i_ft, k_ft, u_ft = _FILETIME(), _FILETIME(), _FILETIME()
    if not k32.GetSystemTimes(ctypes.byref(i_ft), ctypes.byref(k_ft), ctypes.byref(u_ft)):
        raise RuntimeError("GetSystemTimes failed")
    return (_ft_int(i_ft), _ft_int(k_ft), _ft_int(u_ft))

def _probe_win32_mem_and_procs(k32, ntdll):
    mem = _MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not k32.GlobalMemoryStatusEx(ctypes.byref(mem)) or mem.ullTotalPhys <= 0:
        raise RuntimeError("GlobalMemoryStatusEx failed")
    tot_gb = round(mem.ullTotalPhys / (1024.0 ** 3), 2)
    free_gb = round(mem.ullAvailPhys / (1024.0 ** 3), 2)

    SystemProcessInformation = 5
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    ProcessCommandLineInformation = 60
    ERROR_ACCESS_DENIED = 5
    ERROR_INVALID_PARAMETER = 87
    STATUS_ACCESS_DENIED = -1073741790  # 0xC0000022 signed c_long

    sz = 512 * 1024
    buf = None
    st = -1
    for _ in range(5):
        buf = ctypes.create_string_buffer(sz)
        ret = ctypes.c_ulong(0)
        st = ntdll.NtQuerySystemInformation(SystemProcessInformation, buf, sz, ctypes.byref(ret))
        if st == 0:
            break
        if ret.value > sz and ret.value <= 64 * 1024 * 1024:
            sz = ret.value + 65536
        elif sz < 32 * 1024 * 1024:
            sz *= 2
        else:
            break
    if st != 0 or buf is None:
        raise RuntimeError(f"NtQuerySystemInformation failed: st={st}")

    def _get_cmdline(h):
        ret_len = ctypes.c_ulong(0)
        buf_sz = 4096
        cbuf = ctypes.create_string_buffer(buf_sz)
        cst = ntdll.NtQueryInformationProcess(h, ProcessCommandLineInformation, cbuf, buf_sz, ctypes.byref(ret_len))
        if cst != 0 and buf_sz < ret_len.value <= 65536:
            cbuf = ctypes.create_string_buffer(ret_len.value)
            cst = ntdll.NtQueryInformationProcess(h, ProcessCommandLineInformation, cbuf, ret_len.value, ctypes.byref(ret_len))
        if cst == STATUS_ACCESS_DENIED:
            return ("denied", "")
        if cst != 0:
            return ("err", "")
        us = _UNICODE_STRING.from_buffer_copy(cbuf)
        if not us.Buffer or us.Length == 0:
            return ("ok", "")
        if (us.Length % 2) != 0:
            return ("err", "")
        off_c = us.Buffer - ctypes.addressof(cbuf)
        if off_c < 0 or (off_c + us.Length) > len(cbuf):
            return ("err", "")
        return ("ok", cbuf.raw[off_c:off_c + us.Length].decode("utf-16-le", errors="replace"))

    raw = buf.raw
    raw_len = len(raw)
    base_addr = ctypes.addressof(buf)
    solvers = []
    mcps = []
    incomplete = []
    access_denied_py = 0
    off = 0
    # x64 SYSTEM_PROCESS_INFORMATION verified offsets:
    # 0x00 NextEntryOffset(u32), 0x20 CreateTime(i64), 0x38 ImageName.Length(u16),
    # 0x40 ImageName.Buffer(u64), 0x50 UniqueProcessId(u64), 0x90 WorkingSetSize(u64)
    for _ in range(16384):
        if off < 0 or off + 0x98 > raw_len:
            raise RuntimeError("SystemProcessInformation offset out of bounds")
        next_off = struct.unpack_from("<I", raw, off)[0]
        create_time = struct.unpack_from("<q", raw, off + 0x20)[0]
        name_len = struct.unpack_from("<H", raw, off + 0x38)[0]
        name_ptr = struct.unpack_from("<Q", raw, off + 0x40)[0]
        pid = int(struct.unpack_from("<Q", raw, off + 0x50)[0])
        ws_bytes = struct.unpack_from("<Q", raw, off + 0x90)[0]
        name = ""
        if name_ptr and name_len and (name_len % 2) == 0:
            rel = name_ptr - base_addr
            if 0 <= rel and (rel + name_len) <= raw_len:
                name = raw[rel:rel + name_len].decode("utf-16-le", errors="replace")
        mb = round(ws_bytes / 1048576.0, 1)
        if name and _SOLVER_RE.match(name):
            # Zero OpenProcess required: exact WorkingSetSize even for elevated solvers!
            solvers.append({"pid": pid, "name": name, "mem_mb": mb})
        elif name and _PY_RE.match(name) and mb > 25.0:
            ctypes.set_last_error(0)
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                err_c = ctypes.get_last_error()
                if err_c == ERROR_ACCESS_DENIED:
                    # PowerShell Win32_Process.CommandLine is also null for elevated procs; record transparently without 2s fallback
                    access_denied_py += 1
                elif err_c != ERROR_INVALID_PARAMETER:
                    incomplete.append(f"py OpenProcess({pid}) err={err_c}")
            else:
                try:
                    c_kind, cmd = _get_cmdline(h)
                    if c_kind == "denied":
                        access_denied_py += 1
                    elif c_kind != "ok":
                        incomplete.append(f"py cmdline({pid}) failed")
                    elif "itasca_personal.server" in cmd:
                        m = _PORT_RE.search(cmd)
                        started = ""
                        if create_time > 116444736000000000:
                            started = datetime.datetime.fromtimestamp((create_time - 116444736000000000) / 1e7).strftime("%m-%d %H:%M")
                        mcps.append({
                            "pid": pid,
                            "port": m.group(1) if m else "?",
                            "mem_mb": mb,
                            "started": started,
                        })
                finally:
                    k32.CloseHandle(h)
        if next_off == 0:
            break
        off += next_off
    else:
        raise RuntimeError("SystemProcessInformation exceeded entry limit")

    if incomplete:
        raise RuntimeError("Win32 incomplete proc telemetry: " + "; ".join(incomplete[:3]))
    return {"total_mem_gb": tot_gb, "free_mem_gb": free_gb, "solvers": solvers, "mcps": mcps, "_access_denied_py": access_denied_py}

def _probe_bridge(port):
    t = time.perf_counter()
    tcp_ms = None
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.15):
            pass
        tcp_ms = round((time.perf_counter() - t) * 1000.0, 1)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=0.4) as r:
            body = json.loads(r.read().decode("utf-8", errors="replace"))
            return {"up": r.status == 200, "tcp_ms": tcp_ms, "ms": round((time.perf_counter() - t) * 1000.0, 1), "info": body}
    except Exception as e:
        return {"up": False, "tcp_ms": tcp_ms, "ms": round((time.perf_counter() - t) * 1000.0, 1), "error": str(e)[:120]}

def _probe_git_repo(repo_path, check_ahead=False):
    t = time.perf_counter()
    deadline = t + 2.4
    p = Path(repo_path)
    if not p.is_dir():
        return {"exists": False, "ok": False, "path": repo_path, "ms": round((time.perf_counter() - t) * 1000.0, 1)}
    def _run_git(args):
        rem = deadline - time.perf_counter()
        if rem <= 0.1:
            raise TimeoutError("git repo probe budget exceeded")
        r = subprocess.run(["git", "--no-optional-locks", "-C", repo_path, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=min(1.2, rem))
        if r.returncode != 0:
            raise RuntimeError((r.stderr or f"git {args[0]} rc={r.returncode}").strip()[:100])
        return r.stdout
    try:
        head_raw = _run_git(["log", "-1", "--format=%h|%s"]).strip()
        branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"]).strip()
        ahead = 0
        if check_ahead:
            try:
                ah = _run_git(["rev-list", "--count", "origin/lu/main..lu/main"]).strip()
                ahead = int(ah) if ah.isdigit() else 0
            except Exception:
                ahead = 0
        dirty_out = _run_git(["status", "--short"])
        dirty = len([l for l in dirty_out.splitlines() if l.strip()])
        return {
            "exists": True,
            "ok": True,
            "path": repo_path,
            "branch": branch,
            "head": head_raw.split("|")[0] if head_raw else "",
            "subject": head_raw.split("|", 1)[1][:80] if "|" in head_raw else "",
            "ahead": ahead,
            "dirty": dirty,
            "ms": round((time.perf_counter() - t) * 1000.0, 1),
        }
    except Exception as e:
        return {"exists": True, "ok": False, "path": repo_path, "error": str(e)[:120], "ms": round((time.perf_counter() - t) * 1000.0, 1)}

def _validate_sys_info(d):
    if not isinstance(d, dict):
        raise RuntimeError("Telemetry payload is not an object")
    cpu = d.get("cpu_pct")
    if not isinstance(cpu, (int, float)) or isinstance(cpu, bool) or cpu != cpu or cpu < 0 or cpu > 100:
        raise RuntimeError(f"Invalid cpu_pct: {cpu!r}")
    tot = d.get("total_mem_gb")
    free = d.get("free_mem_gb")
    if not isinstance(tot, (int, float)) or isinstance(tot, bool) or tot != tot or tot <= 0:
        raise RuntimeError(f"Invalid total_mem_gb: {tot!r}")
    if not isinstance(free, (int, float)) or isinstance(free, bool) or free != free or free < 0:
        raise RuntimeError(f"Invalid free_mem_gb: {free!r}")
    if not isinstance(d.get("solvers"), list) or not isinstance(d.get("mcps"), list):
        raise RuntimeError("Missing solvers/mcps arrays")
    return d

def _probe_powershell_fallback():
    ps = r"""
$ProgressPreference='SilentlyContinue'
$ErrorActionPreference='Stop'
try {
  $cpu = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
  if ($null -eq $cpu) { throw 'Win32_Processor returned null LoadPercentage' }
  $os = Get-CimInstance Win32_OperatingSystem
  if ($null -eq $os) { throw 'Win32_OperatingSystem returned null' }
  $totMem = [math]::Round($os.TotalVisibleMemorySize / 1MB, 2)
  $freeMem = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
  $procs = @(Get-CimInstance Win32_Process)
  $solvers = @($procs | Where-Object { $_.Name -match '^(pfc|flac|3dec|udec)' } | ForEach-Object {
    @{ pid=$_.ProcessId; name=$_.Name; mem_mb=[math]::Round($_.WorkingSetSize/1MB, 1) }
  })
  $mcps = @($procs | Where-Object { $_.CommandLine -match 'itasca_personal\\.server' -and $_.WorkingSetSize -gt 25MB } | ForEach-Object {
    $u = if ($_.CommandLine -match '127\\.0\\.0\\.1:(\\d+)') { $Matches[1] } else { '?' }
    @{ pid=$_.ProcessId; port=$u; mem_mb=[math]::Round($_.WorkingSetSize/1MB, 1); started=$_.CreationDate.ToString('MM-dd HH:mm') }
  })
  @{ cpu_pct=[double]$cpu; total_mem_gb=$totMem; free_mem_gb=$freeMem; solvers=@($solvers); mcps=@($mcps) } | ConvertTo-Json -Compress -Depth 4
} catch {
  [Console]::Error.WriteLine($_.Exception.Message)
  exit 1
}
"""
    out_ps = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
    if out_ps.returncode == 0 and out_ps.stdout.strip():
        parsed = json.loads(out_ps.stdout.strip())
        # PowerShell ConvertTo-Json collapses 1-element arrays unless wrapped; normalize defensively before validation
        if isinstance(parsed, dict):
            if parsed.get("solvers") is not None and not isinstance(parsed["solvers"], list):
                parsed["solvers"] = [parsed["solvers"]]
            if parsed.get("mcps") is not None and not isinstance(parsed["mcps"], list):
                parsed["mcps"] = [parsed["mcps"]]
        return _validate_sys_info(parsed)
    raise RuntimeError((out_ps.stderr or out_ps.stdout or "PowerShell telemetry failed").strip()[:160])

sys_probe_ok = False
sys_probe_err = ""
sys_backend = "win32"
sys_info = {}
w32_api = None
cpu_t1 = None
t_cpu_start = 0.0

if not force_ps and (os.cpu_count() or 0) <= 64:
    try:
        w32_api = _init_win32()
        cpu_t1 = _sample_cpu_times(w32_api[0])
        t_cpu_start = time.perf_counter()
    except Exception as e:
        w32_api = None
        sys_probe_err = f"Win32 init failed: {e}"[:160]

with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
    fut_9011 = ex.submit(_probe_bridge, 9011)
    fut_9012 = ex.submit(_probe_bridge, 9012)
    fut_git_mcp = ex.submit(_probe_git_repo, r"D:\\CodexSidecars\\itasca-mcp\\upstream", True)
    fut_git_geo = ex.submit(_probe_git_repo, r"D:\\CodexSidecars\\itasca-geolab", False)
    t_w32_s = time.perf_counter()
    fut_w32 = ex.submit(_probe_win32_mem_and_procs, *w32_api) if w32_api else None

    lock_paths = [
        Path(r"D:\\CodexSidecars\\itasca-geolab\\_state\\active_owner.lock"),
        Path(r"D:\\CodexSidecars\\itasca-mcp\\_state\\active_owner.lock"),
    ]
    lock_info = {"locked": False, "owner": None, "scope": None, "rem_min": 0, "ttl_min": 120}
    for lock_p in lock_paths:
        if not lock_p.is_file():
            continue
        try:
            ld = json.loads(lock_p.read_text(encoding="utf-8"))
            rem = max(0.0, float(ld.get("expires_at", 0)) - time.time())
            ttl = max(1.0, float(ld.get("ttl_sec", 7200)) / 60.0)
            if rem > 0:
                lock_info = {"locked": True, "owner": ld.get("host"), "scope": ld.get("scope"), "pid": ld.get("pid"), "rem_min": round(rem / 60.0, 1), "ttl_min": round(ttl, 1)}
                break
        except Exception as _le:
            lock_info = {"locked": True, "owner": "CORRUPT_LOCK", "scope": f"{lock_p.parent.parent.name}:{type(_le).__name__}", "rem_min": 0, "ttl_min": 120}
            break

    fts_rows, fts_gb, fts_ok, fts_err, fts_ms = 0, 0.0, False, "", 0.0
    t_fts = time.perf_counter()
    v2 = Path(r"D:\\CodexSidecars\\itasca-mcp\\local-overlay\\knowledge\\knowledge_fts_v2.sqlite3")
    if v2.is_file():
        try:
            fts_gb = round(v2.stat().st_size / (1024.0 ** 3), 2)
            _fts_shm = Path(str(v2) + "-shm")
            _fts_wal = Path(str(v2) + "-wal")
            _fts_wal_empty = (not _fts_wal.is_file()) or _fts_wal.stat().st_size == 0
            if _fts_shm.is_file():
                con = sqlite3.connect(f"file:{v2.as_posix()}?mode=ro", uri=True, timeout=3.0)
            elif _fts_wal_empty:
                con = sqlite3.connect(f"file:{v2.as_posix()}?mode=ro&immutable=1", uri=True, timeout=3.0)
            else:
                con = None
                fts_err = "存在未合并 WAL 且无活跃 -shm（只读跳过，零写入）"
            if con is not None:
                try:
                    fts_rows = int(con.execute("SELECT COUNT(*) FROM entries_meta").fetchone()[0])
                    fts_ok = True
                finally:
                    con.close()
        except Exception as e:
            fts_ok = False
            fts_err = str(e)[:120]
    else:
        fts_err = "knowledge_fts_v2.sqlite3 not found"
    fts_ms = round((time.perf_counter() - t_fts) * 1000.0, 1)

    try:
        du = shutil.disk_usage("D:\\\\")
        GIB = 1024.0 ** 3
        disk_d = {
            "total_gb": round(du.total / GIB, 1),
            "used_gb": round(du.used / GIB, 1),
            "free_gb": round(du.free / GIB, 1),
            "used_pct": round(du.used / du.total * 100.0, 1),
        }
    except Exception:
        disk_d = {"total_gb": 0.0, "used_gb": 0.0, "free_gb": 0.0, "used_pct": 0.0}
    tpl_dir = Path(r"D:\\CodexSidecars\\itasca-mcp\\own-library\\templates")
    tpl_count = len(list(tpl_dir.glob("*.p3*"))) if tpl_dir.is_dir() else 0

    bridges = {}
    for p_str, fut in (("9011", fut_9011), ("9012", fut_9012)):
        try:
            bridges[p_str] = fut.result()
        except Exception as e:
            bridges[p_str] = {"up": False, "error": str(e)[:120]}

    try:
        git_mcp = fut_git_mcp.result(timeout=2.6)
    except Exception as e:
        git_mcp = {"exists": False, "ok": False, "path": r"D:\\CodexSidecars\\itasca-mcp\\upstream", "error": str(e)[:120]}
    try:
        git_geo = fut_git_geo.result(timeout=2.6)
    except Exception as e:
        git_geo = {"exists": False, "ok": False, "path": r"D:\\CodexSidecars\\itasca-geolab", "error": str(e)[:120]}

    w32_ms = None
    if fut_w32 is not None and cpu_t1 is not None:
        try:
            w32_info = fut_w32.result()
            w32_ms = round((time.perf_counter() - t_w32_s) * 1000.0, 1)
            access_denied_py = int(w32_info.pop("_access_denied_py", 0) or 0)
            cpu_window = "instant_180ms"
            curr_cpu_raw = None
            if prev_cpu_raw is not None:
                c_now = _sample_cpu_times(w32_api[0])
                di, dk, du_t = c_now[0] - prev_cpu_raw[0], c_now[1] - prev_cpu_raw[1], c_now[2] - prev_cpu_raw[2]
                tot_t = dk + du_t
                if di >= 0 and dk >= 0 and du_t >= 0 and tot_t > 0 and di <= tot_t:
                    w32_info["cpu_pct"] = round((tot_t - di) / tot_t * 100.0, 1)
                    curr_cpu_raw = list(c_now)
                    cpu_window = "interval"
            if curr_cpu_raw is None:
                rem_sleep = 0.18 - (time.perf_counter() - t_cpu_start)
                if rem_sleep > 0:
                    time.sleep(rem_sleep)
                i2, k2, u2 = _sample_cpu_times(w32_api[0])
                di, dk, du_t = i2 - cpu_t1[0], k2 - cpu_t1[1], u2 - cpu_t1[2]
                tot_t = dk + du_t
                if di < 0 or dk < 0 or du_t < 0 or tot_t <= 0 or di > tot_t:
                    c1 = _sample_cpu_times(w32_api[0])
                    time.sleep(0.14)
                    c2 = _sample_cpu_times(w32_api[0])
                    di, dk, du_t = c2[0] - c1[0], c2[1] - c1[1], c2[2] - c1[2]
                    tot_t = dk + du_t
                    i2, k2, u2 = c2
                if di < 0 or dk < 0 or du_t < 0 or tot_t <= 0 or di > tot_t:
                    raise RuntimeError("Invalid GetSystemTimes delta")
                w32_info["cpu_pct"] = round((tot_t - di) / tot_t * 100.0, 1)
                curr_cpu_raw = [i2, k2, u2]
            sys_info = _validate_sys_info(w32_info)
            sys_probe_ok = True
            sys_backend = "win32"
        except Exception as e:
            sys_probe_err = f"Win32 probe failed: {e}"[:160]
            curr_cpu_raw = None
            cpu_window = ""
            access_denied_py = 0
    else:
        curr_cpu_raw = None
        cpu_window = ""
        access_denied_py = 0

if not sys_probe_ok:
    sys_backend = "powershell_fallback"
    try:
        sys_info = _probe_powershell_fallback()
        sys_probe_ok = True
        sys_probe_err = ""
    except Exception as e:
        sys_probe_err = f"PowerShell fallback failed: {e}"[:160]

if sys_probe_ok and sys_backend == "win32":
    host = {
        "logical_cores": os.cpu_count() or 32,
        "avail_mem_gb": float(sys_info.get("free_mem_gb") or 0.0),
        "active_solvers": len(sys_info.get("solvers") or []),
    }
else:
    try:
        host = probe_host_resources()
    except Exception:
        host = {"logical_cores": os.cpu_count() or 32, "avail_mem_gb": 0.0, "active_solvers": 0}

budget = compute_dynamic_thread_budget(
    logical_cores=host["logical_cores"],
    avail_mem_gb=host["avail_mem_gb"],
    active_solvers=host["active_solvers"],
)

solvers = (
    sys_info.get("solvers") if isinstance(sys_info.get("solvers"), list) else ([sys_info["solvers"]] if sys_info.get("solvers") else [])
) if sys_probe_ok else None
mcps = (
    sys_info.get("mcps") if isinstance(sys_info.get("mcps"), list) else ([sys_info["mcps"]] if sys_info.get("mcps") else [])
) if sys_probe_ok else []
tot_mem = round(float(sys_info.get("total_mem_gb") or 64.0), 1)
free_mem = round(float(sys_info.get("free_mem_gb") if sys_probe_ok and sys_info.get("free_mem_gb") is not None else host["avail_mem_gb"]), 1)
solver_gb = round(sum(float(s.get("mem_mb") or 0) for s in (solvers or [])) / 1024.0, 2)
mcp_gb = round(sum(float(m.get("mem_mb") or 0) for m in mcps) / 1024.0, 2)
sys_gb = round(max(0.0, tot_mem - free_mem - solver_gb - mcp_gb), 2)

res.update({
    "_sys_backend": sys_backend,
    "_cpu_raw": curr_cpu_raw,
    "_cpu_window": cpu_window,
    "_access_denied_py": access_denied_py,
    "sys_probe_ok": sys_probe_ok,
    "sys_probe_err": sys_probe_err,
    "cpu_pct": round(float(sys_info.get("cpu_pct")), 1) if (sys_probe_ok and sys_info.get("cpu_pct") is not None) else None,
    "logical_cores": host["logical_cores"],
    "free_mem_gb": free_mem,
    "total_mem_gb": tot_mem,
    "mem_parts": {"solver_gb": solver_gb, "mcp_gb": mcp_gb, "sys_gb": sys_gb, "free_gb": free_mem},
    "disk_d": disk_d,
    "templates_count": tpl_count,
    "solvers": solvers,
    "mcps": mcps,
    "bridges": bridges,
    "lock": lock_info,
    "budget": budget,
    "git": {
        "head": git_mcp.get("head", ""),
        "subject": git_mcp.get("subject", ""),
        "ahead": int(git_mcp.get("ahead", 0) or 0),
        "dirty": int(git_mcp.get("dirty", 0) or 0),
    },
    "repos": {"geolab": git_geo, "itasca_mcp": git_mcp},
    "fts_rows": fts_rows,
    "fts_gb": fts_gb,
    "fts_ok": fts_ok,
    "fts_err": fts_err,
    "spans_ms": {
        "py_total_ms": round((time.perf_counter() - t_py_start) * 1000.0, 1),
        "p9011_ms": bridges.get("9011", {}).get("ms"),
        "p9012_ms": bridges.get("9012", {}).get("ms"),
        "git_mcp_ms": git_mcp.get("ms"),
        "git_geo_ms": git_geo.get("ms"),
        "w32_ms": w32_ms,
        "fts_ms": fts_ms,
    },
})
import math as _hmath
def _hs_san(o):
    if isinstance(o, float): return o if _hmath.isfinite(o) else None
    if isinstance(o, dict): return {k: _hs_san(v) for k, v in o.items()}
    if isinstance(o, list): return [_hs_san(v) for v in o]
    return o
print(json.dumps(_hs_san(res), ensure_ascii=False, allow_nan=False))
`;

const PY_LIST_CASES = `
import json, os, re, time
from datetime import datetime
from pathlib import Path

root = Path(r"D:\\CodexSidecars\\itasca-mcp\\own-library\\cases")
wanted = str(PAYLOAD.get("case_id") or "").strip()
wanted_trace = str(PAYLOAD.get("trace_id") or "").strip()

def _finite_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")

def _sanitize_json(obj):
    if isinstance(obj, float):
        return obj if _finite_num(obj) else None
    if isinstance(obj, (bytes, bytearray)):
        return bytes(obj).hex()[:64]
    if isinstance(obj, dict):
        return {str(k): _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_json(v) for v in obj]
    return obj

def _open_v2_db_ro(v2_db):
    import sqlite3 as _sq
    import struct as _st
    if not v2_db.is_file():
        return None, "missing"
    _wal = Path(str(v2_db) + "-wal")
    _consistent = False
    _buf = bytearray()
    _wbytes = b""
    for _attempt in range(3):
        try:
            _st1 = v2_db.stat()
            _sig1 = (_st1.st_mtime_ns, _st1.st_size)
            _w_sig1 = (_wal.stat().st_mtime_ns, _wal.stat().st_size) if _wal.is_file() else None
            _buf = bytearray(v2_db.read_bytes())
            _wbytes = _wal.read_bytes() if _wal.is_file() else b""
            _st2 = v2_db.stat()
            _sig2 = (_st2.st_mtime_ns, _st2.st_size)
            _w_sig2 = (_wal.stat().st_mtime_ns, _wal.stat().st_size) if _wal.is_file() else None
            if _sig1 == _sig2 and _w_sig1 == _w_sig2:
                _consistent = True
                break
        except OSError:
            continue
    if len(_wbytes) >= 32 and len(_buf) >= 100:
        try:
            _ps = _st.unpack(">H", _buf[16:18])[0]
            if _ps == 1:
                _ps = 65536
            _magic, _fmt, _wps, _ckpt, _s1, _s2, _ck1, _ck2 = _st.unpack(">8I", _wbytes[:32])
            if _magic in (0x377F0682, 0x377F0683) and _wps == _ps and _ps >= 512:
                _end = ">" if _magic == 0x377F0683 else "<"
                def _wck(data, s0, s1):
                    for off in range(0, len(data), 8):
                        x0, x1 = _st.unpack_from(_end + "2I", data, off)
                        s0 = (s0 + x0 + s1) & 0xFFFFFFFF
                        s1 = (s1 + x1 + s0) & 0xFFFFFFFF
                    return s0, s1
                _h0, _h1 = _wck(_wbytes[:24], 0, 0)
                if (_h0, _h1) == (_ck1, _ck2):
                    _pos = 32
                    _fsz = 24 + _ps
                    _cur0, _cur1 = _h0, _h1
                    _pend = []
                    _comm = {}
                    _comm_pages = None
                    while _pos + _fsz <= len(_wbytes):
                        _pgno, _dbp, _fs1, _fs2, _fc1, _fc2 = _st.unpack_from(">6I", _wbytes, _pos)
                        if _fs1 != _s1 or _fs2 != _s2 or _pgno == 0:
                            break
                        _cur0, _cur1 = _wck(_wbytes[_pos:_pos + 8], _cur0, _cur1)
                        _pdata = _wbytes[_pos + 24:_pos + _fsz]
                        _cur0, _cur1 = _wck(_pdata, _cur0, _cur1)
                        if (_cur0, _cur1) != (_fc1, _fc2):
                            break
                        _pend.append((_pgno, _pdata))
                        if _dbp > 0:
                            for _pn, _pd in _pend:
                                _comm[_pn] = _pd
                            _comm_pages = _dbp
                            _pend.clear()
                        _pos += _fsz
                    if _comm_pages is not None and _comm_pages > 0:
                        _need = _comm_pages * _ps
                        if len(_buf) < _need:
                            _buf.extend(b"\\x00" * (_need - len(_buf)))
                        elif len(_buf) > _need:
                            del _buf[_need:]
                        for _pn, _pd in _comm.items():
                            _off = (_pn - 1) * _ps
                            if _off + _ps <= len(_buf):
                                _buf[_off:_off + _ps] = _pd
        except Exception:
            pass
    if len(_buf) >= 20 and _buf[18] == 2:
        _buf[18] = 1
        _buf[19] = 1
    _con = _sq.connect(":memory:")
    _con.deserialize(bytes(_buf))
    return _con, ("" if _consistent else "v2_db_concurrent_checkpoint")

if wanted_trace:
    import sqlite3 as _sq
    v2_db = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\v2-workflow.sqlite3")
    job_info = None
    db_warning = None
    try:
        _con, _err = _open_v2_db_ro(v2_db)
        if _err and _err != "missing":
            db_warning = _err
        if _con is not None:
            try:
                _con.row_factory = _sq.Row
                _cols = {r[1] for r in _con.execute("PRAGMA table_info(jobs)")}
                _sel_cols = ["job_id", "idempotency_key", "product", "driver", "operation", "status", "worker_pid", "exit_code", "output_cas_sha", "created_at", "updated_at"]
                for _opt_c in ("trace_id", "threads_assigned", "case_id"):
                    if _opt_c in _cols:
                        _sel_cols.append(_opt_c)
                if "trace_id" in _cols:
                    _row = _con.execute(f"SELECT {', '.join(_sel_cols)} FROM jobs WHERE trace_id = ? LIMIT 1", (wanted_trace,)).fetchone()
                else:
                    _row = None
                if _row is None:
                    _row = _con.execute(f"SELECT {', '.join(_sel_cols)} FROM jobs WHERE job_id = ? LIMIT 1", (wanted_trace,)).fetchone()
                if _row:
                    job_info = dict(_row)
            finally:
                _con.close()
    except Exception as _dbe:
        db_warning = f"{type(_dbe).__name__}: {str(_dbe)[:120]}"
    spans = []
    seen_spans = set()
    _tl_candidates = [Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\timing-ledger.jsonl")]
    if root.is_dir():
        _tl_candidates.extend(root.glob("*/evidence/timing-ledger.jsonl"))
    for _tlp in _tl_candidates:
        if not _tlp.is_file():
            continue
        try:
            _lines = _tlp.read_text(encoding="utf-8", errors="replace").splitlines()[-300:]
        except Exception:
            continue
        for _ln in _lines:
            if not _ln.strip() or wanted_trace not in _ln:
                continue
            try:
                _sp = json.loads(_ln)
            except Exception:
                continue
            if not isinstance(_sp, dict):
                continue
            if _sp.get("trace_id") == wanted_trace or _sp.get("execution_id") == wanted_trace:
                _sid = str(_sp.get("span_id") or f"{_sp.get('phase')}:{_sp.get('duration_ms')}")
                if _sid not in seen_spans:
                    seen_spans.add(_sid)
                    _bd = _sp.get("breakdown")
                    spans.append({
                        "phase": str(_sp.get("phase") or "other")[:40],
                        "duration_ms": _sp.get("duration_ms"),
                        "threads": _sp.get("threads"),
                        "status": str(_sp.get("status") or "")[:24],
                        "source_tool": str(_sp.get("source_tool") or "")[:32],
                        "breakdown": {str(bk)[:32]: (str(bv)[:120] if isinstance(bv, str) else bv) for bk, bv in list(_bd.items())[:8]} if isinstance(_bd, dict) else {},
                    })
    decisions = []
    _dlp = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\decision_logs.jsonl")
    if _dlp.is_file():
        try:
            _dlines = _dlp.read_text(encoding="utf-8", errors="replace").splitlines()[-400:]
        except Exception:
            _dlines = []
        for _ln in _dlines:
            if not _ln.strip() or wanted_trace not in _ln:
                continue
            try:
                _dr = json.loads(_ln)
            except Exception:
                continue
            if not isinstance(_dr, dict):
                continue
            if _dr.get("trace_id") == wanted_trace:
                decisions.append({
                    "ts": str(_dr.get("ts") or "")[:32],
                    "trace_id": str(_dr.get("trace_id") or "")[:64],
                    "product": str(_dr.get("product") or "")[:24],
                    "operation": str(_dr.get("operation") or "")[:24],
                    "source": str(_dr.get("source") or "")[:32],
                    "rule_id": str(_dr.get("rule_id") or "")[:80],
                    "cluster_sig": str(_dr.get("cluster_sig") or "")[:64],
                    "enforcement_action": str(_dr.get("enforcement_action") or "")[:16],
                    "verdict": str(_dr.get("verdict") or "")[:16],
                    "line": _dr.get("line"),
                })
    incidents_tr = []
    _evp = Path(r"D:\\CodexSidecars\\itasca-geolab\\src\\itasca_geolab\\evolution_ledger.jsonl")
    if _evp.is_file():
        try:
            _elines = _evp.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            _elines = []
        for _ln in _elines:
            if not _ln.strip() or wanted_trace not in _ln:
                continue
            try:
                _ir = json.loads(_ln)
            except Exception:
                continue
            if not isinstance(_ir, dict):
                continue
            if _ir.get("trace_id") == wanted_trace:
                incidents_tr.append({"incident_id": str(_ir.get("incident_id") or "")[:40], "status": str(_ir.get("status") or "")[:24], "trigger_type": str(_ir.get("trigger_type") or "")[:48], "problem": str(_ir.get("problem") or "")[:140]})
    print(json.dumps(_sanitize_json({"ok": True, "trace_detail": {"trace_id": wanted_trace, "job": job_info, "db_warning": db_warning, "timing_spans": spans[:20], "decisions": decisions[:20], "incidents": incidents_tr[:10]}}), ensure_ascii=False, allow_nan=False))
    raise SystemExit(0)

lock_scope = ""
lock_p = Path(r"D:\\CodexSidecars\\itasca-mcp\\_state\\active_owner.lock")
if lock_p.is_file():
    try:
        ld = json.loads(lock_p.read_text(encoding="utf-8"))
        if float(ld.get("expires_at", 0)) > time.time():
            lock_scope = str(ld.get("scope") or "")
    except Exception:
        pass

def latest_mtime(cdir: Path) -> float:
    mt = cdir.stat().st_mtime
    for sub in ("outputs/results_summary.json", "evidence/verifier-audit.md", "evidence/autoloop-closeout.json", "outputs/plots", "outputs/sim"):
        p = cdir / sub
        if p.exists():
            mt = max(mt, p.stat().st_mtime)
    sim_d = cdir / "outputs" / "sim"
    if sim_d.is_dir():
        for td in sim_d.glob("trials*"):
            if td.exists():
                mt = max(mt, td.stat().st_mtime)
    return mt

def _finite_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")

def _nonneg_int(v):
    return int(v) if (_finite_num(v) and v >= 0) else 0

def _nonneg_float(v):
    return float(v) if (_finite_num(v) and v >= 0) else 0.0

def _sanitize_json(obj):
    if isinstance(obj, float):
        return obj if (obj == obj and abs(obj) != float("inf")) else None
    if isinstance(obj, dict):
        return {k: _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_json(v) for v in obj]
    return obj

def extract_physics(sd: dict) -> dict:
    phy = {
        "title": sd.get("title") or sd.get("paper_title") or "",
        "paper_id": sd.get("paper_id") or sd.get("paper_ref") or "",
        "product": sd.get("product") or "",
        "kpis": [], "cracks": None, "energy": None, "groups": [],
    }
    kpi_specs = [
        ("peak_stress_mpa", "峰值强度", "MPa"),
        ("dry_bts_mpa", "干燥抗拉 BTS", "MPa"),
        ("peak_bts_mpa", "峰值抗拉", "MPa"),
        ("dry_ucs_mpa", "干燥 UCS", "MPa"),
        ("ucs_mpa", "UCS", "MPa"),
        ("elastic_modulus_gpa", "弹性模量 E", "GPa"),
        ("dry_modulus_gpa", "干燥模量 E", "GPa"),
        ("ucs_bts_ratio", "压拉比 UCS/BTS", "×"),
        ("dry_err_vs_exp_pct", "干燥试验误差", "%"),
        ("aki_b", "声发射 b 值", ""),
        ("n_events", "AE 事件数", ""),
    ]
    for key, label, unit in kpi_specs:
        v = sd.get(key)
        if _finite_num(v):
            fmt = f"{v:.3g}" if abs(v) < 10 else (f"{v:,.0f}" if float(v).is_integer() else f"{v:.2f}")
            phy["kpis"].append({"label": label, "value": fmt, "unit": unit})
    if any(k in sd for k in ("crack_total", "crack_tension", "crack_shear")):
        ct = _nonneg_int(sd.get("crack_tension"))
        cs = _nonneg_int(sd.get("crack_shear"))
        cu = _nonneg_int(sd.get("crack_unknown"))
        tot = max(_nonneg_int(sd.get("crack_total")), ct + cs + cu)
        if tot > 0:
            phy["cracks"] = {
                "total": tot, "tension": ct, "shear": cs, "unknown": cu,
                "tension_pct": round(min(100.0, ct / tot * 100.0), 1),
                "shear_pct": round(min(100.0, cs / tot * 100.0), 1),
            }
    ep = sd.get("energy_partition_final_J") or sd.get("energy_budget") or sd.get("energy_partition")
    if isinstance(ep, dict):
        bw = _nonneg_float(ep.get("boundary_work"))
        st = _nonneg_float(ep.get("strain_energy"))
        sl = _nonneg_float(ep.get("slip_energy"))
        dm = _nonneg_float(ep.get("damp_energy"))
        kn = _nonneg_float(ep.get("kinetic_energy"))
        denom = bw if bw > 0 else (st + sl + dm + kn)
        if _finite_num(denom) and denom > 0:
            phy["energy"] = {
                "boundary_work": bw, "strain": st, "slip": sl, "damp": dm, "kinetic": kn,
                "strain_pct": round(min(100.0, st / denom * 100.0), 1),
                "slip_pct": round(min(100.0, sl / denom * 100.0), 1),
                "damp_pct": round(min(100.0, dm / denom * 100.0), 1),
                "ek_eb_pct": round(kn / denom * 100.0, 4),
            }
    merged_rows, seen_lbls = [], set()
    for k, v in sd.items():
        if isinstance(v, list) and v and isinstance(v[0], dict):
            for item in v[:16]:
                if not isinstance(item, dict):
                    continue
                lbl = item.get("group_id") or item.get("branch_id") or item.get("case_id") or item.get("name") or item.get("label")
                if not lbl or str(lbl) in seen_lbls:
                    continue
                err = None
                for ek in ("bts_rel_err_pct", "bts_err_vs_exp_pct", "ucs_rel_err_pct", "ucs_err_vs_exp_pct", "dry_err_vs_exp_pct", "err_vs_exp_pct", "rel_err_pct", "error_pct", "err_pct"):
                    if _finite_num(item.get(ek)):
                        err = float(item[ek])
                        break
                actual = None
                for ak in ("peak_bts_mpa", "peak_stress_mpa", "ucs_mpa", "sim_mpa"):
                    if _finite_num(item.get(ak)):
                        actual = float(item[ak])
                        break
                target = None
                for tk in ("target_bts_mpa", "target_exp_bts_mpa", "target_mpa", "exp_mpa", "paper_pfc_bts_mpa"):
                    if _finite_num(item.get(tk)):
                        target = float(item[tk])
                        break
                if lbl and (err is not None or actual is not None):
                    raw_w = item.get("water_content_pct") if item.get("water_content_pct") is not None else item.get("sr_pct")
                    safe_w = round(float(raw_w), 3) if _finite_num(raw_w) else None
                    row = {
                        "label": str(lbl),
                        "water": safe_w,
                        "target": round(target, 3) if target is not None else None,
                        "actual": round(actual, 3) if actual is not None else None,
                        "err_pct": round(err, 2) if err is not None else None,
                        "err_pass": (abs(err) <= 2.0) if err is not None else None,
                    }
                    g_ct = _nonneg_int(item.get("crack_tension"))
                    g_cs = _nonneg_int(item.get("crack_shear"))
                    g_tot = max(_nonneg_int(item.get("crack_total")), g_ct + g_cs)
                    if g_tot > 0:
                        row["cracks"] = {
                            "total": g_tot, "tension": g_ct, "shear": g_cs,
                            "tension_pct": round(min(100.0, g_ct / g_tot * 100.0), 1),
                            "shear_pct": round(min(100.0, g_cs / g_tot * 100.0), 1),
                        }
                    ek_raw = item.get("max_ek_eeb_main_load_pct") if _finite_num(item.get("max_ek_eeb_main_load_pct")) else item.get("max_ek_eeb_full_pct")
                    if _finite_num(ek_raw) and ek_raw >= 0:
                        row["ek_eb_pct"] = round(float(ek_raw), 4)
                    qs_ok = item.get("quasistatic_ok") if isinstance(item.get("quasistatic_ok"), bool) else (item.get("wave_m1_quasi_static_ok") if isinstance(item.get("wave_m1_quasi_static_ok"), bool) else None)
                    if qs_ok is not None:
                        row["quasistatic_ok"] = qs_ok
                    if _finite_num(item.get("ae_aki_b")):
                        row["ae_aki_b"] = round(float(item["ae_aki_b"]), 2)
                    seen_lbls.add(str(lbl))
                    merged_rows.append(row)
                    if len(merged_rows) >= 16:
                        break
        if len(merged_rows) >= 16:
            break
    if merged_rows:
        phy["groups"] = merged_rows
    # Flat-key multi-condition fallback (e.g., V01_Yu2026_FVMDEM_UCS)
    if not phy["groups"]:
        def _safe_target(act, err):
            if err is None:
                return None
            denom = 1.0 + err / 100.0
            if not _finite_num(denom) or abs(denom) <= 1e-6:
                return None
            t_val = act / denom
            return round(t_val, 3) if _finite_num(t_val) else None
        flat_rows = []
        if _finite_num(sd.get("dry_ucs_mpa")):
            err = float(sd["dry_err_vs_exp_pct"]) if _finite_num(sd.get("dry_err_vs_exp_pct")) else None
            act = float(sd["dry_ucs_mpa"])
            flat_rows.append({"label": "Dry", "water": 0.0, "target": _safe_target(act, err), "actual": round(act, 3), "err_pct": round(err, 2) if err is not None else None, "err_pass": (abs(err) <= 2.0) if err is not None else None})
        for fk, fv in sd.items():
            if fk.endswith("_ucs_mpa") and fk != "dry_ucs_mpa" and _finite_num(fv):
                prefix = fk[:-8]
                err_v = sd.get(f"{prefix}_err_pct")
                err = float(err_v) if _finite_num(err_v) else None
                act = float(fv)
                flat_rows.append({"label": prefix, "water": None, "target": _safe_target(act, err), "actual": round(act, 3), "err_pct": round(err, 2) if err is not None else None})
        if flat_rows:
            phy["groups"] = flat_rows[:10]
    return phy

def _verifier_blocking_veto(d, cls_p):
    ver_p = d / "evidence" / "verifier-audit.md"
    if not ver_p.is_file():
        return False
    _neg_veto_re = re.compile(r"(?:(?:\\b(?:no|none|zero|without|0)\\b\\s+(?:active\\s+|new\\s+|open\\s+)?(?:blocking\\s+fail|blocking|fail))|(?:(?:未出现|未发现|无异常|未发生|零|没有)\\s*[^\\n]{0,12}?blocking\\s+fail))", re.IGNORECASE)
    _pass_tail_re = re.compile(r"(?:CLOSED\\s*[—–-]+\\s*FULL\\s+PIPELINE\\s+PASS|PASS\\s*[—–-]+\\s*CLEARED\\s+FOR\\s+CLOSEOUT|Full-Pipeline\\s+Audit\\*{0,2}\\s*[:：]\\s*\\*{0,2}\\s*PASS|Audit\\s+Status\\*{0,2}\\s*[:：]\\s*\\*{0,2}\\s*(?:CLOSED|PASS)|FINAL\\s+VERDICT\\*{0,2}\\s*[:：]\\s*\\*{0,2}\\s*PASS)", re.IGNORECASE)
    try:
        st_v = ver_p.stat()
        if cls_p.is_file() and st_v.st_mtime < cls_p.stat().st_mtime - 2.0:
            return False
        rn = min(st_v.st_size, 1048576)
        with ver_p.open("rb") as fh:
            txt = fh.read(rn).decode("utf-8", errors="replace")
        lines = txt.splitlines()
        _secs = re.split(r"(?m)^#{1,3}\\s+", txt)
        _tail_lines = _secs[-1].splitlines() if len(_secs) > 1 else (lines[-12:] if len(lines) > 12 else lines)
        if _pass_tail_re.search("\\n".join(_tail_lines)) and not any("BLOCKING FAIL" in _tl.upper() and not _neg_veto_re.search(_tl) for _tl in _tail_lines):
            return False
        for ln in lines:
            if "BLOCKING FAIL" in ln.upper() and not _neg_veto_re.search(ln):
                return True
    except Exception:
        return False
    return False

def _read_closeout_state(cls_p):
    if not cls_p.is_file():
        return False, False, None
    try:
        d = json.loads(cls_p.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(d, dict):
            return False, False, None
        acc = d.get("accepted")
        st = str(d.get("status") or d.get("verdict") or "").strip().lower()
        if acc is False or st in ("fail", "failed", "rejected", "blocked"):
            return False, True, d
        if acc is True or st in ("closed", "pass", "passed") or d.get("writeback_receipts") or d.get("write_back") or d.get("writeback"):
            return True, False, d
        # Legacy closeout without explicit accepted flag (keep backwards compatible unless explicitly rejected)
        return True, False, d
    except Exception:
        return False, False, None

cases = []
if root.is_dir():
    for d in root.iterdir():
        if not d.is_dir() or d.name.startswith(("_", ".")):
            continue
        mt = latest_mtime(d)
        pdir = d / "outputs" / "plots"
        plots_n = len([p for p in pdir.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg")]) if pdir.is_dir() else 0
        has_sum = (d / "outputs" / "results_summary.json").is_file()
        has_ver = (d / "evidence" / "verifier-audit.md").is_file()
        cls_p = d / "evidence" / "autoloop-closeout.json"
        has_cls, closeout_rejected, _ = _read_closeout_state(cls_p)
        closeout_vetoed = _verifier_blocking_veto(d, cls_p) or closeout_rejected
        is_locked = lock_scope.endswith("/" + d.name) or lock_scope == d.name
        stage = "running" if is_locked else ("blocked" if closeout_vetoed else ("closed" if has_cls else ("verified" if has_ver else ("summary" if has_sum else "draft"))))
        cases.append({
            "case_id": d.name,
            "mtime": mt,
            "updated": datetime.fromtimestamp(mt).strftime("%m-%d %H:%M"),
            "active_lock": is_locked,
            "stage": stage,
            "closeout_vetoed": closeout_vetoed,
            "closeout_rejected": closeout_rejected,
            "has_scripts": (d / "scripts").is_dir() and any((d / "scripts").iterdir()),
            "has_summary": has_sum,
            "has_verifier": has_ver,
            "has_closeout": has_cls and not closeout_vetoed,
            "plot_count": plots_n,
        })
cases.sort(key=lambda x: (not x["active_lock"], -x["mtime"]))
all_cases = cases
matched_wanted = next((c for c in all_cases if c["case_id"] == wanted), None) if wanted else None
cases = all_cases[:8]
if matched_wanted is not None and not any(c["case_id"] == wanted for c in cases):
    cases = cases[:7] + [matched_wanted]

sel_id = matched_wanted["case_id"] if matched_wanted is not None else (cases[0]["case_id"] if cases else "")
detail = None
if sel_id:
    cdir = root / sel_id
    sel_meta = next((c for c in cases if c["case_id"] == sel_id), {})
    summary_kv, physics, _scale_particles, _writeback_detected = [], None, 0, False
    _closeout_meta = {"accepted": None, "closeout_trace_id": "", "writeback_receipts": [], "prov_used": [], "prov_was_derived_from": []}
    sp = cdir / "outputs" / "results_summary.json"
    if sp.is_file():
        try:
            sd = json.loads(sp.read_text(encoding="utf-8", errors="replace"))
            if isinstance(sd, dict):
                physics = extract_physics(sd)
                for _pk in ("n_balls", "ball_count", "n_particles", "zone_count", "n_zones"):
                    if _finite_num(sd.get(_pk)):
                        _scale_particles = max(_scale_particles, int(float(sd[_pk])))
                for k, v in list(sd.items())[:24]:
                    if isinstance(v, (str, int, float, bool)):
                        summary_kv.append({"k": str(k), "v": str(v)[:140]})
        except Exception as e:
            summary_kv.append({"k": "parse_error", "v": str(e)[:100]})
    _cls_f = cdir / "evidence" / "autoloop-closeout.json"
    _cls_acc, _cls_rej, _clsd = _read_closeout_state(_cls_f)
    if isinstance(_clsd, dict):
        _rcpts = []
        for _rc in (_clsd.get("writeback_receipts") or [])[:24]:
            if not isinstance(_rc, dict):
                continue
            _rids = [str(x)[:64] for x in (_rc.get("record_ids") or [])[:8]] if isinstance(_rc.get("record_ids"), list) else []
            _rcpts.append({
                "module_id": str(_rc.get("module_id") or "")[:16],
                "substore": str(_rc.get("substore") or "")[:32],
                "target_pool": str(_rc.get("target_pool") or "")[:48],
                "status": str(_rc.get("status") or "")[:32],
                "tier": str(_rc.get("tier") or "")[:24],
                "record_id": str(_rc.get("record_id") or "")[:72],
                "record_ids": _rids,
                "sha256": str(_rc.get("sha256") or "")[:64],
                "fts_synced": _rc.get("fts_synced"),
                "skip_reason": str(_rc.get("skip_reason") or "")[:64] if _rc.get("skip_reason") else None,
            })
        _substantive_rcpts = [
            _r for _r in _rcpts
            if str(_r.get("status") or "").strip().upper()
            and not any(tok in str(_r.get("status") or "").strip().upper() for tok in ("SKIP", "ERROR", "FAIL", "REJECT", "DRY_RUN", "NOOP"))
            and str(_r.get("substore") or "").strip().lower() not in ("none", "isolated_test", "ephemeral_smoke_blocked")
        ]
        if (
            _clsd.get("write_back") is True
            or _clsd.get("writeback") is True
            or _clsd.get("parity_writeback") is True
            or len(_substantive_rcpts) > 0
        ):
            _writeback_detected = True
        _closeout_meta = {
            "accepted": _clsd.get("accepted"),
            "rejected": _cls_rej,
            "closeout_trace_id": str(_clsd.get("closeout_trace_id") or "")[:64],
            "writeback_receipts": _rcpts,
            "prov_used": [str(x)[:72] for x in (_clsd.get("prov_used") or [])[:48]] if isinstance(_clsd.get("prov_used"), list) else [],
            "prov_was_derived_from": [str(x)[:72] for x in (_clsd.get("prov_was_derived_from") or [])[:48]] if isinstance(_clsd.get("prov_was_derived_from"), list) else [],
        }

    logs, seen_logs = [], set()
    log_source = "case"
    for pat in ("outputs/sim/trials*/**/*.log", "outputs/**/*.log", "logs/**/*.log", "*.log"):
        for lp in cdir.glob(pat):
            try:
                if lp.is_file():
                    rp = str(lp.resolve())
                    if rp not in seen_logs:
                        seen_logs.add(rp)
                        logs.append((lp.stat().st_mtime, lp, lp.relative_to(cdir).as_posix()))
            except OSError:
                continue
    if not logs:
        _v2_jids = []
        _v2m_p = cdir / "outputs" / "v2_manifest.json"
        if _v2m_p.is_file():
            try:
                _v2md = json.loads(_v2m_p.read_text(encoding="utf-8", errors="replace"))
                for _rn in (_v2md.get("runs") or []) if isinstance(_v2md, dict) else []:
                    if isinstance(_rn, dict) and _rn.get("job_id"):
                        _v2_jids.append(str(_rn["job_id"]))
            except Exception:
                pass
        _v2_db_p = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\v2-workflow.sqlite3")
        if _v2_db_p.is_file():
            _con_j = None
            try:
                _con_j, _ = _open_v2_db_ro(_v2_db_p)
                if _con_j is not None:
                    for (_jid_row,) in _con_j.execute("SELECT job_id FROM jobs WHERE case_id = ? ORDER BY updated_at DESC LIMIT 8", (sel_id,)).fetchall():
                        if _jid_row and str(_jid_row) not in _v2_jids:
                            _v2_jids.append(str(_jid_row))
            except Exception:
                pass
            finally:
                if _con_j is not None:
                    try:
                        _con_j.close()
                    except Exception:
                        pass
        _v2_jobs_root = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\jobs")
        for _jid in _v2_jids[:8]:
            _jd = _v2_jobs_root / str(_jid)
            if not _jd.is_dir():
                continue
            for lp in _jd.glob("*.log"):
                try:
                    if lp.is_file():
                        rp = str(lp.resolve())
                        if rp not in seen_logs:
                            seen_logs.add(rp)
                            _pri_mt = lp.stat().st_mtime + (1e9 if "boot" not in lp.name.lower() else 0.0)
                            logs.append((_pri_mt, lp, f"v2/{str(_jid)[:8]}/{lp.name}"))
                except OSError:
                    continue
        if logs:
            log_source = "v2_job"
    log_name, log_lines, err_count, locked_log = "", [], 0, None
    if logs:
        logs.sort(key=lambda x: -x[0])
        for _mt, lp, rel_l in logs:
            try:
                fsize = lp.stat().st_size
                read_n = min(fsize, 65536)
                with lp.open("rb") as fh:
                    if fsize > read_n:
                        fh.seek(fsize - read_n)
                    chunk = fh.read(read_n).decode("utf-8", errors="replace")
                raw_lines = chunk.splitlines()
                if fsize > read_n and raw_lines:
                    raw_lines = raw_lines[1:]
                log_name = rel_l
                tail_lines = raw_lines[-35:]
                start_no = max(1, len(raw_lines) - len(tail_lines) + 1)
                for idx, ln in enumerate(tail_lines, start_no):
                    is_err = any(tok in ln for tok in ("*** ", "Traceback", "Error:", "Exception:", "FAILED"))
                    if is_err:
                        err_count += 1
                    log_lines.append({"n": idx, "t": ln[:180], "err": is_err})
                break
            except PermissionError:
                if locked_log is None:
                    try:
                        st_l = lp.stat()
                        locked_log = {
                            "name": rel_l,
                            "kb": round(st_l.st_size / 1024.0, 1),
                            "updated": datetime.fromtimestamp(st_l.st_mtime).strftime("%H:%M:%S"),
                        }
                    except Exception:
                        locked_log = {"name": rel_l, "kb": 0.0, "updated": ""}
                continue
            except Exception:
                continue

    plots = []
    plot_pairs = []
    pdir = cdir / "outputs" / "plots"
    if pdir.is_dir():
        try:
            from PIL import Image as _PilImg
        except Exception:
            _PilImg = None
        imgs = sorted(
            [p for p in pdir.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg")],
            key=lambda p: -p.stat().st_mtime,
        )
        for p in imgs[:64]:
            st_p = p.stat()
            w, h = 0, 0
            if _PilImg is not None:
                try:
                    with _PilImg.open(p) as im:
                        w, h = int(im.size[0]), int(im.size[1])
                except Exception:
                    pass
            role = "ref" if p.name.lower().startswith("ref") else "sim"
            plots.append({
                "name": p.name,
                "kb": round(st_p.st_size / 1024.0, 1),
                "ver": f"{st_p.st_mtime_ns}:{st_p.st_size}",
                "updated": datetime.fromtimestamp(st_p.st_mtime).strftime("%m-%d %H:%M"),
                "win_path": str(p),
                "role": role,
                "w": w,
                "h": h,
            })
        # Auto-pair paper reference plots (ref_*figN) with simulation plots (*figN*)
        import re as _re_pair
        _fig_re = _re_pair.compile(r"fig(\\d+[a-z]?)", _re_pair.IGNORECASE)
        ref_by_fig = {}
        for pl in plots:
            if pl["role"] == "ref":
                m = _fig_re.search(pl["name"])
                if m:
                    ref_by_fig.setdefault(m.group(1).lower(), []).append(pl)
        seen_pairs = set()
        for pl in plots:
            if pl["role"] != "sim":
                continue
            m = _fig_re.search(pl["name"])
            if not m:
                continue
            fk = m.group(1).lower()
            refs_for_fig = ref_by_fig.get(fk)
            if not refs_for_fig:
                continue
            rp = refs_for_fig[0]
            pk = (rp["name"], pl["name"])
            if pk in seen_pairs:
                continue
            seen_pairs.add(pk)
            r_ar = (rp["w"] / rp["h"]) if (rp["w"] > 0 and rp["h"] > 0) else 0.0
            s_ar = (pl["w"] / pl["h"]) if (pl["w"] > 0 and pl["h"] > 0) else 0.0
            ar_diff = round(abs(r_ar - s_ar) / max(r_ar, 0.001) * 100.0, 1) if (r_ar > 0 and s_ar > 0) else None
            plot_pairs.append({
                "fig": f"Fig.{m.group(1)}",
                "ref": rp["name"],
                "sim": pl["name"],
                "same_size": bool(rp["w"] > 0 and rp["w"] == pl["w"] and rp["h"] == pl["h"]),
                "ar_diff_pct": ar_diff,
            })
            if len(plot_pairs) >= 16:
                break

    # Single-pass prioritized walk (depth <= 6) shared by pre_run and M2 asset-lineage
    _prio_files = []
    _other_files = []
    _files_truncated = False
    _skip_dirs = {"_backup", ".git", "__pycache__", "node_modules"}
    try:
        for _cur_root, _dirnames, _filenames in os.walk(cdir):
            _rel_dir = Path(_cur_root).relative_to(cdir)
            _depth = len(_rel_dir.parts)
            _dirnames[:] = [dn for dn in _dirnames if not dn.startswith(".") and dn.lower() not in _skip_dirs] if _depth < 5 else []
            for _fn in _filenames:
                if _fn.startswith(".") or _fn.endswith(".tmp"):
                    continue
                _fp = Path(_cur_root) / _fn
                try:
                    _st_lf = _fp.stat()
                except OSError:
                    continue
                _rel_s = (_rel_dir / _fn).as_posix() if _depth > 0 else _fn
                _rec = {
                    "path": _rel_s,
                    "mtime_ms": int(_st_lf.st_mtime * 1000),
                    "kb": round(_st_lf.st_size / 1024.0, 1),
                    "_mt": _st_lf.st_mtime,
                    "_sz": _st_lf.st_size,
                }
                _low_s = _rel_s.lower()
                _is_prio = (
                    _depth == 0
                    or _low_s == "ro-crate-metadata.json"
                    or _low_s.startswith("evidence/")
                    or _low_s.startswith("scripts/")
                    or _low_s.startswith("outputs/theory/")
                    or _low_s.startswith("outputs/code/")
                    or _low_s.startswith("outputs/monitor/")
                    or _low_s.startswith("outputs/plots/")
                    or _low_s.startswith("outputs/plots_")
                    or _low_s.startswith("outputs/paper_extract")
                    or _low_s == "outputs/plot_plan.json"
                    or _low_s == "outputs/results_summary.json"
                )
                if _is_prio:
                    if len(_prio_files) < 420:
                        _prio_files.append(_rec)
                    else:
                        _files_truncated = True
                else:
                    _other_files.append(_rec)
    except Exception:
        pass
    if len(_other_files) > 320:
        _other_files.sort(key=lambda x: -x["_mt"])
        _other_files = _other_files[:320]
        _files_truncated = True
    _all_walk_files = _prio_files + _other_files

    detail = {
        "case_id": sel_id,
        "win_dir": str(cdir),
        "scale_particles": _scale_particles,
        "pipeline": {
            "scripts": bool(sel_meta.get("has_scripts")),
            "logs": bool(log_name or locked_log),
            "summary": bool(sel_meta.get("has_summary")),
            "verifier": bool(sel_meta.get("has_verifier")),
            "closeout": bool(sel_meta.get("has_closeout")) and not bool(sel_meta.get("closeout_vetoed")),
        },
        "closeout_vetoed": bool(sel_meta.get("closeout_vetoed")),
        "physics": physics,
        "summary_kv": summary_kv,
        "log_name": log_name,
        "log_source": log_source,
        "locked_log": locked_log,
        "log_lines": log_lines,
        "err_count": err_count,
        "plots": plots,
        "plot_pairs": plot_pairs,
    }
    if not log_lines and locked_log is None:
        _pr_lines, _pr_upd, _pr_kb, _pr_vver = [], "", 0.0, ""
        _va_p = cdir / "evidence" / "verifier-audit.md"
        if _va_p.is_file():
            try:
                _st_va = _va_p.stat()
                _pr_kb = round(_st_va.st_size / 1024.0, 1)
                _pr_upd = datetime.fromtimestamp(_st_va.st_mtime).strftime("%H:%M:%S")
                _pr_vver = f"{_st_va.st_mtime_ns}:{_st_va.st_size}"
                _rn = min(_st_va.st_size, 16384)
                with _va_p.open("rb") as _fh:
                    if _st_va.st_size > _rn:
                        _fh.seek(_st_va.st_size - _rn)
                    _chk = _fh.read(_rn).decode("utf-8", errors="replace")
                _vrows = [ln.strip()[:160] for ln in _chk.splitlines() if ln.strip()]
                _pr_lines = _vrows[-24:]
            except Exception:
                pass
        _rec_files = []
        _now_pr = time.time()
        _cands_pr = sorted(_all_walk_files, key=lambda x: -x["_mt"])[:8]
        for _rf in _cands_pr:
            _rec_files.append({
                "name": _rf["path"],
                "kb": _rf["kb"],
                "updated": datetime.fromtimestamp(_rf["_mt"]).strftime("%H:%M:%S"),
                "age_s": int(max(0.0, _now_pr - _rf["_mt"])),
            })
        if _pr_lines or _rec_files:
            _fver = ",".join(f"{rf['name']}:{rf['kb']}:{rf['updated']}" for rf in _rec_files[:4])
            detail["pre_run"] = {
                "verifier_lines": _pr_lines,
                "verifier_updated": _pr_upd,
                "verifier_kb": _pr_kb,
                "recent_files": _rec_files,
                "ver": f"{_pr_vver}|{_fver}",
            }

v2_jobs = []
v2_jobs_err = ""
v2_db = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\v2-workflow.sqlite3")
if v2_db.is_file():
    _con = None
    try:
        import sqlite3 as _sq
        _con, _v2_err = _open_v2_db_ro(v2_db)
        if _v2_err and _v2_err != "missing":
            v2_jobs_err = _v2_err
        if _con is not None:
            _con.row_factory = _sq.Row
            _today = datetime.now().strftime("%m-%d")
            _now_s = time.time()
            _jcols = {r[1] for r in _con.execute("PRAGMA table_info(jobs)")}
            _sel = ["job_id", "idempotency_key", "product", "driver", "operation", "status", "worker_pid", "exit_code", "output_cas_sha", "error_json", "created_at", "updated_at"]
            for _opt_c in ("trace_id", "threads_assigned", "case_id"):
                if _opt_c in _jcols:
                    _sel.append(_opt_c)
            _seen_jids = set()
            _raw_rows = list(_con.execute(
                f"SELECT {', '.join(_sel)} "
                "FROM jobs ORDER BY (status = 'RUNNING') DESC, created_at DESC LIMIT 24"
            ))
            for _r in _raw_rows:
                _seen_jids.add(str(_r["job_id"]))
            if sel_id:
                _short_tok = sel_id.split("_")[0]
                _like_full = f"%{sel_id}%"
                _like_short = f"%{(_short_tok + '-').lower()}%" if len(_short_tok) >= 2 else _like_full
                if "case_id" in _jcols:
                    _extra_q = (
                        f"SELECT {', '.join(_sel)} FROM jobs "
                        "WHERE case_id = ? OR LOWER(COALESCE(idempotency_key,'')) LIKE LOWER(?) OR LOWER(COALESCE(idempotency_key,'')) LIKE ? "
                        "ORDER BY (status = 'RUNNING') DESC, created_at DESC LIMIT 12"
                    )
                    _extra_args = (sel_id, _like_full, _like_short)
                else:
                    _extra_q = (
                        f"SELECT {', '.join(_sel)} FROM jobs "
                        "WHERE LOWER(COALESCE(idempotency_key,'')) LIKE LOWER(?) OR LOWER(COALESCE(idempotency_key,'')) LIKE ? "
                        "ORDER BY (status = 'RUNNING') DESC, created_at DESC LIMIT 12"
                    )
                    _extra_args = (_like_full, _like_short)
                for _r in _con.execute(_extra_q, _extra_args):
                    if str(_r["job_id"]) not in _seen_jids:
                        _seen_jids.add(str(_r["job_id"]))
                        _raw_rows.append(_r)
            for _r in _raw_rows:
                _d = dict(_r)
                _d.setdefault("trace_id", "")
                _d.setdefault("threads_assigned", None)
                _d.setdefault("case_id", "")
                _ik = str(_d.get("idempotency_key") or "").strip()
                _jc = str(_d.get("case_id") or "").strip()
                _tok_low = f"{_ik} {_jc}".lower()
                _is_test = any(tok in _tok_low for tok in ("e2e", "smoke", "cmp_", "cmp-", "dryrun", "dry-run", "probe", "selftest", "test-", "test_"))
                _d["idempotency_key"] = _ik
                _d["is_formal"] = bool(_ik or _jc) and not _is_test
                _ts_v = _d.get("created_at") or _d.get("updated_at")
                if isinstance(_ts_v, (int, float)) and _ts_v > 0:
                    try:
                        _ts_s = float(_ts_v) / 1000.0 if _ts_v > 1e11 else float(_ts_v)
                        _dt = datetime.fromtimestamp(_ts_s)
                        _d["ts"] = _dt.strftime("%H:%M") if _dt.strftime("%m-%d") == _today else _dt.strftime("%m-%d %H:%M")
                        _d["elapsed_min"] = round(max(0.0, (_now_s - _ts_s) / 60.0), 1)
                    except (OSError, OverflowError, ValueError):
                        _d["ts"] = ""
                        _d["elapsed_min"] = None
                else:
                    _d["ts"] = ""
                    _d["elapsed_min"] = None
                _eh = ""
                _ej = _d.pop("error_json", None)
                if _ej:
                    try:
                        _ep = json.loads(_ej) if isinstance(_ej, str) else _ej
                        if isinstance(_ep, dict):
                            _eh = str(_ep.get("message") or _ep.get("error") or _ep.get("code") or _ej)[:140]
                        else:
                            _eh = str(_ep)[:140]
                    except Exception:
                        _eh = str(_ej)[:140]
                _d["err_hint"] = _eh
                v2_jobs.append(_d)
    except Exception as _ve:
        v2_jobs_err = str(_ve)[:140]
    finally:
        if _con is not None:
            try:
                _con.close()
            except Exception:
                pass

# Build universal multi-group human-readable live progress (links v2_jobs + trace_*.log + live_*.log)
if detail is not None:
    import re as _re_tr
    cdir_live = root / sel_id
    sel_low = sel_id.lower()
    sel_parts = [p for p in sel_low.split("_") if p]
    sel_pair = f"{sel_parts[0]}_{sel_parts[1]}" if len(sel_parts) >= 2 else sel_low
    is_case_locked = bool(sel_meta.get("active_lock"))

    manifest_job_ids = set()
    manifest_trace_ids = set()
    _mf_p = cdir_live / "outputs" / "v2_manifest.json"
    if _mf_p.is_file():
        try:
            _mf_doc = json.loads(_mf_p.read_text(encoding="utf-8", errors="replace"))
            for _mr in (_mf_doc.get("runs") or []):
                if isinstance(_mr, dict):
                    if _mr.get("job_id"):
                        manifest_job_ids.add(str(_mr["job_id"]))
                    if _mr.get("trace_id"):
                        manifest_trace_ids.add(str(_mr["trace_id"]))
        except Exception:
            pass

    def _job_matches_case(j):
        jc = str(j.get("case_id") or "").strip()
        if jc:
            return jc == sel_id
        if str(j.get("trace_id") or "") in manifest_trace_ids and j.get("trace_id"):
            return True
        if str(j.get("job_id") or "") in manifest_job_ids:
            return True
        if not j.get("is_formal"):
            return False
        ik_low = str(j.get("idempotency_key") or "").lower()
        if not ik_low:
            return False
        if ("compare" in ik_low) != ("compare" in sel_low):
            return False
        return bool(_re_tr.search(rf"(?<![a-z0-9_]){_re_tr.escape(sel_low)}(?![a-z0-9_])", ik_low))

    case_v2_jobs = [j for j in v2_jobs if _job_matches_case(j)]
    running_case_jobs = [j for j in case_v2_jobs if str(j.get("status") or "").upper() == "RUNNING"]

    def _parse_trace_human(lines, grp_name, matched_job, live_kb, trace_age_min):
        blob = "\\n".join(lines)
        stage_idx = 0
        if _re_tr.search(r"\\b(1_disc_ready|1_clean|1_done|1_assign_minerals)\\b", blob):
            stage_idx = max(stage_idx, 1)
        if _re_tr.search(r"\\b(2_bonded|2_contacts_done|3_contacts_done|2_energy_track)\\b", blob):
            stage_idx = max(stage_idx, 2)
        if _re_tr.search(r"\\b(2b_sla_probe|2b_track_done)\\b", blob):
            stage_idx = max(stage_idx, 3)
        if _re_tr.search(r"\\b(3_solve_done|4_ucs_solve_done)\\b", blob):
            stage_idx = max(stage_idx, 4)
        if _re_tr.search(r"\\b(4_meta_written|5_meta_written)\\b", blob):
            stage_idx = 5

        def _mnum(pat):
            m = _re_tr.search(pat, blob)
            return m.group(1) if m else None

        n_balls = _mnum(r"n_balls=(\\d+)")
        orphans = _mnum(r"orphans_(?:mid|pre)=(\\d+)")
        n_bonds = _mnum(r"n_(?:bonded|bb)=(\\d+)")
        sec_cyc = _mnum(r"sec_per_cycle=([0-9.eE+-]+)") or _mnum(r"s_per_cycle=([0-9.eE+-]+)")
        solve_sec = _mnum(r"solve_sec=([0-9.]+)")
        peak_val = _mnum(r"peak_(?:bts|ucs)=([0-9.]+)")
        cracks_n = _mnum(r"cracks=(\\d+)")

        jst = str((matched_job or {}).get("status") or "").upper()
        is_failed = jst in ("FAILED", "CANCELLED")
        is_explicit_running = jst == "RUNNING"
        is_done = (not is_failed) and ((jst == "SUCCEEDED") or (not is_explicit_running and not jst and stage_idx >= 5))
        is_running = is_explicit_running or (not jst and is_case_locked and not is_done and trace_age_min <= 45.0)
        if is_failed:
            status = "failed"
            _lbl_f = "已取消" if jst == "CANCELLED" else "运行失败"
            _err_hint = (matched_job or {}).get("err_hint") or ("rc=" + str((matched_job or {}).get("exit_code")))
            action_zh = f"{_lbl_f}（{_err_hint}）"
        elif is_running:
            status = "running"
            if stage_idx >= 5:
                stage_idx = 3
            if stage_idx >= 3 or _re_tr.search(r"solve_start", blob):
                action_zh = "正在主循环加载求解中…"
            elif stage_idx == 2:
                action_zh = "颗粒粘结胶结完成，准备加载求解…"
            elif stage_idx == 1:
                action_zh = "试样建样完成，正在生成粘结接触…"
            else:
                action_zh = "正在初始化建样…"
        elif is_done:
            status = "done"
            stage_idx = 5
            _peak_s = f" · 峰值 {peak_val} MPa" if peak_val else ""
            _crack_s = f" · 裂纹 {int(cracks_n):,}" if cracks_n else ""
            action_zh = f"已完成落盘{_peak_s}{_crack_s}"
        else:
            status = "stopped"
            action_zh = "已停止（未检测到活跃求解进程）"

        parts = []
        if n_balls:
            parts.append(f"{int(n_balls):,} 颗粒" + (f" ({orphans}孤立)" if orphans is not None else ""))
        if n_bonds:
            parts.append(f"{int(n_bonds):,} 粘结键")
        if sec_cyc:
            try:
                parts.append(f"步速 {float(sec_cyc)*1000.0:.1f} ms/步")
            except Exception:
                pass
        if solve_sec:
            try:
                parts.append(f"求解 {float(solve_sec)/60.0:.1f} 分钟")
            except Exception:
                pass
        if live_kb is not None:
            parts.append(f"日志 {live_kb} KB")

        elapsed_m = (matched_job or {}).get("elapsed_min")
        if elapsed_m is None and is_running:
            elapsed_m = trace_age_min
        return {
            "group": grp_name,
            "status": status,
            "stage_idx": stage_idx,
            "action_zh": action_zh,
            "metrics_zh": " · ".join(parts) if parts else "等待里程碑输出",
            "elapsed_min": elapsed_m,
            "worker_pid": (matched_job or {}).get("worker_pid"),
            "job_id": (matched_job or {}).get("job_id") or "",
            "live_kb": live_kb,
        }

    live_groups = []
    # Show live_groups when case is actively running/locked OR has running v2 jobs OR lacks results_summary.json
    if is_case_locked or running_case_jobs or not detail["pipeline"]["summary"]:
        trace_files = []
        sim_dir = cdir_live / "outputs" / "sim"
        if sim_dir.is_dir():
            for tp in sim_dir.rglob("trace_*.log"):
                try:
                    if tp.is_file() and "smoke" not in tp.name.lower():
                        trace_files.append((tp.stat().st_mtime, tp))
                except OSError:
                    continue
        trace_files.sort(key=lambda x: -x[0])
        live_map = {}
        if sim_dir.is_dir():
            for lp in sim_dir.rglob("live_*.log"):
                try:
                    if lp.is_file():
                        gkey = lp.stem[5:].lower()
                        live_map[gkey] = round(lp.stat().st_size / 1024.0, 1)
                except OSError:
                    continue
        used_job_ids = set()
        def _grp_tok_match(tok, hay):
            if not tok or not hay:
                return False
            return bool(_re_tr.search(r"(?:^|[^a-z0-9])" + _re_tr.escape(tok) + r"(?:$|[^a-z0-9])", hay))

        for t_mt, tp in trace_files[:6]:
            gname = tp.stem[6:] if tp.stem.startswith("trace_") else tp.stem
            g_low = gname.lower()
            m_job = next(
                (j for j in running_case_jobs if j.get("job_id") not in used_job_ids and _grp_tok_match(g_low, str(j.get("idempotency_key") or "").lower())),
                None,
            ) or next(
                (j for j in case_v2_jobs if j.get("job_id") not in used_job_ids and _grp_tok_match(g_low, str(j.get("idempotency_key") or "").lower())),
                None,
            )
            if m_job:
                used_job_ids.add(m_job.get("job_id"))
            try:
                t_lines = tp.read_text(encoding="utf-8", errors="replace").splitlines()[-64:]
            except Exception:
                t_lines = []
            t_age = round(max(0.0, (time.time() - t_mt) / 60.0), 1)
            live_groups.append(_parse_trace_human(t_lines, gname, m_job, live_map.get(g_low), t_age))
        # Also include any running v2_jobs for this case that don't emit trace_*.log (e.g., FLAC3D / 3DEC / coupled)
        for j in running_case_jobs:
            if j.get("job_id") in used_job_ids:
                continue
            ik = str(j.get("idempotency_key") or j.get("job_id") or "")
            live_groups.append({
                "group": ik[-22:] if len(ik) > 22 else ik,
                "status": "running",
                "stage_idx": 3,
                "action_zh": f"正在运行 {j.get('product', '')} {j.get('operation', 'solve')}（无 trace 阶段探针）",
                "metrics_zh": f"进程 PID {j.get('worker_pid') or '?'} · 启动于 {j.get('ts') or ''}",
                "elapsed_min": j.get("elapsed_min"),
                "worker_pid": j.get("worker_pid"),
                "job_id": j.get("job_id") or "",
                "live_kb": None,
            })
        live_groups.sort(key=lambda g: (0 if g["status"] == "running" else (1 if g["status"] == "failed" else 2), g["group"]))
    detail["live_groups"] = live_groups

    # Compact timing_rollup (Summary Rollup + thread-normalized P50 ETA, < 2 KiB)
    _EFF_PHASES = {"specimen_gen", "bonding_gate", "precond", "loading_solve"}
    _tl_p = cdir_live / "evidence" / "timing-ledger.jsonl"
    _phase_ms = {}
    _phase_ms = {}
    _intervals_ms = []
    _trace_ids = []
    _span_cnt = 0
    _norm_core_s = 0.0
    _case_threads = None
    _mod_span_ms = {}
    _mod_span_ok = {}
    _mod_span_fail = {}
    _mod_norm_map = {
        "m1": "prompt", "prompt": "prompt", "prompts": "prompt",
        "m2": "theory", "theory": "theory",
        "m3": "code", "code": "code", "verify": "code",
        "m4": "monitor", "monitor": "monitor", "solve": "monitor", "d1": "monitor",
        "m5": "plot", "plot": "plot", "render": "plot",
        "m6": "history", "history": "history", "rsi": "history",
        "m7": "post_processing", "post_processing": "post_processing", "closeout": "post_processing",
    }
    _phase_mod_map = {
        "specimen_gen": "monitor", "bonding_gate": "monitor", "precond": "monitor",
        "loading_solve": "monitor", "post_extract": "monitor", "open_gui": "monitor", "close_gui": "monitor",
        "plotting_render": "plot", "calibrate": "code", "closeout_audit": "post_processing",
    }
    for _cj in case_v2_jobs:
        if _cj.get("trace_id") and _cj["trace_id"] not in _trace_ids:
            _trace_ids.append(str(_cj["trace_id"]))
        _cth = _cj.get("threads_assigned")
        if _case_threads is None and _finite_num(_cth) and int(_cth) > 0:
            _case_threads = int(_cth)
    for _mt in manifest_trace_ids:
        if _mt not in _trace_ids:
            _trace_ids.append(_mt)
    if _tl_p.is_file():
        try:
            _tl_lines = _tl_p.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            _tl_lines = []
        for _ln in _tl_lines:
            if not _ln.strip():
                continue
            try:
                _sp = json.loads(_ln)
                if not isinstance(_sp, dict):
                    continue
                _ph = str(_sp.get("phase") or "other")
                _dm_raw = _sp.get("duration_ms")
                if not _finite_num(_dm_raw) or float(_dm_raw) < 0:
                    continue
                _dm = float(_dm_raw)
                _th_raw = _sp.get("threads")
                _th = int(_th_raw) if _finite_num(_th_raw) and int(_th_raw) > 0 else (_case_threads or 1)
                _sp_mod = _mod_norm_map.get(str(_sp.get("geolab_module") or _sp.get("module_stage") or "").strip().lower()) or _phase_mod_map.get(_ph, "")
                _sp_end_ms = 0
                if _finite_num(_sp.get("end_epoch_ms")) and float(_sp["end_epoch_ms"]) > 0:
                    _sp_end_ms = int(float(_sp["end_epoch_ms"]))
                elif _sp.get("ended_at"):
                    try:
                        _sp_end_ms = int(datetime.fromisoformat(str(_sp["ended_at"]).replace("Z", "+00:00")).timestamp() * 1000)
                    except Exception:
                        _sp_end_ms = 0
                _sp_start_ms = 0
                if _finite_num(_sp.get("start_epoch_ms")) and float(_sp["start_epoch_ms"]) > 0:
                    _sp_start_ms = int(float(_sp["start_epoch_ms"]))
                elif _sp_end_ms > 0 and _dm > 0:
                    _sp_start_ms = max(0, int(_sp_end_ms - _dm))
                if _sp_start_ms > 0 and _sp_end_ms > _sp_start_ms:
                    _intervals_ms.append((_sp_start_ms, _sp_end_ms))
                _sp_status_low = str(_sp.get("status") or "ok").strip().lower()
                _sp_is_fail = _sp_status_low in ("fail", "failed", "error", "crashed", "timeout", "aborted")
                if _sp_mod:
                    if _sp_is_fail:
                        _mod_span_fail[_sp_mod] = _mod_span_fail.get(_sp_mod, 0) + 1
                    else:
                        _mod_span_ok[_sp_mod] = _mod_span_ok.get(_sp_mod, 0) + 1
                        if _sp_end_ms > _mod_span_ms.get(_sp_mod, 0):
                            _mod_span_ms[_sp_mod] = _sp_end_ms
            except Exception:
                continue
            _span_cnt += 1
            _phase_ms[_ph] = _phase_ms.get(_ph, 0.0) + _dm
            _norm_core_s += (_dm / 1000.0) * max(1, _th)
            if _sp.get("trace_id") and _sp["trace_id"] not in _trace_ids:
                _trace_ids.append(str(_sp["trace_id"]))
    _tot_ms = sum(_phase_ms.values())
    _union_ms = 0
    if _intervals_ms:
        _intervals_ms.sort(key=lambda iv: (iv[0], iv[1]))
        _cur_s, _cur_e = _intervals_ms[0]
        for _ns, _ne in _intervals_ms[1:]:
            if _ns <= _cur_e:
                if _ne > _cur_e:
                    _cur_e = _ne
            else:
                _union_ms += (_cur_e - _cur_s)
                _cur_s, _cur_e = _ns, _ne
        _union_ms += (_cur_e - _cur_s)
    else:
        _union_ms = int(_tot_ms)
    _eff_ms = sum(v for k, v in _phase_ms.items() if k in _EFF_PHASES)
    _eff_pct = round(100.0 * _eff_ms / _tot_ms, 1) if _tot_ms > 0 else None
    _phase_bars = [
        {"phase": k, "sec": round(v / 1000.0, 1), "pct": round(100.0 * v / _tot_ms, 1) if _tot_ms > 0 else 0.0}
        for k, v in sorted(_phase_ms.items(), key=lambda x: -x[1])[:5]
    ]
    # Thread-normalized P50 ETA from global timing-runs-index.jsonl
    _eta_p50_sec = None
    _idx_p = Path(r"D:\\CodexSidecars\\itasca-mcp\\local-overlay\\knowledge\\records\\timing-runs-index.jsonl")
    if _idx_p.is_file():
        try:
            _idx_lines = _idx_p.read_text(encoding="utf-8", errors="replace").splitlines()[-300:]
        except Exception:
            _idx_lines = []
        _durs = []
        for _ln in _idx_lines:
            if not _ln.strip():
                continue
            try:
                _ir = json.loads(_ln)
                if not isinstance(_ir, dict):
                    continue
                if _finite_num(_ir.get("duration_ms")) and float(_ir["duration_ms"]) > 1000:
                    _s = float(_ir["duration_ms"]) / 1000.0
                    _ith_raw = _ir.get("threads")
                    _ith = int(_ith_raw) if _finite_num(_ith_raw) and int(_ith_raw) > 0 else 0
                    if _case_threads and _ith > 0 and _ith != _case_threads:
                        _s = _s * (_ith / float(_case_threads))
                    _durs.append(_s)
            except Exception:
                continue
        if _durs:
            _durs.sort()
            _eta_p50_sec = round(_durs[len(_durs) // 2], 1)
    detail["timing_rollup"] = {
        "span_count": _span_cnt,
        "total_sec": round(_tot_ms / 1000.0, 1),
        "wall_union_sec": round(_union_ms / 1000.0, 1),
        "effective_solve_pct": _eff_pct,
        "normalized_core_sec": round(_norm_core_s, 1),
        "threads": _case_threads,
        "eta_p50_sec": _eta_p50_sec,
        "phase_bars": _phase_bars,
        "trace_ids": _trace_ids[:6],
    }

    # M2 Asset-Lineage facts (single-pass file mtime + per-module span times + unrecovered failed jobs)
    _lin_files = [{"path": _wf["path"], "mtime_ms": _wf["mtime_ms"], "kb": _wf["kb"]} for _wf in _all_walk_files]
    _va_blocking = bool(sel_meta.get("closeout_vetoed"))
    def _job_ts_val(jb):
        for _tk in ("finished_at", "updated_at", "created_at"):
            _tv = jb.get(_tk)
            if isinstance(_tv, (int, float)) and _tv > 0:
                return float(_tv) / 1000.0 if _tv > 1e11 else float(_tv)
        return 0.0
    _ok_ts_vals = [_job_ts_val(_oj) for _oj in case_v2_jobs if str(_oj.get("status") or "").upper() == "SUCCEEDED"]
    _last_ok_ts = max(_ok_ts_vals) if _ok_ts_vals else 0.0
    _failed_jobs = sum(1 for _fj in case_v2_jobs if str(_fj.get("status") or "").upper() in ("FAILED", "CRASHED"))
    _unrecovered_failed = sum(1 for _fj in case_v2_jobs if str(_fj.get("status") or "").upper() in ("FAILED", "CRASHED") and (_last_ok_ts <= 0.0 or _job_ts_val(_fj) >= _last_ok_ts))
    _rsi_case_events = []
    _evo_p = Path(r"D:\\CodexSidecars\\itasca-geolab\\src\\itasca_geolab\\evolution_ledger.jsonl")
    if _evo_p.is_file():
        try:
            for _eln in _evo_p.read_text(encoding="utf-8", errors="replace").splitlines()[-80:]:
                if not _eln.strip():
                    continue
                _ed = json.loads(_eln)
                if not isinstance(_ed, dict):
                    continue
                _ecid = str(_ed.get("case_id") or "").lower()
                if sel_low in _ecid or (sel_parts and len(sel_parts[0]) >= 3 and _re_tr.search(rf"(?:^|[^a-z0-9]){_re_tr.escape(sel_parts[0])}(?:[^a-z0-9]|$)", _ecid)):
                    _eat = 0
                    if _finite_num(_ed.get("ts_ms")):
                        _eat = int(float(_ed["ts_ms"]))
                    elif _ed.get("timestamp"):
                        try:
                            _eat = int(datetime.fromisoformat(str(_ed["timestamp"]).replace("Z", "+00:00")).timestamp() * 1000)
                        except Exception:
                            _eat = 0
                    _rsi_case_events.append({
                        "kind": str(_ed.get("status") or _ed.get("action") or "rsi")[:24],
                        "summary": str(_ed.get("rule_id") or _ed.get("signature") or "rsi_event")[:60],
                        "at_ms": _eat,
                    })
        except Exception:
            pass
    _lineage_events = []
    _lineage_corrupt = 0
    def _append_compact_lineage_event(_ev_id, _ev_type, _ev_ts, _ev_trace, _ev_job, _ev_pl):
        _pl = _ev_pl if isinstance(_ev_pl, dict) else {}
        _compact_pl = {}
        for _pk in ("verdict", "status", "admitted", "passed", "blocked", "reason", "error", "rule_id", "signature", "tier", "stage", "ok", "operation", "exit_code", "accepted", "query"):
            if _pk in _pl:
                _compact_pl[_pk] = _pl[_pk] if isinstance(_pl[_pk], (bool, int, float)) else str(_pl[_pk])[:120]
        for _ak in ("used_assets", "derived_assets", "intercepted_by", "warned_by", "fts_ids", "error_ids", "capability_rule_ids", "used_ids"):
            if isinstance(_pl.get(_ak), list):
                _compact_pl[_ak] = [str(x)[:72] for x in _pl[_ak][:48]]
        _lineage_events.append({
            "event_id": str(_ev_id or "")[:72],
            "event_type": str(_ev_type or "")[:36],
            "ts": _ev_ts,
            "trace_id": str(_ev_trace or "")[:64],
            "job_id": str(_ev_job or "")[:64],
            "payload": _compact_pl,
        })

    _le_p = cdir / "evidence" / "lineage-events.jsonl"
    if _le_p.is_file():
        try:
            for _le_ln in _le_p.read_text(encoding="utf-8", errors="replace").splitlines()[-160:]:
                if not _le_ln.strip():
                    continue
                try:
                    _lev = json.loads(_le_ln)
                    if not isinstance(_lev, dict) or not _lev.get("event_type"):
                        _lineage_corrupt += 1
                        continue
                    _append_compact_lineage_event(
                        _lev.get("event_id"), _lev.get("event_type"), _lev.get("ts"),
                        _lev.get("trace_id"), _lev.get("job_id"), _lev.get("payload"),
                    )
                except Exception:
                    _lineage_corrupt += 1
        except Exception:
            pass
    if not _lineage_events:
        _v2_le_db = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\v2-workflow.sqlite3")
        if _v2_le_db.is_file():
            _con_le = None
            try:
                _con_le, _ = _open_v2_db_ro(_v2_le_db)
                if _con_le is not None:
                    _canon_ev_set = {
                        "INTAKE_HYDRATED", "VERIFY_GATE_HIT", "TRIAL_SUBMITTED", "TRIAL_FAILED",
                        "FORENSIC_TRIGGERED", "RENDER_COMPLETED", "PIPELINE_STAGE_COMPLETED",
                        "TRIAL_PROMOTED_SILVER", "CLOSEOUT_CONSOLIDATED",
                    }
                    for _seq, _rjid, _rtid, _ret, _rpl_raw, _rocc in _con_le.execute(
                        "SELECT seq, job_id, trace_id, event_type, payload_json, occurred_at "
                        "FROM job_events WHERE job_id = ? OR json_extract(payload_json, '$.case_id') = ? "
                        "ORDER BY seq ASC LIMIT 120",
                        (f"case:{sel_id}", sel_id),
                    ).fetchall():
                        _et_s = str(_ret or "").strip().upper()
                        if _et_s not in _canon_ev_set:
                            continue
                        try:
                            _pl = json.loads(_rpl_raw or "{}")
                        except Exception:
                            _pl = {}
                        _ev_id = _pl.get("event_id") if isinstance(_pl, dict) else None
                        _append_compact_lineage_event(_ev_id or f"sql:{_seq}", _et_s, _rocc, _rtid, _rjid, _pl)
            except Exception:
                pass
            finally:
                if _con_le is not None:
                    try:
                        _con_le.close()
                    except Exception:
                        pass

    _rc_used_ids, _rc_derived_ids, _rc_avail = [], [], False
    _rc_p = cdir / "ro-crate-metadata.json"
    if _rc_p.is_file():
        _rc_avail = True
        try:
            _rcd = json.loads(_rc_p.read_text(encoding="utf-8", errors="replace"))
            _graph = _rcd.get("@graph") if isinstance(_rcd, dict) and isinstance(_rcd.get("@graph"), list) else []
            _u_seen, _d_seen = set(), set()
            for _node in _graph:
                if not isinstance(_node, dict) or _node.get("@id") not in ("./", "#activity-closeout"):
                    continue
                for _u_item in (_node.get("prov:used") or []) if isinstance(_node.get("prov:used"), list) else []:
                    _uid = str(_u_item.get("@id") if isinstance(_u_item, dict) else _u_item or "").strip()
                    if _uid and _uid not in _u_seen and len(_rc_used_ids) < 64:
                        _u_seen.add(_uid)
                        _rc_used_ids.append(_uid[:80])
                for _d_item in (_node.get("prov:wasDerivedFrom") or []) if isinstance(_node.get("prov:wasDerivedFrom"), list) else []:
                    _did = str(_d_item.get("@id") if isinstance(_d_item, dict) else _d_item or "").strip()
                    if _did and _did not in _d_seen and len(_rc_derived_ids) < 64:
                        _d_seen.add(_did)
                        _rc_derived_ids.append(_did[:80])
        except Exception:
            pass
    detail["ro_crate_prov"] = {
        "available": _rc_avail,
        "used_ids": _rc_used_ids,
        "derived_ids": _rc_derived_ids,
    }

    # Baton 2/3 Transparent Cards (M2 theory suite, M3/M4 assembly+probe manifests, M5 plot_plan)
    def _read_json_safe(jp):
        if not jp.is_file():
            return None
        try:
            d = json.loads(jp.read_text(encoding="utf-8", errors="replace"))
            return d if isinstance(d, dict) else None
        except Exception:
            return None

    _th_dir = cdir / "outputs" / "theory"
    _th_card_p = _th_dir / "derivation_card.md"
    _th_spec = _read_json_safe(_th_dir / "theory_spec.json")
    _th_handoff = _read_json_safe(_th_dir / "theory_to_sim_handoff.json")
    _th_gallery = _read_json_safe(_th_dir / "gallery_theory_manifest.json")
    _th_plots = []
    _th_plots_dir = _th_dir / "plots"
    if _th_plots_dir.is_dir():
        for _tp in sorted([p for p in _th_plots_dir.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg")], key=lambda p: p.name)[:12]:
            try:
                _tst = _tp.stat()
                _th_plots.append({
                    "name": _tp.name,
                    "kb": round(_tst.st_size / 1024.0, 1),
                    "ver": f"{_tst.st_mtime_ns}:{_tst.st_size}",
                    "source": "theory",
                })
            except Exception:
                pass
    _th_avail = bool(_th_card_p.is_file() or _th_spec or _th_handoff or _th_gallery or _th_plots)
    _th_card_txt = ""
    if _th_card_p.is_file():
        try:
            _th_card_txt = _th_card_p.read_text(encoding="utf-8", errors="replace")[:1800]
        except Exception:
            _th_card_txt = ""
    _th_handoff_slots = []
    if _th_handoff:
        for _sk in ("slot_bindings", "s3_slots", "param_bindings", "theory_tab_refs", "pending_c_tier_calibration"):
            _sv = _th_handoff.get(_sk)
            if isinstance(_sv, list):
                for _it in _sv[:12]:
                    _th_handoff_slots.append(str(_it.get("slot") or _it.get("eq_id") or _it.get("name") or _it) if isinstance(_it, dict) else str(_it)[:64])
            elif isinstance(_sv, dict):
                for _dk, _dv in list(_sv.items())[:12]:
                    _th_handoff_slots.append(f"{_dk}={str(_dv)[:48]}")
    _th_req_probes = []
    if _th_handoff and isinstance(_th_handoff.get("required_monitor_probes"), list):
        for _rp in _th_handoff["required_monitor_probes"][:16]:
            _th_req_probes.append(str(_rp.get("probe_id") or _rp) if isinstance(_rp, dict) else str(_rp)[:48])
    _theory_card = {
        "available": _th_avail,
        "title": str((_th_spec or {}).get("title") or (_th_gallery or {}).get("title") or "")[:80],
        "paper_id": str((_th_spec or {}).get("paper_id") or (_th_handoff or {}).get("paper_id") or "")[:64],
        "derivation_summary": _th_card_txt,
        "eq_ids": [str(x)[:32] for x in ((_th_spec or {}).get("eq_ids") or [])[:16]] if isinstance((_th_spec or {}).get("eq_ids"), list) else [],
        "errata_ids": [str(x.get("errata_id") if isinstance(x, dict) else x)[:40] for x in ((_th_spec or {}).get("errata_links") or [])[:12]] if isinstance((_th_spec or {}).get("errata_links"), list) else [],
        "handoff_slots": _th_handoff_slots[:16],
        "required_monitor_probes": _th_req_probes,
        "pending_c_tier": [str(x.get("slot") if isinstance(x, dict) else x)[:48] for x in ((_th_handoff or {}).get("pending_c_tier_calibration") or [])[:12]] if isinstance((_th_handoff or {}).get("pending_c_tier_calibration"), list) else [],
        "theory_plots": _th_plots,
    }

    _asm_doc = _read_json_safe(cdir / "outputs" / "code" / "assembly_manifest.json")
    _asm_spans = []
    if _asm_doc and isinstance(_asm_doc.get("spans"), list):
        for _sp in _asm_doc["spans"][:24]:
            if not isinstance(_sp, dict):
                continue
            _asm_spans.append({
                "slot": str(_sp.get("slot") or "")[:24],
                "brick_id": str(_sp.get("brick_id") or "")[:56],
                "line_start": int(_sp.get("line_start") or 0),
                "line_end": int(_sp.get("line_end") or 0),
                "eq_ids": [str(e)[:24] for e in (_sp.get("eq_ids") or [])[:6]] if isinstance(_sp.get("eq_ids"), list) else [],
                "selection_reason": str(_sp.get("selection_reason") or "")[:72],
            })
    _assembly_card = {
        "available": bool(_asm_doc),
        "engine": str((_asm_doc or {}).get("engine") or "")[:24],
        "loading_mode": str((_asm_doc or {}).get("loading_mode") or "")[:36],
        "backbone_id": str((_asm_doc or {}).get("backbone_id") or "")[:56],
        "s3_plugin_ids": [str(x)[:48] for x in ((_asm_doc or {}).get("s3_plugin_ids") or [])[:12]] if isinstance((_asm_doc or {}).get("s3_plugin_ids"), list) else [],
        "eq_ids_bound": [str(x)[:24] for x in ((_asm_doc or {}).get("eq_ids_bound") or [])[:12]] if isinstance((_asm_doc or {}).get("eq_ids_bound"), list) else [],
        "gate_passed": (_asm_doc or {}).get("gate_passed"),
        "script_filename": str((_asm_doc or {}).get("script_filename") or "")[:64],
        "sha256": str((_asm_doc or {}).get("content_sha256") or (_asm_doc or {}).get("script_sha256") or "")[:16],
        "spans": _asm_spans,
    }

    _prb_doc = _read_json_safe(cdir / "outputs" / "monitor" / "probe_manifest.json")
    _probes_card = {
        "available": bool(_prb_doc),
        "engine": str((_prb_doc or {}).get("engine") or "")[:24],
        "probe_ids": [str(x)[:48] for x in ((_prb_doc or {}).get("probe_ids") or [])[:32]] if isinstance((_prb_doc or {}).get("probe_ids"), list) else [],
        "available_quantities": [str(x)[:48] for x in ((_prb_doc or {}).get("available_quantities") or [])[:48]] if isinstance((_prb_doc or {}).get("available_quantities"), list) else [],
        "requested_quantities": [str(x)[:48] for x in ((_prb_doc or {}).get("requested_quantities") or [])[:32]] if isinstance((_prb_doc or {}).get("requested_quantities"), list) else [],
        "unfulfilled_quantities": [str(x)[:48] for x in ((_prb_doc or {}).get("unfulfilled_quantities") or [])[:16]] if isinstance((_prb_doc or {}).get("unfulfilled_quantities"), list) else [],
        "auto_injected_flags": [str(x)[:48] for x in ((_prb_doc or {}).get("auto_injected_flags") or [])[:16]] if isinstance((_prb_doc or {}).get("auto_injected_flags"), list) else [],
        "reserved_history_ids": [str(x)[:24] for x in ((_prb_doc or {}).get("reserved_history_ids") or [])[:24]] if isinstance((_prb_doc or {}).get("reserved_history_ids"), list) else [],
        "gate_passed": (_prb_doc or {}).get("gate_passed"),
    }

    _pp_doc = _read_json_safe(cdir / "outputs" / "plot_plan.json")
    _pp_figs = []
    if _pp_doc and isinstance(_pp_doc.get("figures"), list):
        for _fg in _pp_doc["figures"][:16]:
            if not isinstance(_fg, dict):
                continue
            _pp_figs.append({
                "fig_id": str(_fg.get("fig_id") or "")[:36],
                "paper_fig_id": str(_fg.get("paper_fig_id") or "")[:36],
                "plot_mode": str(_fg.get("plot_mode") or (_pp_doc or {}).get("plot_mode") or "")[:20],
                "observable": str(_fg.get("observable") or "")[:36],
                "layer": str(_fg.get("layer") or "")[:24],
                "colormap": str(_fg.get("colormap") or "")[:24],
            })
    _plot_plan_card = {
        "available": bool(_pp_doc),
        "plot_mode": str((_pp_doc or {}).get("plot_mode") or "")[:24],
        "process_patterns": [str(x)[:36] for x in ((_pp_doc or {}).get("process_patterns") or [])[:8]] if isinstance((_pp_doc or {}).get("process_patterns"), list) else [],
        "emphasis_tags": [str(x)[:36] for x in ((_pp_doc or {}).get("emphasis_tags") or [])[:8]] if isinstance((_pp_doc or {}).get("emphasis_tags"), list) else [],
        "missing_quantities": [str(x)[:40] for x in ((_pp_doc or {}).get("missing_quantities") or [])[:12]] if isinstance((_pp_doc or {}).get("missing_quantities"), list) else [],
        "slot_validator_ok": (_pp_doc or {}).get("slot_validator_ok"),
        "figures": _pp_figs,
    }
    detail["transparent_cards"] = {
        "theory": _theory_card,
        "assembly": _assembly_card,
        "probes": _probes_card,
        "plot_plan": _plot_plan_card,
    }

    _mod_span_struct = {}
    for _mk in set(_mod_span_ms.keys()) | set(_mod_span_ok.keys()) | set(_mod_span_fail.keys()):
        _mod_span_struct[_mk] = {
            "mtime_ms": _mod_span_ms.get(_mk, 0),
            "ok_count": _mod_span_ok.get(_mk, 0),
            "failed_count": _mod_span_fail.get(_mk, 0),
        }

    detail["lineage_facts"] = {
        "is_locked": is_case_locked,
        "running_jobs": len(running_case_jobs),
        "failed_jobs": _failed_jobs,
        "unrecovered_failed_jobs": _unrecovered_failed,
        "verifier_blocking_fail": _va_blocking,
        "closeout_rejected": bool(sel_meta.get("closeout_rejected")),
        "writeback_detected": _writeback_detected,
        "files_truncated": _files_truncated,
        "module_span_mtime_ms": _mod_span_struct,
        "failed_span_modules": _mod_span_fail,
        "rsi_case_events": _rsi_case_events[-8:],
        "lineage_events": _lineage_events[-120:],
        "lineage_corrupt_lines": _lineage_corrupt,
        "ro_crate_prov": detail["ro_crate_prov"],
        "closeout_meta": _closeout_meta,
        "files": _lin_files,
    }

    _rm_items = []
    _case_plots_dir = cdir / "outputs" / "plots"
    if _case_plots_dir.is_dir():
        _flow_cands = []
        for _fp in _case_plots_dir.iterdir():
            if not _fp.is_file() or _fp.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                continue
            _fn_low = _fp.name.lower()
            if "flow01" in _fn_low or "flow02" in _fn_low or "flow_" in _fn_low or _fn_low.startswith("flow"):
                _pri = 0 if "flow01" in _fn_low else (1 if "flow02" in _fn_low else 2)
                _flow_cands.append((_pri, _fp.name, _fp))
        _flow_cands.sort(key=lambda x: (x[0], x[1]))
        for _pri, _, _fp in _flow_cands[:4]:
            try:
                _fst = _fp.stat()
                _kind = "FLOW-01" if _pri == 0 else ("FLOW-02" if _pri == 1 else "FLOW")
                _lbl = "方法耦合环 (FLOW-01)" if _pri == 0 else ("解耦标定闭环 (FLOW-02)" if _pri == 1 else "方法流程图")
                _rm_items.append({
                    "source": "case",
                    "kind": _kind,
                    "label": _lbl,
                    "png": _fp.name,
                    "ver": f"{_fst.st_mtime_ns}:{_fst.st_size}",
                    "kb": round(_fst.st_size / 1024.0, 1),
                    "updated": datetime.fromtimestamp(_fst.st_mtime).strftime("%m-%d %H:%M"),
                })
            except Exception:
                pass

    _rm_root = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\roadmaps").resolve()
    _rm_dir = (_rm_root / sel_id).resolve()
    _rm_primary = None
    _rm_png_re = re.compile(r"^roadmap_[0-9a-f]{8,16}\\.png$", re.IGNORECASE)
    if _rm_dir.is_relative_to(_rm_root):
        _rm_man = _rm_dir / "manifest.json"
        if _rm_man.is_file():
            try:
                _rmd = json.loads(_rm_man.read_text(encoding="utf-8", errors="replace"))
                _rm_png_name = str(_rmd.get("png") or "")[:120] if isinstance(_rmd, dict) else ""
                _rm_png_p = (_rm_dir / _rm_png_name).resolve() if (_rm_png_name and _rm_png_re.match(_rm_png_name)) else None
                if _rm_png_p and _rm_png_p.is_relative_to(_rm_dir) and _rm_png_p.is_file():
                    _rm_pst = _rm_png_p.stat()
                    _rm_ver = f"{_rm_pst.st_mtime_ns}:{_rm_pst.st_size}"
                    _arch = str(_rmd.get("archetype") or _rmd.get("template") or "adaptive_floor")[:64]
                    _rm_primary = {
                        "source": "roadmap",
                        "kind": "FLOW-ADAPTIVE",
                        "label": "自适应拓展路线图",
                        "archetype": _arch,
                        "template": str(_rmd.get("template") or _arch)[:64],
                        "ir_hash": str(_rmd.get("ir_hash") or "")[:64],
                        "ver": _rm_ver,
                        "png": _rm_png_name,
                        "svg": str(_rmd.get("svg") or "")[:120],
                        "nodes": int(_rmd.get("nodes") or 0),
                        "edges": int(_rmd.get("edges") or 0),
                        "back_edges": int(_rmd.get("back_edges") or 0),
                        "crossings": int(_rmd.get("crossings") or 0),
                        "overlaps": int(_rmd.get("overlaps") or 0),
                        "generated_at": str(_rmd.get("generated_at") or "")[:40],
                    }
                    _rm_items.append(_rm_primary)
            except Exception:
                pass
    _rm_info = {
        "available": len(_rm_items) > 0,
        "items": _rm_items,
    }
    if _rm_primary:
        _rm_info.update({k: v for k, v in _rm_primary.items() if k not in ("source", "kind", "label")})
    elif _rm_items:
        _rm_info.update({
            "png": _rm_items[0]["png"],
            "ver": _rm_items[0]["ver"],
            "crossings": 0,
            "overlaps": 0,
        })
    detail["roadmap"] = _rm_info

print(json.dumps(_sanitize_json({"ok": True, "ts": time.strftime("%H:%M:%S"), "cases": cases, "selected": sel_id, "detail": detail, "v2_jobs": v2_jobs, "v2_jobs_err": v2_jobs_err}), ensure_ascii=False, allow_nan=False))
`;

const PY_CASE_TIMING_SPANS = `
import json, re
from pathlib import Path

cid = str(PAYLOAD.get("case_id") or "").strip()
cases_root = Path(r"D:\\CodexSidecars\\itasca-mcp\\own-library\\cases").resolve()
target_cid = cid
tl_p = None
if cid:
    cdir = (cases_root / cid).resolve()
    if cdir.is_relative_to(cases_root) and cdir.is_dir():
        cand = cdir / "evidence" / "timing-ledger.jsonl"
        if cand.is_file():
            tl_p = cand
else:
    cands = []
    if cases_root.is_dir():
        cands.extend(cases_root.glob("*/evidence/timing-ledger.jsonl"))
    sup_tl = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\timing-ledger.jsonl")
    if sup_tl.is_file():
        cands.append(sup_tl)
    best_mt = -1.0
    for p in cands:
        try:
            mt = p.stat().st_mtime
            if mt > best_mt:
                best_mt = mt
                tl_p = p
                if p.parent.name == "evidence":
                    target_cid = p.parent.parent.name
        except Exception:
            continue
    if not target_cid and cases_root.is_dir():
        _le_best_mt = -1.0
        for _lep in cases_root.glob("*/evidence/lineage-events.jsonl"):
            try:
                _lmt = _lep.stat().st_mtime
                if _lmt > _le_best_mt:
                    _le_best_mt = _lmt
                    target_cid = _lep.parent.parent.name
            except Exception:
                continue

spans = []
if tl_p is not None and tl_p.is_file():
    try:
        lines = tl_p.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
        for ln in lines:
            if not ln.strip():
                continue
            try:
                sp = json.loads(ln)
                if not isinstance(sp, dict):
                    continue
                spans.append({
                    "span_id": str(sp.get("span_id") or "")[:40],
                    "case_id": str(sp.get("case_id") or target_cid)[:64],
                    "phase": str(sp.get("phase") or "other")[:32],
                    "status": str(sp.get("status") or "")[:20],
                    "duration_ms": float(sp.get("duration_ms") or 0),
                    "start_epoch_ms": sp.get("start_epoch_ms"),
                    "end_epoch_ms": sp.get("end_epoch_ms"),
                    "parent_span_id": sp.get("parent_span_id"),
                    "agent_id": sp.get("agent_id"),
                    "geolab_module": sp.get("geolab_module"),
                    "module_stage": sp.get("module_stage"),
                    "threads": sp.get("threads"),
                    "trace_id": sp.get("trace_id"),
                })
            except Exception:
                continue
    except Exception:
        pass
lineage_events = []
if target_cid:
    _le_cdir = (cases_root / target_cid).resolve()
    if _le_cdir.is_relative_to(cases_root):
        _le_file = _le_cdir / "evidence" / "lineage-events.jsonl"
        if _le_file.is_file():
            try:
                for _ln in _le_file.read_text(encoding="utf-8", errors="replace").splitlines()[-160:]:
                    if not _ln.strip():
                        continue
                    try:
                        _ev = json.loads(_ln)
                        if isinstance(_ev, dict) and _ev.get("event_type"):
                            _pl = _ev.get("payload") if isinstance(_ev.get("payload"), dict) else {}
                            _cpl = {k: (_pl[k] if isinstance(_pl[k], (bool, int, float)) else str(_pl[k])[:120]) for k in ("verdict", "status", "admitted", "passed", "blocked", "reason", "error", "rule_id", "signature", "tier", "stage", "ok", "operation", "exit_code", "accepted", "query") if k in _pl}
                            for _ak in ("used_assets", "derived_assets", "intercepted_by", "warned_by", "fts_ids", "error_ids", "capability_rule_ids", "used_ids"):
                                if isinstance(_pl.get(_ak), list):
                                    _cpl[_ak] = [str(x)[:72] for x in _pl[_ak][:48]]
                            lineage_events.append({
                                "event_id": str(_ev.get("event_id") or "")[:72],
                                "event_type": str(_ev.get("event_type") or "")[:36],
                                "ts": _ev.get("ts"),
                                "trace_id": str(_ev.get("trace_id") or "")[:64],
                                "job_id": str(_ev.get("job_id") or "")[:64],
                                "payload": _cpl,
                            })
                    except Exception:
                        continue
            except Exception:
                pass

job_details = {}
_wanted_jids = {str(e.get("job_id") or "").strip() for e in lineage_events if str(e.get("job_id") or "").strip() and not str(e.get("job_id") or "").startswith("case:")}
for _sp in spans:
    _sid = str(_sp.get("span_id") or "").strip()
    if _sid:
        _wanted_jids.add(_sid)
_v2_db = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\v2-workflow.sqlite3")
_jobs_root = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\jobs").resolve()
_con = None
try:
    _con, _ = _open_v2_db_ro(_v2_db)
    if _con is not None:
        _rows = []
        if target_cid:
            _rows = _con.execute(
                "SELECT job_id, status, exit_code, error_json, log_path, product, updated_at, trace_id FROM jobs WHERE case_id = ? ORDER BY rowid DESC LIMIT 80",
                (target_cid,),
            ).fetchall()
        elif _wanted_jids:
            _jlist = sorted(_wanted_jids)[:60]
            _ph = ",".join(["?"] * len(_jlist))
            _rows = _con.execute(
                f"SELECT job_id, status, exit_code, error_json, log_path, product, updated_at, trace_id FROM jobs WHERE job_id IN ({_ph})",
                _jlist,
            ).fetchall()
        _tail_budget = 16
        for _jid, _jst, _jec, _ejson, _lpath, _jprod, _jupd, _jtrace in _rows:
            _jid_s = str(_jid or "").strip()
            if not _jid_s:
                continue
            _ecode = ""
            _emsg = ""
            _ff_s = None
            if _ejson:
                try:
                    _ej = json.loads(_ejson) if isinstance(_ejson, str) else _ejson
                    if isinstance(_ej, dict):
                        _ecode = str(_ej.get("code") or "")[:48]
                        _emsg = str(_ej.get("message") or _ej.get("decoded") or "")[:260]
                        if _ej.get("fail_fast_elapsed_s") is not None:
                            _ff_s = _ej.get("fail_fast_elapsed_s")
                except Exception:
                    pass
            _jst_u = str(_jst or "").upper()
            _is_fail = _jst_u in ("FAILED", "CANCELLED", "TIMEOUT", "ERROR") or bool(_emsg)
            _ltail = ""
            if _is_fail and _tail_budget > 0 and _lpath:
                try:
                    _lp = Path(str(_lpath)).resolve()
                    if _lp.is_relative_to(_jobs_root) and _lp.is_file():
                        _sz = _lp.stat().st_size
                        with open(_lp, "rb") as _lf:
                            if _sz > 4096:
                                _lf.seek(_sz - 4096)
                            _raw_tail = _lf.read()
                        _txt_tail = _raw_tail.decode("utf-8", errors="replace").replace("\\r\\n", "\\n").replace("\\r", "\\n").replace("\\x08", "")
                        _lines = [ln.strip() for ln in _txt_tail.splitlines() if ln.strip()]
                        _err_idx = [i for i, ln in enumerate(_lines) if re.search(r"\\*\\*\\*|Error|Exception|Traceback|While processing|Bad conversion|AttributeError|SyntaxError", ln)]
                        if _err_idx:
                            _start_i = max(0, _err_idx[0])
                            _picked = _lines[_start_i:_start_i + 6]
                        else:
                            _picked = _lines[-6:]
                        _ltail = "\\n".join(_picked)[:480]
                        _tail_budget -= 1
                except Exception:
                    pass
            job_details[_jid_s] = {
                "job_id": _jid_s,
                "status": _jst_u,
                "exit_code": _jec,
                "error_code": _ecode,
                "error_message": _emsg,
                "fail_fast_elapsed_s": _ff_s,
                "log_tail": _ltail,
                "product": str(_jprod or "")[:24],
                "updated_at": float(_jupd or 0),
                "trace_id": str(_jtrace or "").strip()[:64],
            }
except Exception:
    pass
finally:
    if _con is not None:
        try:
            _con.close()
        except Exception:
            pass

for _ev in lineage_events:
    _jd = job_details.get(str(_ev.get("job_id") or "").strip())
    if _jd:
        _pl = _ev["payload"]
        if _jd.get("error_code"): _pl["error_code"] = _jd["error_code"]
        if _jd.get("error_message"): _pl["error_message"] = _jd["error_message"]
        if _jd.get("exit_code") is not None: _pl["exit_code"] = _jd["exit_code"]
        if _jd.get("fail_fast_elapsed_s") is not None: _pl["fail_fast_elapsed_s"] = _jd["fail_fast_elapsed_s"]
        if _jd.get("log_tail"): _pl["log_tail"] = _jd["log_tail"]
        if _jd.get("product"): _pl["product"] = _jd["product"]

_fail_jobs = [v for v in job_details.values() if v.get("error_message") or v.get("log_tail") or v.get("status") in ("FAILED", "CANCELLED", "TIMEOUT", "ERROR")]
_used_fail_jids = set()
for _sp in spans:
    _jd = job_details.get(str(_sp.get("span_id") or "").strip())
    if _jd:
        _used_fail_jids.add(_jd["job_id"])
    elif str(_sp.get("status") or "").upper() in ("FAILED", "CANCELLED", "TIMEOUT", "ERROR") and _fail_jobs:
        _sp_end_s = float(_sp.get("end_epoch_ms") or _sp.get("start_epoch_ms") or 0) / 1000.0
        _sp_trace = str(_sp.get("trace_id") or "").strip()
        if _sp_end_s > 0:
            _near = [
                v for v in _fail_jobs
                if v["job_id"] not in _used_fail_jids
                and v.get("updated_at", 0) > 0
                and abs(v["updated_at"] - _sp_end_s) <= 5.0
                and (not _sp_trace or not v.get("trace_id") or _sp_trace == v.get("trace_id"))
            ]
            if _near:
                _near.sort(key=lambda v: abs(v["updated_at"] - _sp_end_s))
                _jd = _near[0]
                _used_fail_jids.add(_jd["job_id"])
    if _jd:
        _sp["job_id"] = _jd["job_id"]
        if _jd.get("error_code"): _sp["error_code"] = _jd["error_code"]
        if _jd.get("error_message"): _sp["error_message"] = _jd["error_message"]
        if _jd.get("exit_code") is not None: _sp["exit_code"] = _jd["exit_code"]
        if _jd.get("fail_fast_elapsed_s") is not None: _sp["fail_fast_elapsed_s"] = _jd["fail_fast_elapsed_s"]
        if _jd.get("log_tail"): _sp["log_tail"] = _jd["log_tail"]

print(json.dumps({"ok": True, "case_id": target_cid, "spans": spans, "lineage_events": lineage_events}, ensure_ascii=False))
`;

const PY_GET_PLOT = `
import base64, io, json, sys
from pathlib import Path

cid = str(PAYLOAD["case_id"])
fname = str(PAYLOAD["filename"])
src_kind = str(PAYLOAD.get("source") or "case")
max_w = max(200, min(2800, int(PAYLOAD.get("max_width") or 1100)))
cases_root = Path(r"D:\\CodexSidecars\\itasca-mcp\\own-library\\cases").resolve()
roadmaps_root = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\roadmaps").resolve()
if cid in (".", "..") or ".." in cid or ".." in fname:
    print(json.dumps({"ok": False, "error": "Blocked unsafe path segment"}))
    sys.exit(0)
if src_kind == "roadmap":
    plots_root = (roadmaps_root / cid).resolve()
    if not plots_root.is_relative_to(roadmaps_root):
        print(json.dumps({"ok": False, "error": "Blocked unsafe roadmap root"}))
        sys.exit(0)
elif src_kind == "theory":
    _c_base = cases_root / cid
    for _seg in (_c_base, _c_base / "outputs", _c_base / "outputs" / "theory", _c_base / "outputs" / "theory" / "plots"):
        if _seg.is_symlink():
            print(json.dumps({"ok": False, "error": f"Blocked symlink directory: {_seg.name}"}))
            sys.exit(0)
    plots_root = (_c_base / "outputs" / "theory" / "plots").resolve()
    if not plots_root.is_relative_to(cases_root):
        print(json.dumps({"ok": False, "error": "Blocked unsafe theory root"}))
        sys.exit(0)
else:
    plots_root = (cases_root / cid / "outputs" / "plots").resolve()
    if not plots_root.is_relative_to(cases_root):
        print(json.dumps({"ok": False, "error": "Blocked unsafe case root"}))
        sys.exit(0)
cand = plots_root / fname
if cand.is_symlink():
    print(json.dumps({"ok": False, "error": f"Blocked symlink plot: {fname}"}))
    sys.exit(0)
p = cand.resolve()
if not p.is_relative_to(plots_root) or not p.is_file():
    print(json.dumps({"ok": False, "error": f"Plot not found: {fname}"}))
    sys.exit(0)

_pst = p.stat()
st_size = _pst.st_size
if st_size > 40_000_000:
    print(json.dumps({"ok": False, "error": f"Image file exceeds 40MB limit ({st_size} B)", "win_path": str(p)}))
    sys.exit(0)

raw = p.read_bytes()
mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
w, h = 0, 0
out_bytes = raw
lossless = False
try:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 80_000_000
    with Image.open(io.BytesIO(raw)) as im:
        w, h = int(im.size[0]), int(im.size[1])
        is_thumb = max_w <= 480
        if (not is_thumb) and len(raw) <= 680_000:
            out_bytes = raw
            lossless = True
        elif max(w, h) > max_w or len(raw) > (120_000 if is_thumb else 680_000):
            im_out = im.copy()
            if max(w, h) > max_w:
                resample = Image.Resampling.BILINEAR if is_thumb else Image.Resampling.LANCZOS
                im_out.thumbnail((max_w, max_w), resample)
            has_alpha = im_out.mode in ("RGBA", "LA") or (im_out.mode == "P" and "transparency" in im_out.info)
            if has_alpha:
                rgba = im_out.convert("RGBA")
                rgb_im = Image.new("RGB", rgba.size, (255, 255, 255))
                rgb_im.paste(rgba, mask=rgba.split()[-1])
                rgba.close()
            else:
                rgb_im = im_out.convert("RGB")
            im_out.close()
            buf = io.BytesIO()
            if is_thumb:
                rgb_im.save(buf, format="JPEG", quality=76)
            else:
                rgb_im.save(buf, format="JPEG", quality=92, subsampling=0)
            out_bytes = buf.getvalue()
            if len(out_bytes) > 680_000:
                for _fb_w, _fb_q in ((None, 86), (2000, 84), (1600, 82), (1280, 72), (960, 68), (720, 62)):
                    _cand_im = rgb_im.copy() if _fb_w else rgb_im
                    if _fb_w and max(_cand_im.size) > _fb_w:
                        _cand_im.thumbnail((_fb_w, _fb_w), Image.Resampling.LANCZOS)
                    _fb_buf = io.BytesIO()
                    _cand_im.save(_fb_buf, format="JPEG", quality=_fb_q, subsampling=(0 if _fb_q >= 80 else 2))
                    if _cand_im is not rgb_im:
                        _cand_im.close()
                    out_bytes = _fb_buf.getvalue()
                    if len(out_bytes) <= 680_000:
                        break
            rgb_im.close()
            mime = "image/jpeg"
except Exception as _pil_exc:
    print(json.dumps({"ok": False, "error": f"PIL decode failed: {str(_pil_exc)[:120]}", "win_path": str(p)}))
    sys.exit(0)

if len(out_bytes) > 680_000:
    print(json.dumps({"ok": False, "error": f"Image too large ({len(out_bytes)} B) after compression", "win_path": str(p)}))
else:
    b64 = base64.b64encode(out_bytes).decode("ascii")
    print(json.dumps({
        "ok": True,
        "case_id": cid,
        "filename": fname,
        "win_path": str(p),
        "orig_kb": round(len(raw) / 1024.0, 1),
        "sent_kb": round(len(out_bytes) / 1024.0, 1),
        "width": w,
        "height": h,
        "lossless": lossless,
        "ver": f"{_pst.st_mtime_ns}:{st_size}",
        "data_uri": f"data:{mime};base64,{b64}",
    }, ensure_ascii=False))
`;

const PY_GET_PLOT_BATCH = `
import base64, io, json, sys
from pathlib import Path

cid = str(PAYLOAD["case_id"])
items = PAYLOAD.get("items") or []
max_w = max(160, min(480, int(PAYLOAD.get("max_width") or 320)))
cases_root = Path(r"D:\\CodexSidecars\\itasca-mcp\\own-library\\cases").resolve()
roadmaps_root = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\roadmaps").resolve()
if cid in (".", "..") or ".." in cid:
    print(json.dumps({"ok": False, "error": "Blocked unsafe case_id", "items": []}))
    sys.exit(0)

try:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 80_000_000
except Exception as _pil_imp:
    print(json.dumps({"ok": False, "error": f"PIL unavailable: {str(_pil_imp)[:120]}", "items": []}))
    sys.exit(0)

MAX_BATCH_RAW_BYTES = 480_000
total_raw = 0
out_items = []

for it in items[:8]:
    fname = str(it.get("filename") or "")
    src_kind = str(it.get("source") or "case")
    if not fname or ".." in fname:
        out_items.append({"ok": False, "filename": fname, "source": src_kind, "error": "Blocked unsafe filename"})
        continue
    if src_kind == "roadmap":
        plots_root = (roadmaps_root / cid).resolve()
        root_ok = plots_root.is_relative_to(roadmaps_root)
    elif src_kind == "theory":
        _c_base = cases_root / cid
        sym_bad = False
        for _seg in (_c_base, _c_base / "outputs", _c_base / "outputs" / "theory", _c_base / "outputs" / "theory" / "plots"):
            if _seg.is_symlink():
                sym_bad = True
                break
        if sym_bad:
            out_items.append({"ok": False, "filename": fname, "source": src_kind, "error": "Blocked symlink directory"})
            continue
        plots_root = (_c_base / "outputs" / "theory" / "plots").resolve()
        root_ok = plots_root.is_relative_to(cases_root)
    else:
        plots_root = (cases_root / cid / "outputs" / "plots").resolve()
        root_ok = plots_root.is_relative_to(cases_root)
    if not root_ok:
        out_items.append({"ok": False, "filename": fname, "source": src_kind, "error": "Blocked unsafe root"})
        continue
    cand = plots_root / fname
    if cand.is_symlink():
        out_items.append({"ok": False, "filename": fname, "source": src_kind, "error": f"Blocked symlink plot: {fname}"})
        continue
    p = cand.resolve()
    if not p.is_relative_to(plots_root) or not p.is_file():
        out_items.append({"ok": False, "filename": fname, "source": src_kind, "error": f"Plot not found: {fname}"})
        continue
    _pst = p.stat()
    st_size = _pst.st_size
    if st_size > 40_000_000:
        out_items.append({"ok": False, "filename": fname, "source": src_kind, "error": f"Image exceeds 40MB ({st_size} B)"})
        continue
    if total_raw >= MAX_BATCH_RAW_BYTES:
        out_items.append({"ok": False, "deferred": True, "filename": fname, "source": src_kind})
        continue
    try:
        raw = p.read_bytes()
        with Image.open(io.BytesIO(raw)) as im:
            w, h = int(im.size[0]), int(im.size[1])
            im_out = im.copy()
            if max(w, h) > max_w:
                im_out.thumbnail((max_w, max_w), Image.Resampling.BILINEAR)
            has_alpha = im_out.mode in ("RGBA", "LA") or (im_out.mode == "P" and "transparency" in im_out.info)
            if has_alpha:
                rgba = im_out.convert("RGBA")
                rgb_im = Image.new("RGB", rgba.size, (255, 255, 255))
                rgb_im.paste(rgba, mask=rgba.split()[-1])
                rgba.close()
            else:
                rgb_im = im_out.convert("RGB")
            im_out.close()
            buf = io.BytesIO()
            rgb_im.save(buf, format="JPEG", quality=76)
            out_bytes = buf.getvalue()
            rgb_im.close()
        if total_raw > 0 and total_raw + len(out_bytes) > MAX_BATCH_RAW_BYTES:
            out_items.append({"ok": False, "deferred": True, "filename": fname, "source": src_kind})
            continue
        total_raw += len(out_bytes)
        b64 = base64.b64encode(out_bytes).decode("ascii")
        out_items.append({
            "ok": True,
            "case_id": cid,
            "filename": fname,
            "source": src_kind,
            "win_path": str(p),
            "orig_kb": round(len(raw) / 1024.0, 1),
            "sent_kb": round(len(out_bytes) / 1024.0, 1),
            "width": w,
            "height": h,
            "ver": f"{_pst.st_mtime_ns}:{st_size}",
            "data_uri": f"data:image/jpeg;base64,{b64}",
        })
    except Exception as _exc:
        out_items.append({"ok": False, "filename": fname, "source": src_kind, "error": f"PIL decode failed: {str(_exc)[:120]}"})

print(json.dumps({"ok": True, "case_id": cid, "max_width": max_w, "items": out_items}, ensure_ascii=False))
`;

const PY_SEARCH_FTS = `
import json, time
from collections import Counter
sys.path.insert(0, r"D:\\CodexSidecars\\itasca-geolab\\src")
from itasca_geolab.knowledge import fts_store

_SW_FAMILY = {
    "pfc3d": ("pfc3d", "pfc"),
    "pfc2d": ("pfc2d", "pfc"),
    "flac3d": ("flac3d", "flac"),
    "flac2d": ("flac2d", "flac"),
}
q = str(PAYLOAD.get("query") or "").strip()
sw = str(PAYLOAD.get("software") or "").strip().lower() or None
vf = str(PAYLOAD.get("version_family") or "").strip() or None
lim = max(1, min(int(PAYLOAD.get("limit") or 12), 25))
sws = _SW_FAMILY.get(sw, (sw,)) if sw else None
t0 = time.perf_counter()
hits = fts_store.search_fts(
    q,
    softwares=sws,
    version_family=vf,
    exclude_udec=(sw != "udec"),
    exclude_probes=True,
    limit=lim,
) if q else []
ms = round((time.perf_counter() - t0) * 1000.0, 1)
sw_dist = dict(Counter(str(h.get("software") or "unknown") for h in hits))
import math as _fmath
def _f_san(o):
    if isinstance(o, float): return o if _fmath.isfinite(o) else None
    if isinstance(o, dict): return {k: _f_san(v) for k, v in o.items()}
    if isinstance(o, list): return [_f_san(v) for v in o]
    return o
print(json.dumps(_f_san({"ok": True, "query": q, "elapsed_ms": ms, "count": len(hits), "sw_dist": sw_dist, "hits": hits}), ensure_ascii=False, allow_nan=False))
`;

const PY_OPEN_V2_DB_RO = PY_LIST_CASES.slice(
  PY_LIST_CASES.indexOf("def _open_v2_db_ro("),
  PY_LIST_CASES.indexOf("\nif wanted_trace:"),
);

const PY_PARITY_EVOLUTION = `
import json, re, time
from collections import Counter
from datetime import datetime
from pathlib import Path

${PY_OPEN_V2_DB_RO}

base = Path(r"D:\\CodexSidecars\\itasca-mcp")
cases_root = base / "own-library" / "cases"
cfc_dir = base / "own-library" / "parity-bricks" / "cases_feedback"
ledger_p = Path(r"D:\\CodexSidecars\\itasca-geolab\\src\\itasca_geolab\\evolution_ledger.jsonl")

cfc_files = sorted(cfc_dir.glob("CFC-*.json"), key=lambda p: -p.stat().st_mtime) if cfc_dir.is_dir() else []
cfc_names_low = [p.stem.lower() for p in cfc_files]
recent_cfcs = []
for p in cfc_files[:8]:
    try:
        d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        recent_cfcs.append({
            "id": str(d.get("id") or d.get("card_id") or p.stem),
            "title": str(d.get("title") or d.get("case_id") or p.stem)[:72],
            "status": str(d.get("status") or d.get("verdict") or "PASS"),
            "updated": datetime.fromtimestamp(p.stat().st_mtime).strftime("%m-%d %H:%M"),
        })
    except Exception:
        recent_cfcs.append({"id": p.stem, "title": p.stem, "status": "OK", "updated": ""})

lock_scope = ""
lock_p = base / "_state" / "active_owner.lock"
if lock_p.is_file():
    try:
        ld = json.loads(lock_p.read_text(encoding="utf-8"))
        if float(ld.get("expires_at", 0)) > time.time():
            lock_scope = str(ld.get("scope") or "")
    except Exception:
        pass

import math as _pmath
def _p_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and _pmath.isfinite(x)
def _p_sanitize(obj):
    if isinstance(obj, float):
        return obj if _pmath.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _p_sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_p_sanitize(v) for v in obj]
    return obj

matrix = []
if cases_root.is_dir():
    for d in cases_root.iterdir():
        if not d.is_dir() or d.name.startswith(("_", ".")):
            continue
        sp = d / "outputs" / "results_summary.json"
        has_ver = (d / "evidence" / "verifier-audit.md").is_file()
        has_cls = (d / "evidence" / "autoloop-closeout.json").is_file()
        is_locked = lock_scope.endswith("/" + d.name) or lock_scope == d.name
        pdir = d / "outputs" / "plots"
        plots_n = len([p for p in pdir.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg")]) if pdir.is_dir() else 0
        mt = sp.stat().st_mtime if sp.is_file() else d.stat().st_mtime

        peak_mpa, e_gpa, ten_pct, ek_eb_pct, max_err, err_pass = None, None, None, None, None, None
        _p_cnt, _g_cnt = 0, 0
        if sp.is_file():
            try:
                sd = json.loads(sp.read_text(encoding="utf-8", errors="replace"))
                if isinstance(sd, dict):
                    for k in ("peak_stress_mpa", "dry_bts_mpa", "peak_bts_mpa", "ucs_mpa"):
                        if _p_num(sd.get(k)):
                            peak_mpa = round(float(sd[k]), 2)
                            break
                    if _p_num(sd.get("elastic_modulus_gpa")):
                        e_gpa = round(float(sd["elastic_modulus_gpa"]), 2)
                    ct = int(sd["crack_tension"]) if _p_num(sd.get("crack_tension")) else 0
                    cs = int(sd["crack_shear"]) if _p_num(sd.get("crack_shear")) else 0
                    tot = int(sd["crack_total"]) if _p_num(sd.get("crack_total")) else (ct + cs)
                    if tot > 0:
                        ten_pct = round(ct / tot * 100.0, 1)
                    ep = sd.get("energy_partition_final_J") or sd.get("energy_budget") or sd.get("energy_partition")
                    if isinstance(ep, dict):
                        bw = float(ep.get("boundary_work") or 0) if _p_num(ep.get("boundary_work")) else 0.0
                        kn = float(ep.get("kinetic_energy") or 0) if _p_num(ep.get("kinetic_energy")) else 0.0
                        if bw > 0:
                            ek_eb_pct = round(kn / bw * 100.0, 4)
                    errs = []
                    ERR_KEYS = {"bts_rel_err_pct", "ucs_rel_err_pct", "bts_err_vs_exp_pct", "ucs_err_vs_exp_pct", "dry_err_vs_exp_pct", "err_vs_exp_pct", "rel_err_pct", "error_pct", "err_pct", "max_err_pct", "max_rel_err_pct"}
                    SCALE_KEYS = ("n_balls", "ball_count", "n_particles", "zone_count", "n_zones")
                    _scale_acc = [0]
                    def _walk_summary(obj, depth=0):
                        if depth > 4:
                            return
                        if isinstance(obj, dict):
                            for _sk in SCALE_KEYS:
                                if _p_num(obj.get(_sk)):
                                    _scale_acc[0] = max(_scale_acc[0], int(float(obj[_sk])))
                            for k, val in obj.items():
                                kl = str(k).lower()
                                if (kl in ERR_KEYS or kl.endswith(("_err_pct", "_err_vs_exp_pct", "_rel_err_pct"))) and _p_num(val):
                                    errs.append(abs(float(val)))
                                elif isinstance(val, (dict, list)):
                                    _walk_summary(val, depth + 1)
                        elif isinstance(obj, list):
                            for it in obj[:32]:
                                if isinstance(it, (dict, list)):
                                    _walk_summary(it, depth + 1)
                    _walk_summary(sd, 0)
                    _p_cnt = _scale_acc[0]
                    for _gk in ("groups", "conditions", "cases", "sweeps"):
                        if isinstance(sd.get(_gk), (list, dict)):
                            _g_cnt = max(_g_cnt, len(sd[_gk]))
                    err_pass = None
                    if errs:
                        raw_max_err = max(errs)
                        max_err = round(raw_max_err, 2)
                        err_pass = raw_max_err <= 2.0
            except Exception:
                pass
        cid_low = d.name.lower()
        short_tok = cid_low.split("_")[0]
        _tok_re = re.compile(rf"(?:^|[^a-z0-9]){re.escape(short_tok)}(?:[^a-z0-9]|$)") if len(short_tok) >= 3 else None
        has_cfc = any((cid_low in n or (_tok_re is not None and _tok_re.search(n) is not None)) for n in cfc_names_low)
        cls_p = d / "evidence" / "autoloop-closeout.json"
        ver_p = d / "evidence" / "verifier-audit.md"
        closeout_vetoed = False
        if ver_p.is_file():
            try:
                _stv = ver_p.stat()
                if not cls_p.is_file() or _stv.st_mtime >= cls_p.stat().st_mtime - 2.0:
                    _szv = min(_stv.st_size, 1048576)
                    with ver_p.open("rb") as _fhv:
                        _txtv = _fhv.read(_szv).decode("utf-8", errors="replace")
                    _neg_ev_re = re.compile(r"(?:(?:\\b(?:no|none|zero|without|0)\\b\\s+(?:active\\s+|new\\s+|open\\s+)?(?:blocking\\s+fail|blocking|fail))|(?:(?:未出现|未发现|无异常|未发生|零|没有)\\s*[^\\n]{0,12}?blocking\\s+fail))", re.IGNORECASE)
                    _pass_ev_re = re.compile(r"(?:CLOSED\\s*[—–-]+\\s*FULL\\s+PIPELINE\\s+PASS|PASS\\s*[—–-]+\\s*CLEARED\\s+FOR\\s+CLOSEOUT|Full-Pipeline\\s+Audit\\*{0,2}\\s*[:：]\\s*\\*{0,2}\\s*PASS|Audit\\s+Status\\*{0,2}\\s*[:：]\\s*\\*{0,2}\\s*(?:CLOSED|PASS)|FINAL\\s+VERDICT\\*{0,2}\\s*[:：]\\s*\\*{0,2}\\s*PASS)", re.IGNORECASE)
                    _vlines = _txtv.splitlines()
                    _vsecs = re.split(r"(?m)^#{1,3}\\s+", _txtv)
                    _vtail = _vsecs[-1].splitlines() if len(_vsecs) > 1 else (_vlines[-12:] if len(_vlines) > 12 else _vlines)
                    if not (_pass_ev_re.search("\\n".join(_vtail)) and not any("BLOCKING FAIL" in _tl.upper() and not _neg_ev_re.search(_tl) for _tl in _vtail)):
                        for _lnv in _vlines:
                            if "BLOCKING FAIL" in _lnv.upper() and not _neg_ev_re.search(_lnv):
                                closeout_vetoed = True
                                break
            except Exception:
                pass
        stage = "running" if is_locked else ("blocked" if closeout_vetoed else ("closed" if has_cls else ("verified" if has_ver else ("summary" if sp.is_file() else "draft"))))
        matrix.append({
            "case_id": d.name,
            "stage": stage,
            "closeout_vetoed": closeout_vetoed,
            "particles_or_zones": _p_cnt,
            "groups_count": _g_cnt,
            "peak_mpa": peak_mpa,
            "e_gpa": e_gpa,
            "tension_pct": ten_pct,
            "ek_eb_pct": ek_eb_pct,
            "max_err_pct": max_err,
            "err_pass": err_pass,
            "plots": plots_n,
            "has_cfc": has_cfc,
            "mtime": mt,
        })
matrix_total = len(matrix)
matrix_measured_total = sum(1 for r in matrix if r.get("max_err_pct") is not None)
matrix_pass2_total = sum(
    1
    for r in matrix
    if r.get("max_err_pct") is not None
    and (r.get("err_pass") if isinstance(r.get("err_pass"), bool) else float(r["max_err_pct"]) <= 2.0)
)
vetoed_case_ids = [r["case_id"] for r in matrix if r.get("closeout_vetoed")]
matrix.sort(key=lambda r: (r["stage"] != "running", r["max_err_pct"] is None, r["peak_mpa"] is None, -r["mtime"]))
matrix = matrix[:16]

incidents, trig_counts, status_counts = [], Counter(), Counter()
ledger_texts = []
ledger_exists = bool(ledger_p.is_file())
if ledger_exists:
    raw_lines = [l.strip() for l in ledger_p.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
    folded_by_id = {}
    ordered_keys = []
    for _idx, ln in enumerate(raw_lines):
        try:
            row = json.loads(ln)
            if not isinstance(row, dict):
                continue
            iid = str(row.get("incident_id") or "").strip() or f"row-{_idx}"
            tt = str(row.get("trigger_type") or "unknown")
            st_raw = str(row.get("status") or "UNKNOWN").upper()
            prob = str(row.get("problem") or "")
            act = str(row.get("machine_action") or "")
            if prob or act:
                ledger_texts.append(f"{prob}\\n{act}")
            if iid not in folded_by_id:
                ordered_keys.append(iid)
                folded_by_id[iid] = {
                    "id": iid,
                    "ts": str(row.get("timestamp") or "")[:16].replace("T", " "),
                    "case_id": str(row.get("case_id") or ""),
                    "trigger": tt,
                    "status": st_raw,
                    "problem": prob[:140],
                }
            else:
                prev = folded_by_id[iid]
                prev["status"] = st_raw
                if row.get("timestamp"):
                    prev["ts"] = str(row.get("timestamp") or "")[:16].replace("T", " ")
                if row.get("case_id"):
                    prev["case_id"] = str(row.get("case_id"))
                if tt and tt != "human_review":
                    prev["trigger"] = tt
                if prob:
                    prev["problem"] = prob[:140]
        except Exception:
            pass
    for iid in ordered_keys:
        it = folded_by_id[iid]
        trig_counts[it["trigger"]] += 1
        status_counts[it["status"]] += 1
        incidents.append(it)
incidents.reverse()

# Full 13-signature recurrence audit (historical ledger + older cases vs latest 3 real cases)
cluster_audit = {
    "recent3_ids": [], "items": [], "exp_total": 0, "exp_noise": 0, "exp_clean": 0,
    "linter_present": False, "linter_max_rule": None, "import_error": None,
}
try:
    sys.path.insert(0, r"D:\\CodexSidecars\\itasca-geolab\\src")
    from itasca_geolab.code.failure_cluster_ledger import FAILURE_SIGNATURES as _FSIGS
except Exception as _fexc:
    _FSIGS = ()
    cluster_audit["import_error"] = f"{type(_fexc).__name__}: {_fexc}"[:160]
try:
    from itasca_geolab.code.rule_catalog import RULE_CATALOG as _RCAT
    if _RCAT:
        cluster_audit["linter_present"] = True
        cluster_audit["linter_max_rule"] = len(_RCAT)
except Exception:
    try:
        _rnums = []
        for _rf in (
            Path(r"D:\\CodexSidecars\\itasca-geolab\\src\\itasca_geolab\\code\\rea151_linter.py"),
            Path(r"D:\\CodexSidecars\\itasca-geolab\\src\\itasca_geolab\\code\\rea151_rsi_rules.py"),
        ):
            if _rf.is_file():
                _ltxt = _rf.read_text(encoding="utf-8", errors="replace")
                _rnums.extend(int(x) for x in re.findall(r"(?m)^\\s*#\\s*#(\\d{1,2})\\b", _ltxt))
                cluster_audit["linter_present"] = True
        cluster_audit["linter_max_rule"] = max(_rnums) if _rnums else None
    except Exception:
        pass

def _read_head_tail_txt(fp, head_bytes=16384, tail_bytes=32768):
    try:
        sz = fp.stat().st_size
        with fp.open("rb") as fh:
            if sz <= head_bytes + tail_bytes:
                return fh.read(sz).decode("utf-8", errors="replace"), True, False
            head = fh.read(head_bytes).decode("utf-8", errors="replace")
            fh.seek(sz - tail_bytes)
            tail = fh.read(tail_bytes).decode("utf-8", errors="replace")
            return head + "\\n" + tail, True, True
    except Exception:
        return "", False, False

if _FSIGS:
    hist_c, rec_c = Counter(), Counter()
    for lt in ledger_texts:
        for sig_name, pat, _ in _FSIGS:
            if pat.search(lt):
                hist_c[sig_name] += 1
    real_dirs = []
    if cases_root.is_dir():
        for d in cases_root.iterdir():
            try:
                if not d.is_dir() or d.name.startswith(("_", ".")):
                    continue
                dl = d.name.lower()
                if any(k in dl for k in ("e2e", "smoke", "cmp_", "cmp-", "dryrun", "probe", "test_")):
                    continue
                sp = d / "outputs" / "results_summary.json"
                mt = sp.stat().st_mtime if sp.is_file() else d.stat().st_mtime
                real_dirs.append((mt, d))
            except OSError:
                continue
    real_dirs.sort(key=lambda x: -x[0])
    recent3 = [d for _, d in real_dirs[:3]]
    older = [d for _, d in real_dirs[3:12]]
    cluster_audit["recent3_ids"] = [d.name for d in recent3]
    recent_unreadable = 0
    recent_truncated = 0
    _NEG_LINE_RE = re.compile(r"(?:\\b(?:no|none|zero|without)\\b|未出现|未发现|无异常|未发生|\\b0\\s+(?:degraded|ae|error|fail))", re.IGNORECASE)
    rec_hits = {}
    _v2_jobs_dir = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\jobs")
    _v2_case_jobs = {}
    _v2_db_audit = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\v2-workflow.sqlite3")
    if _v2_db_audit.is_file():
        _cona = None
        try:
            _cona, _ = _open_v2_db_ro(_v2_db_audit)
            if _cona is not None:
                for _jcid, _jjid in _cona.execute("SELECT case_id, job_id FROM jobs WHERE case_id != '' ORDER BY updated_at DESC LIMIT 160").fetchall():
                    _v2_case_jobs.setdefault(str(_jcid), []).append(str(_jjid))
        except Exception:
            pass
        finally:
            if _cona is not None:
                try:
                    _cona.close()
                except Exception:
                    pass
    def _scan_case_dir(cdir, counter, hit_map=None):
        sources = []
        had_unreadable = False
        had_truncated = False
        va = cdir / "evidence" / "verifier-audit.md"
        if va.is_file():
            txt, ok, trunc = _read_head_tail_txt(va, 8192, 16384)
            if ok:
                # Only surface explicit BLOCKING FAIL lines from verifier-audit.md; skip routine checklist prose
                bf_only = "\\n".join(ln for ln in txt.splitlines() if "BLOCKING FAIL" in ln)
                if bf_only:
                    sources.append(("verifier-audit.md", bf_only))
                had_truncated = had_truncated or trunc
            else:
                had_unreadable = True
        logs = []
        seen_logs = set()
        for pat in ("outputs/sim/trials*/**/*.log", "outputs/**/*.log", "logs/**/*.log", "*.log"):
            for lp in cdir.glob(pat):
                try:
                    if lp.is_file():
                        lk = str(lp.resolve()).lower()
                        if lk in seen_logs:
                            continue
                        seen_logs.add(lk)
                        logs.append((lp.stat().st_mtime, lp))
                except OSError:
                    continue
        if not logs:
            _jids = list(_v2_case_jobs.get(cdir.name, []))
            _v2mp = cdir / "outputs" / "v2_manifest.json"
            if _v2mp.is_file():
                try:
                    _v2md = json.loads(_v2mp.read_text(encoding="utf-8", errors="replace"))
                    for _rn in (_v2md.get("runs") or []) if isinstance(_v2md, dict) else []:
                        if isinstance(_rn, dict) and _rn.get("job_id") and str(_rn["job_id"]) not in _jids:
                            _jids.append(str(_rn["job_id"]))
                except Exception:
                    pass
            for _jid in _jids[:8]:
                _jd = _v2_jobs_dir / _jid
                if not _jd.is_dir():
                    continue
                for lp in _jd.glob("*.log"):
                    try:
                        if lp.is_file():
                            lk = str(lp.resolve()).lower()
                            if lk not in seen_logs:
                                seen_logs.add(lk)
                                logs.append((lp.stat().st_mtime, lp))
                    except OSError:
                        continue
        if logs:
            logs.sort(key=lambda x: -x[0])
            _MAX_LOGS = 12
            if len(logs) > _MAX_LOGS:
                had_truncated = True
            read_cnt = 0
            for _, lp in logs[:_MAX_LOGS]:
                txt, ok, trunc = _read_head_tail_txt(lp, 16384, 32768)
                if ok:
                    sources.append((lp.name, txt))
                    read_cnt += 1
                    had_truncated = had_truncated or trunc
                else:
                    had_unreadable = True
            if read_cnt == 0:
                had_unreadable = True
        else:
            had_unreadable = True
        if sources:
            case_short = cdir.name.split("_")[0]
            for sig_name, pat, _ in _FSIGS:
                matched_ev = None
                for fname, txt in sources:
                    for raw_ln in txt.splitlines():
                        if pat.search(raw_ln) and not _NEG_LINE_RE.search(raw_ln):
                            matched_ev = f"{case_short}/{fname}: {raw_ln.strip()[:90]}"
                            break
                    if matched_ev:
                        break
                if matched_ev:
                    counter[sig_name] += 1
                    if hit_map is not None:
                        hit_map.setdefault(sig_name, []).append(matched_ev)
        return had_unreadable, had_truncated
    for d in older:
        _scan_case_dir(d, hist_c)
    for d in recent3:
        _hu, _ht = _scan_case_dir(d, rec_c, rec_hits)
        if _hu:
            recent_unreadable += 1
        if _ht:
            recent_truncated += 1
    cluster_audit["recent_unreadable"] = recent_unreadable
    cluster_audit["recent_truncated"] = recent_truncated
    items = []
    for sig_name, _, fix_hint in _FSIGS:
        hc, rc = int(hist_c.get(sig_name, 0)), int(rec_c.get(sig_name, 0))
        if hc == 0 and rc == 0:
            continue
        verdict = "recurring" if rc > 0 else ("unverified" if (recent_unreadable > 0 or len(recent3) < 3) else "resolved")
        items.append({
            "sig": sig_name,
            "hist": hc,
            "recent3": rc,
            "verdict": verdict,
            "hint": fix_hint[:90],
            "hits": rec_hits.get(sig_name, [])[:3],
        })
    items.sort(key=lambda x: (0 if x["verdict"] == "recurring" else (1 if x["verdict"] == "unverified" else 2), -x["recent3"], -x["hist"]))
    cluster_audit["items"] = items[:16]

exp_p = Path(r"D:\\CodexSidecars\\itasca-mcp\\local-overlay\\knowledge\\records\\experience_log.jsonl")
if exp_p.is_file():
    try:
        etot, enoise = 0, 0
        for ln in exp_p.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            etot += 1
            try:
                er = json.loads(ln)
                t_low = str(er.get("title") or "").strip().lower()
                sw_low = str(er.get("software") or "").strip().lower()
                if "contract probe" in t_low or t_low.startswith("smoke") or (sw_low == "unknown" and "probe" in t_low):
                    enoise += 1
            except Exception:
                pass
        cluster_audit["exp_total"] = etot
        cluster_audit["exp_noise"] = enoise
        cluster_audit["exp_clean"] = max(0, etot - enoise)
    except Exception:
        pass

# Structured Admission Decision Log summary (strictly separated from .log cluster_audit)
admission_summary = {
    "log_exists": False, "total_evals": 0, "deny_cnt": 0, "warn_cnt": 0,
    "dryrun_cnt": 0, "allow_cnt": 0, "top_intercepts": [], "recent_decisions": [],
}
_dlog_p = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\decision_logs.jsonl")
if _dlog_p.is_file():
    admission_summary["log_exists"] = True
    try:
        _dl_lines = _dlog_p.read_text(encoding="utf-8", errors="replace").splitlines()[-500:]
    except Exception:
        _dl_lines = []
        admission_summary["read_error"] = True
    _icount = Counter()
    _isig = {}
    _rec_dec = []
    for _ln in _dl_lines:
        if not _ln.strip():
            continue
        try:
            _dr = json.loads(_ln)
            if not isinstance(_dr, dict):
                continue
            _vd = str(_dr.get("verdict") or "").upper()
            _rid = str(_dr.get("rule_id") or "")[:80]
            _sig = str(_dr.get("cluster_sig") or "")[:64]
            _ts_s = str(_dr.get("ts") or "")[:19]
            _tid_s = str(_dr.get("trace_id") or "")[:64]
            _prod_s = str(_dr.get("product") or "")[:24]
        except Exception:
            continue
        admission_summary["total_evals"] += 1
        if _vd == "DENY":
            admission_summary["deny_cnt"] += 1
        elif _vd == "WARN":
            admission_summary["warn_cnt"] += 1
        elif _vd == "DRYRUN":
            admission_summary["dryrun_cnt"] += 1
        elif _vd == "ALLOW":
            admission_summary["allow_cnt"] += 1
        if _vd in ("DENY", "WARN", "DRYRUN") and _rid:
            _icount[(_rid, _vd)] += 1
            _isig[(_rid, _vd)] = _sig
        _rec_dec.append({
            "ts": _ts_s,
            "trace_id": _tid_s,
            "rule_id": _rid,
            "verdict": _vd,
            "product": _prod_s,
        })
    admission_summary["top_intercepts"] = [
        {"rule_id": k[0], "verdict": k[1], "sig": _isig.get(k, ""), "count": v}
        for k, v in _icount.most_common(6)
    ]
    admission_summary["recent_decisions"] = list(reversed(_rec_dec[-6:]))

_auto_rules_p = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\rsi_rules_auto.json")
_rsi_policy_p = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\v2-supervisor\\rsi_policy.json")
_approved_held_map = {}
if _rsi_policy_p.is_file():
    try:
        _rpol = json.loads(_rsi_policy_p.read_text(encoding="utf-8", errors="replace"))
        if isinstance(_rpol, dict):
            _ah = _rpol.get("approved_held")
            if isinstance(_ah, dict):
                for _rk, _rv in _ah.items():
                    _lv = str(_rv or "").strip().lower()
                    if _lv in ("dryrun", "warn"):
                        _approved_held_map[str(_rk)] = _lv
            for _rk, _rv in _rpol.items():
                if _rk != "approved_held" and isinstance(_rv, str):
                    _lv = _rv.strip().lower()
                    if _lv in ("dryrun", "warn"):
                        _approved_held_map.setdefault(str(_rk), _lv)
    except Exception:
        pass
_auto_out = []
if _auto_rules_p.is_file():
    try:
        _ard = json.loads(_auto_rules_p.read_text(encoding="utf-8", errors="replace"))
        _now_ar = time.time()
        for _ar in (_ard.get("rules") or []) if isinstance(_ard, dict) else []:
            if not isinstance(_ar, dict):
                continue
            try:
                _m = _ar.get("metrics") if isinstance(_ar.get("metrics"), dict) else {}
                _cd = _ar.get("cooldown_until")
                _sh = _m.get("submit_hits")
                _fe = _m.get("formal_evals")
                _fr = _m.get("fail_ratio")
                _rid = str(_ar.get("rule_id") or "")[:64]
                _src_cases = [str(x)[:48] for x in (_ar.get("source_cases") or [])[:8]] if isinstance(_ar.get("source_cases"), list) else []
                _auto_out.append({
                    "rule_id": _rid,
                    "cluster_sig": str(_ar.get("cluster_sig") or "")[:48],
                    "stage": str(_ar.get("stage") or "dryrun").lower(),
                    "admission_state": str(_ar.get("admission_state") or "").upper(),
                    "source_cases": _src_cases,
                    "approved_target": _approved_held_map.get(_rid, ""),
                    "submit_hits": int(_sh) if _p_num(_sh) else 0,
                    "formal_evals": int(_fe) if _p_num(_fe) else 0,
                    "fail_ratio": float(_fr) if _p_num(_fr) else 0.0,
                    "in_cooldown": bool(_p_num(_cd) and _now_ar < float(_cd)),
                })
            except Exception:
                continue
    except Exception:
        pass
admission_summary["auto_rules"] = _auto_out[:12]

_ppc_dir = base / "own-library" / "parity-bricks" / "papers"
ppc_cards = []
if _ppc_dir.is_dir():
    for _pp in sorted(_ppc_dir.glob("PPC-*.json"), key=lambda p: -p.stat().st_mtime)[:40]:
        try:
            _pd = json.loads(_pp.read_text(encoding="utf-8", errors="replace"))
            if not isinstance(_pd, dict):
                continue
            _params = _pd.get("parameters") if isinstance(_pd.get("parameters"), dict) else {}
            _lp = _pd.get("last_promotion") if isinstance(_pd.get("last_promotion"), dict) else {}
            _raw_gc = _params.get("grade_C_missing_calibrate")
            if not isinstance(_raw_gc, list):
                _raw_gc = _params.get("grade_C_calibrated") if isinstance(_params.get("grade_C_calibrated"), list) else []
            _gc_cal = sum(1 for _sl in _raw_gc if isinstance(_sl, dict) and str(_sl.get("status") or "").lower() in ("calibrated", "provisional_calibrated"))
            _raw_cid = str(_pd.get("case_id") or _lp.get("case_pid") or "").strip()
            if _raw_cid.lower().startswith("urn:itasca:case:"):
                _raw_cid = _raw_cid[16:]
            elif _raw_cid.lower().startswith("urn:itasca:work:"):
                _raw_cid = _raw_cid[16:]
            ppc_cards.append({
                "card_id": str(_pd.get("card_id") or _pd.get("paper_id") or _pp.stem)[:64],
                "title": str(_pd.get("title") or _pp.stem)[:180],
                "case_id": _raw_cid[:64],
                "parent_case_id": str(_pd.get("parent_case_id") or _pd.get("base_case_id") or "")[:64],
                "derived_from": str(_pd.get("derived_from") or "")[:64],
                "last_promotion": {"case_pid": str(_lp.get("case_pid") or "")[:64]} if _lp else None,
                "evidence_status": str(_pd.get("evidence_status") or "extracted_unverified")[:40],
                "grade_c_total": len(_raw_gc),
                "grade_c_calibrated": _gc_cal,
            })
        except Exception:
            continue

# 6-Pool Remote Asset Catalog & ERRATA / PRESET / CONTRAST items for Promotion Gate
_req_pool = str(PAYLOAD.get("pool") or "").strip().upper()
_pb_root = base / "own-library" / "parity-bricks"
_prov_used_hits = Counter()
_m7_items = []
_latest_delta = {"case_id": "", "ts_ms": 0, "added_count": 0, "items": []}
if cases_root.is_dir():
    for _cd in sorted(cases_root.iterdir(), key=lambda p: -p.stat().st_mtime):
        if not _cd.is_dir() or _cd.name.startswith(("_", ".")):
            continue
        _rc_p = _cd / "ro-crate-metadata.json"
        _cls_p = _cd / "evidence" / "autoloop-closeout.json"
        _used_n, _der_n = 0, 0
        if _rc_p.is_file():
            try:
                _rcg = json.loads(_rc_p.read_text(encoding="utf-8", errors="replace")).get("@graph") or []
                for _nd in _rcg:
                    if not isinstance(_nd, dict) or _nd.get("@id") not in ("./", "#activity-closeout"):
                        continue
                    for _u in (_nd.get("prov:used") or []) if isinstance(_nd.get("prov:used"), list) else []:
                        _uid = str(_u.get("@id") if isinstance(_u, dict) else _u or "").strip()
                        if _uid:
                            _prov_used_hits[_uid] += 1
                            _used_n += 1
                    for _dv in (_nd.get("prov:wasDerivedFrom") or []) if isinstance(_nd.get("prov:wasDerivedFrom"), list) else []:
                        if _dv:
                            _der_n += 1
            except Exception:
                pass
        _cls_acc = False
        if _cls_p.is_file():
            try:
                _cdj = json.loads(_cls_p.read_text(encoding="utf-8", errors="replace"))
                if isinstance(_cdj, dict):
                    _cls_acc = bool(_cdj.get("accepted") is True or str(_cdj.get("status") or "").lower() in ("closed", "pass", "passed"))
                    _cls_mt = int(_cls_p.stat().st_mtime * 1000)
                    _rcpts = [r for r in (_cdj.get("writeback_receipts") or []) if isinstance(r, dict) and r.get("record_id") and str(r.get("status") or "").upper() != "SKIPPED"]
                    if _cls_acc and _rcpts and _cls_mt > _latest_delta["ts_ms"]:
                        _latest_delta = {
                            "case_id": _cd.name,
                            "ts_ms": _cls_mt,
                            "added_count": len(_rcpts),
                            "items": [str(r.get("record_id"))[:56] for r in _rcpts[:6]],
                        }
            except Exception:
                pass
        if _rc_p.is_file() or _cls_p.is_file():
            _mt_m7 = int((_cls_p if _cls_p.is_file() else _rc_p).stat().st_mtime * 1000)
            _m7_items.append({
                "id": f"ROCRATE-{_cd.name}"[:64],
                "subpool": "ro-crate",
                "title": f"{_cd.name} (used={_used_n}, derived={_der_n})",
                "tier": "PROMOTED" if _cls_acc else "HELD",
                "evidence_tier": "closeout_verified" if _cls_acc else "legacy_crate",
                "case_id": _cd.name[:48],
                "hits": _prov_used_hits.get(f"ROCRATE-{_cd.name}", 0),
                "mtime_ms": _mt_m7,
            })

def _norm_promo_state(raw_stage, raw_tier=""):
    s = str(raw_stage or "").strip().upper()
    t = str(raw_tier or "").strip().upper()
    if s in ("DEMOTED", "REJECTED", "REVOKED") or t == "DEMOTED":
        return "DEMOTED"
    if s in ("PROMOTED", "SILVER", "GOLD", "VERIFIED", "ACCEPTED", "VERIFIED_ON_CASE") or t in ("SILVER", "GOLD", "PROMOTED"):
        return "PROMOTED"
    if s in ("WATCH", "PROVISIONAL", "SINGLE_CASE_PROVISIONAL", "WARN") or t == "WATCH":
        return "WATCH"
    return "HELD"

def _scan_pb_dir(sub_dir, subpool_name):
    out = []
    if not sub_dir.is_dir():
        return out
    for _fp in sorted(sub_dir.glob("*.json"), key=lambda p: -p.stat().st_mtime):
        if _fp.name.lower() in ("index.json", "manifest.json", "catalog.json"):
            continue
        try:
            _jd = json.loads(_fp.read_text(encoding="utf-8", errors="replace"))
            if not isinstance(_jd, dict):
                continue
            _iid = str(_jd.get("errata_id") or _jd.get("preset_id") or _jd.get("contrast_id") or _jd.get("prior_id") or _jd.get("bundle_id") or _jd.get("probe_id") or _jd.get("card_id") or _jd.get("paper_id") or _jd.get("brick_id") or _jd.get("id") or _fp.stem)[:64]
            _lp = _jd.get("last_promotion") if isinstance(_jd.get("last_promotion"), dict) else {}
            _cid = str(_jd.get("case_id") or _jd.get("source_case_id") or _lp.get("case_pid") or "").strip()
            if _cid.lower().startswith("urn:itasca:case:") or _cid.lower().startswith("urn:itasca:work:"):
                _cid = _cid[16:]
            _ev_tier = str(_jd.get("evidence_tier") or _jd.get("tier") or _jd.get("evidence_status") or _jd.get("admission_stage") or "unknown")[:32]
            _adm = str(_jd.get("admission_stage") or _jd.get("evidence_status") or _jd.get("tier") or "")[:32]
            out.append({
                "id": _iid,
                "subpool": subpool_name,
                "title": str(_jd.get("title") or _jd.get("study_preset") or _cid or _fp.stem)[:180],
                "tier": _norm_promo_state(_adm, _ev_tier),
                "evidence_tier": _ev_tier,
                "severity": str(_jd.get("severity") or "")[:36],
                "admission_stage": _adm,
                "case_id": _cid[:48],
                "parent_case_id": str(_jd.get("parent_case_id") or _jd.get("base_case_id") or "")[:48],
                "derived_from": str(_jd.get("derived_from") or "")[:48],
                "hits": int(_prov_used_hits.get(_iid, 0)),
                "mtime_ms": int(_fp.stat().st_mtime * 1000),
            })
        except Exception:
            continue
    return out

_errata_items = _scan_pb_dir(_pb_root / "errata", "errata")
_preset_items = _scan_pb_dir(_pb_root / "presets", "presets")
_contrast_items = _scan_pb_dir(_pb_root / "contrast", "contrast")

_m2_items = (
    _scan_pb_dir(_pb_root / "theory", "theory")
    + _errata_items
    + _scan_pb_dir(_pb_root / "theory_bundles", "theory_bundles")
    + _scan_pb_dir(_pb_root / "papers", "papers")
)
_m3_items = (
    _scan_pb_dir(_pb_root / "cases_feedback", "cases_feedback")
    + _scan_pb_dir(_pb_root / "sim", "sim")
    + _scan_pb_dir(_pb_root / "sim_slots", "sim_slots")
)
_m4_items = (
    _scan_pb_dir(_pb_root / "monitor_priors", "monitor_priors")
    + _scan_pb_dir(_pb_root / "monitor_probes", "monitor_probes")
)
_m6_rsi_items = [
    {
        "id": ar["rule_id"],
        "subpool": "rsi_rules_auto",
        "title": f"{ar['rule_id']} ({ar['cluster_sig']})" if ar.get("cluster_sig") else ar["rule_id"],
        "tier": "DEMOTED" if ar.get("in_cooldown") else ("PROMOTED" if ar.get("stage") == "deny" else ("WATCH" if ar.get("stage") == "warn" else "HELD")),
        "evidence_tier": f"rsi_{ar.get('stage', 'dryrun')}",
        "case_id": "",
        "hits": int(ar.get("submit_hits") or 0),
        "mtime_ms": int(time.time() * 1000),
    }
    for ar in _auto_out
]
_m6_evo_items = [
    {
        "id": str(inc.get("id") or "")[:48],
        "subpool": "evolution_ledger",
        "title": str(inc.get("problem") or inc.get("trigger") or inc.get("id") or "")[:180],
        "tier": _norm_promo_state(inc.get("status")),
        "evidence_tier": str(inc.get("status") or "UNKNOWN")[:24],
        "case_id": str(inc.get("case_id") or "")[:48],
        "hits": 0,
        "mtime_ms": 0,
    }
    for inc in incidents[:30]
]
_m6_items = _contrast_items + _m6_rsi_items + _m6_evo_items

def _summarize_pool(pid, label, items):
    sub_cnt = Counter(it["subpool"] for it in items)
    promo_cnt = Counter(it["tier"] for it in items)
    sorted_it = sorted(items, key=lambda x: (-x.get("hits", 0), -x.get("mtime_ms", 0)))
    return {
        "id": pid,
        "label": label,
        "host": "win",
        "count": len(items),
        "subpools": dict(sub_cnt),
        "promo_counts": {k: int(promo_cnt.get(k, 0)) for k in ("PROMOTED", "WATCH", "HELD", "DEMOTED")},
        "intake_hits": sum(int(x.get("hits", 0)) for x in items),
        "latest_mtime_ms": max([int(x.get("mtime_ms", 0)) for x in items] or [0]),
        "top_items": sorted_it[:5],
    }

_remote_pools = {
    "M1": ("指令母版", _preset_items),
    "M2": ("理论与勘误", _m2_items),
    "M3": ("脚本与槽位", _m3_items),
    "M4": ("监控与探针", _m4_items),
    "M6": ("经验与对照", _m6_items),
    "M7": ("结案归档", _m7_items),
}
_remote_pool_summaries = [_summarize_pool(k, lbl, its) for k, (lbl, its) in _remote_pools.items()]
_pool_offset = max(0, int(PAYLOAD.get("pool_offset") or 0))
_pool_limit = max(10, min(500, int(PAYLOAD.get("pool_limit") or 120)))
_pool_detail = None
if _req_pool in _remote_pools:
    _lbl, _its = _remote_pools[_req_pool]
    _sorted_all = sorted(_its, key=lambda x: (-x.get("hits", 0), -x.get("mtime_ms", 0)))
    _slice = _sorted_all[_pool_offset : _pool_offset + _pool_limit]
    _pool_detail = {
        "pool_id": _req_pool,
        "label": _lbl,
        "host": "win",
        "total": len(_sorted_all),
        "offset": _pool_offset,
        "limit": _pool_limit,
        "has_more": (_pool_offset + len(_slice)) < len(_sorted_all),
        "items": _slice,
    }

_latest_case_whitebox = None
if cases_root.is_dir():
    try:
        _wb_dirs = [
            _cd for _cd in cases_root.iterdir()
            if _cd.is_dir() and not _cd.name.startswith(("_", "."))
        ]
        _wb_dirs.sort(key=lambda p: -p.stat().st_mtime)
        if _wb_dirs:
            _lcd = _wb_dirs[0]
            _lcid = _lcd.name
            _wb_th = (_lcd / "outputs" / "theory" / "theory_spec.json").is_file() or (_lcd / "outputs" / "theory" / "derivation_card.md").is_file()
            _wb_as = (_lcd / "outputs" / "code" / "assembly_manifest.json").is_file() or (_lcd / "outputs" / "assembly_manifest.json").is_file()
            _wb_pr = (_lcd / "outputs" / "monitor" / "probe_manifest.json").is_file() or (_lcd / "outputs" / "probes_manifest.json").is_file() or (_lcd / "outputs" / "monitor_probes.json").is_file()
            _wb_pp = (_lcd / "outputs" / "plot_plan.json").is_file()
            _rm_man = Path(r"D:\\CodexSidecars\\itasca-geolab\\runtime\\roadmaps") / _lcid / "manifest.json"
            _has_flow = (_lcd / "outputs" / "plots").is_dir() and any(
                "flow" in p.name.lower() for p in (_lcd / "outputs" / "plots").iterdir() if p.is_file()
            )
            _wb_cards = {"theory": _wb_th, "assembly": _wb_as, "probes": _wb_pr, "plot_plan": _wb_pp}
            _latest_case_whitebox = {
                "case_id": _lcid[:64],
                "updated": time.strftime("%m-%d %H:%M", time.localtime(_lcd.stat().st_mtime)),
                "cards": _wb_cards,
                "lit_count": sum(1 for _v in _wb_cards.values() if _v),
                "roadmap_available": bool(_rm_man.is_file() or _has_flow),
            }
    except Exception:
        pass

print(json.dumps(_p_sanitize({
    "ok": True,
    "ts": time.strftime("%H:%M:%S"),
    "matrix": matrix,
    "matrix_total": matrix_total,
    "matrix_measured_total": matrix_measured_total,
    "matrix_pass2_total": matrix_pass2_total,
    "vetoed_case_ids": vetoed_case_ids,
    "cfc_total": len(cfc_files),
    "recent_cfcs": recent_cfcs,
    "ppc_cards": ppc_cards,
    "errata_items": _errata_items[:36],
    "preset_items": _preset_items[:24],
    "contrast_items": _contrast_items[:24],
    "remote_pools": _remote_pool_summaries,
    "prov_used_hits": dict(_prov_used_hits),
    "latest_delta": _latest_delta,
    "latest_case_whitebox": _latest_case_whitebox,
    "pool_detail": _pool_detail,
    "ledger_exists": ledger_exists,
    "incident_total": len(incidents),
    "status_counts": dict(status_counts),
    "cluster_audit": cluster_audit,
    "admission_summary": admission_summary,
    "trigger_dist": [{"trigger": k, "count": v} for k, v in trig_counts.most_common(8)],
    "recent_incidents": incidents[:18],
}), ensure_ascii=False, allow_nan=False))
`;

const LOCAL_AGENTS_CACHE_TTL_MS = 3000;
let localAgentsCache = { at: 0, scope: "", data: null };

function probeLocalAgents(lockScope = "") {
  const scopeStr = String(lockScope || "");
  const nowMs = Date.now();
  if (localAgentsCache.data && localAgentsCache.scope === scopeStr && nowMs - localAgentsCache.at < LOCAL_AGENTS_CACHE_TTL_MS) {
    return localAgentsCache.data;
  }
  const t0 = performance.now();
  if (!_DatabaseSync) {
    return { ok: false, observed_at: nowMs, probe_ms: 0, active_count: 0, default_root_id: "", roots: [], error: "node:sqlite unavailable" };
  }
  const convDir = path.join(AGY_DATA_DIR, "conversations");
  const codexDir = typeof CODEX_DATA_DIR === "string" ? CODEX_DATA_DIR : "";
  const hasConvDir = fsSync.existsSync(convDir);
  const hasCodexDir = Boolean(codexDir && fsSync.existsSync(codexDir));
  if (!hasConvDir && !hasCodexDir) {
    const emptyRes = { ok: true, observed_at: nowMs, probe_ms: 0, active_count: 0, default_root_id: "", roots: [] };
    localAgentsCache = { at: nowMs, scope: scopeStr, data: emptyRes };
    return emptyRes;
  }

  const lockCaseId = scopeStr ? scopeStr.split(/[\\/]/).pop() || "" : "";
  const lockCaseShort = extractCaseShortCode(lockCaseId);
  const cutoffMs = nowMs - 24 * 3600 * 1000;

  const scanned = hasConvDir ? scanConversationCandidates(convDir, { cutoffMs, limit: 0 }) : { files: [], error: "" };
  if (scanned.error && !hasCodexDir) {
    return { ok: false, observed_at: nowMs, probe_ms: Math.round(performance.now() - t0), active_count: 0, default_root_id: "", roots: [], error: scanned.error };
  }
  const candidates = scanned.files || [];

  const parsedNodes = [];
  for (const cand of candidates) {
    const opened = safeOpenReadonlyConvDb(cand.dbPath, _DatabaseSync);
    if (!opened.db) continue;
    const db = opened.db;
    try {
      const tmbRow = db.prepare("SELECT data FROM trajectory_metadata_blob WHERE id='main'").get();
      const tmb = parseTrajectoryMetadataBlob(tmbRow?.data);
      if (tmb.unknownSchema) continue;

      const headRows = db.prepare("SELECT idx, step_type, status, metadata, step_payload FROM steps ORDER BY idx DESC LIMIT 3").all();
      if (!headRows.length) continue;

      const stepCount = Number(headRows[0].idx) + 1;
      let lastTsSec = 0;
      for (const hr of headRows) {
        const ts = collectMaxProtoTimestamp(hr.metadata);
        if (ts > lastTsSec) {
          lastTsSec = ts;
          break;
        }
      }
      if (!lastTsSec) lastTsSec = Math.floor(cand.mtimeMs / 1000);
      const ageSec = Math.max(0, Math.floor(nowMs / 1000) - lastTsSec);
      const isFresh = ageSec <= 24 * 3600;
      const lastRows = isFresh ? db.prepare("SELECT idx, step_type, status, metadata, step_payload FROM steps ORDER BY idx DESC LIMIT 12").all() : headRows;

      let hasActiveTail = false;
      const tailLatestStatus = Number(lastRows[0].status || 0);
      let latestTool = null;
      let focus = "";
      let stepsList = [];
      let caseMatched = false;
      const caseHintSet = new Set();

      const tailWindow = lastRows.slice(0, 6);
      for (const row of tailWindow) {
        const st = Number(row.status || 0);
        let parsedCall = null;
        if (Number(row.step_type) === 132 && row.step_payload) {
          parsedCall = parseToolCallStep(row.step_payload);
          if (parsedCall?.caseHintText) {
            for (const ch of extractCaseHintsFromText(parsedCall.caseHintText, 4)) caseHintSet.add(ch);
            if (matchesCaseHint(parsedCall.caseHintText, lockCaseId, lockCaseShort)) {
              caseMatched = true;
            }
          }
        }
        if (ageSec <= 1800 && (st === 1 || st === 2 || st === 8) && parsedCall?.kind !== "schedule") {
          hasActiveTail = true;
        }
        if (parsedCall) {
          if (parsedCall.kind === "focus" && !focus && parsedCall.focus) focus = parsedCall.focus;
          if (parsedCall.kind === "steps" && !stepsList.length && parsedCall.steps.length) stepsList = parsedCall.steps;
          if (!latestTool && parsedCall.kind !== "focus" && parsedCall.kind !== "steps") {
            latestTool = { name: parsedCall.toolName, summary: parsedCall.summary };
          }
        }
      }

      if (isFresh && (!focus || !stepsList.length || (!caseMatched && lockCaseId) || caseHintSet.size === 0)) {
        const recentTools = db.prepare("SELECT step_payload FROM steps WHERE step_type=132 ORDER BY idx DESC LIMIT 60").all();
        for (const r of recentTools) {
          if (!r.step_payload) continue;
          const pc = parseToolCallStep(r.step_payload);
          if (!pc) continue;
          if (!focus && pc.kind === "focus" && pc.focus) focus = pc.focus;
          if (!stepsList.length && pc.kind === "steps" && pc.steps.length) stepsList = pc.steps;
          if (!latestTool && pc.kind !== "focus" && pc.kind !== "steps") {
            latestTool = { name: pc.toolName, summary: pc.summary };
          }
          if (pc.caseHintText) {
            if (caseHintSet.size < 4) {
              for (const ch of extractCaseHintsFromText(pc.caseHintText, 4)) {
                caseHintSet.add(ch);
                if (caseHintSet.size >= 4) break;
              }
            }
            if (!caseMatched && lockCaseId && matchesCaseHint(pc.caseHintText, lockCaseId, lockCaseShort)) {
              caseMatched = true;
            }
          }
          if (focus && stepsList.length && (caseMatched || !lockCaseId) && caseHintSet.size >= 2) break;
        }
      }

      let hasScheduledCron = false;
      if (!hasActiveTail) {
        const schedRows = db.prepare("SELECT step_payload FROM steps WHERE step_type=132 AND status=2 ORDER BY idx DESC LIMIT 3").all();
        for (const sr of schedRows) {
          const pc = sr.step_payload ? parseToolCallStep(sr.step_payload) : null;
          if (pc?.kind === "schedule") {
            hasScheduledCron = true;
            break;
          }
        }
      }

      const state = hasActiveTail ? "running" : hasScheduledCron ? "scheduled" : "idle";
      const stateLabel =
        state === "running"
          ? (tailLatestStatus === 8 ? "思考生成中" : "执行中")
          : state === "scheduled"
            ? "定时巡检待命"
            : "待命";

      const isSub = Boolean(tmb.parentId && tmb.parentId !== cand.cid) || Boolean(tmb.rootId && tmb.rootId !== cand.cid) || Boolean(tmb.role);
      const title = isSub ? (tmb.role || tmb.typeName || cand.cid.slice(0, 8)) : (readAnnotationTitle(AGY_DATA_DIR, cand.cid) || `会话 ${cand.cid.slice(0, 8)}`);
      for (const ch of extractCaseHintsFromText(`${title} ${focus}`, 4)) {
        if (caseHintSet.size >= 4) break;
        caseHintSet.add(ch);
      }
      if (!caseMatched && lockCaseId && matchesCaseHint(`${title} ${focus}`, lockCaseId, lockCaseShort)) {
        caseMatched = true;
      }

      const genSummary = isFresh ? readDbGenSummary(db) : null;

      parsedNodes.push({
        id: cand.cid,
        short_id: cand.cid.slice(0, 8),
        is_sub: isSub,
        parent_id: tmb.parentId || "",
        root_id: tmb.rootId || "",
        title,
        role: tmb.role || "",
        type_name: tmb.typeName || "",
        model_opt: tmb.modelOpt || "",
        current_model: genSummary?.current_model || "",
        current_effort: genSummary?.current_effort || "",
        state,
        state_label: stateLabel,
        age_s: ageSec,
        age_label: formatAgeLabel(ageSec),
        last_ts_sec: lastTsSec,
        step_count: stepCount,
        matches_lock: caseMatched,
        case_hints: Array.from(caseHintSet).slice(0, 4),
        focus,
        steps: stepsList,
        latest_tool: latestTool,
      });
    } catch {
      continue;
    } finally {
      try { db.close(); } catch {}
    }
  }

  const ACTIVE_AGE_CAP_S = 1800;
  const nodeById = new Map(parsedNodes.map((n) => [n.id, n]));
  const rootById = new Map();
  for (const n of parsedNodes) {
    if (!n.is_sub) {
      rootById.set(n.id, { ...n, depth: 0, subagents: [], tree_last_ts: n.last_ts_sec, has_running: n.state === "running" && n.age_s <= ACTIVE_AGE_CAP_S });
    }
  }
  // Attach subagents strictly by explicit parent/root UUID chain (preserving multi-level depth, zero cross-conversation mixing!)
  for (const n of parsedNodes) {
    if (!n.is_sub) continue;
    let cur = n;
    let hops = 0;
    let ownerId = "";
    const seen = new Set([n.id]);
    while (cur && hops < 8) {
      const pid = cur.parent_id;
      if (pid && rootById.has(pid)) {
        ownerId = pid;
        hops++;
        break;
      }
      if (pid && nodeById.has(pid) && !seen.has(pid)) {
        seen.add(pid);
        cur = nodeById.get(pid);
        hops++;
        continue;
      }
      if (cur.root_id && rootById.has(cur.root_id)) {
        ownerId = cur.root_id;
        hops = Math.max(1, hops + 1);
      }
      break;
    }
    if (!ownerId) {
      if (n.state === "running" && n.age_s <= ACTIVE_AGE_CAP_S) {
        rootById.set(n.id, {
          ...n,
          title: `[子代理] ${n.role || n.title}`,
          depth: 0,
          subagents: [],
          tree_last_ts: n.last_ts_sec,
          has_running: true,
        });
      }
      continue;
    }
    const r = rootById.get(ownerId);
    r.subagents.push({
      id: n.id,
      short_id: n.short_id,
      parent_id: n.parent_id || ownerId,
      depth: Math.max(1, hops),
      role: n.role || n.title,
      type_name: n.type_name || "subagent",
      model_opt: n.model_opt || "inherit",
      current_model: n.current_model || "",
      current_effort: n.current_effort || "",
      state: n.state,
      state_label: n.state_label,
      age_s: n.age_s,
      age_label: n.age_label,
      last_ts_sec: n.last_ts_sec,
      step_count: n.step_count,
      focus: n.focus,
      latest_tool: n.latest_tool,
    });
    if (n.matches_lock) r.matches_lock = true;
    if (n.last_ts_sec > r.tree_last_ts) r.tree_last_ts = n.last_ts_sec;
    if (n.state === "running" && n.age_s <= ACTIVE_AGE_CAP_S) r.has_running = true;
  }

  let roots = Array.from(rootById.values()).filter((r) => {
    if (r.matches_lock || r.subagents.length > 0 || r.steps.length > 0) return true;
    if (r.has_running && r.age_s <= ACTIVE_AGE_CAP_S) return true;
    if (r.age_s <= ACTIVE_AGE_CAP_S && (r.latest_tool || r.focus)) return true;
    return SIM_ROOT_HINT_RE.test(`${r.title} ${r.focus}`);
  });

  // Compute total active count across ALL discovered root trees before slicing top 6
  let activeCount = 0;
  for (const r of rootById.values()) {
    if (r.state === "running" && r.age_s <= ACTIVE_AGE_CAP_S) activeCount++;
    for (const s of r.subagents) {
      if (s.state === "running" && s.age_s <= ACTIVE_AGE_CAP_S) activeCount++;
    }
  }

  const codexScan = (hasCodexDir && typeof scanCodexRoots === "function")
    ? scanCodexRoots({ codexDir, DatabaseSyncCtor: _DatabaseSync, lockScope: scopeStr, nowMs })
    : { roots: [], activeCount: 0 };
  if (codexScan.roots.length > 0) {
    roots = roots.concat(codexScan.roots);
    activeCount += codexScan.activeCount;
  }

  // Drop stale >24h idle roots (whose DB mtimeMs was bulk-touched) whenever fresher roots exist
  const cutoffSec = Math.floor(cutoffMs / 1000);
  const freshRoots = roots.filter((r) => r.has_running || r.matches_lock || r.tree_last_ts >= cutoffSec);
  if (freshRoots.length > 0) {
    roots = freshRoots;
  }

  const isCockpitMetaRoot = (r) =>
    /\b(?:cockpit|bug\s*report|ui\s*bug|plugin)\b|驾驶舱/i.test(`${r.title || ""} ${r.focus || ""}`);
  const isSimPrimaryRoot = (r) =>
    !isCockpitMetaRoot(r) &&
    ((Array.isArray(r.case_hints) && r.case_hints.length > 0) ||
      /(?:geolab|flac3d|pfc3d|3dec|udec|itasca|dfn|割理|煤岩|仿真|复现|标定|\b(?:V\d{2}[a-z]?|S\d{2}[a-z]?|CMP_|SMOKE_)|A\d+-A\d+\s+solves?)/i.test(`${r.title || ""} ${r.focus || ""}`));

  const isRecentHot = (r) => r.has_running || r.age_s <= 1800;
  const isStaleIdle = (r) => !r.has_running && r.age_s > 7200;

  roots.sort((a, b) => {
    if (a.has_running !== b.has_running) return a.has_running ? -1 : 1;
    if (a.has_running && b.has_running && a.matches_lock !== b.matches_lock) {
      return a.matches_lock ? -1 : 1;
    }
    const aStale = isStaleIdle(a);
    const bStale = isStaleIdle(b);
    if (aStale !== bStale) return aStale ? 1 : -1;
    const aHot = isRecentHot(a);
    const bHot = isRecentHot(b);
    if (aHot !== bHot) return aHot ? -1 : 1;
    if (a.matches_lock !== b.matches_lock) return a.matches_lock ? -1 : 1;
    const aMeta = isCockpitMetaRoot(a);
    const bMeta = isCockpitMetaRoot(b);
    if (aMeta !== bMeta) return aMeta ? 1 : -1;
    const aSimCase = !aMeta && Array.isArray(a.case_hints) && a.case_hints.length > 0;
    const bSimCase = !bMeta && Array.isArray(b.case_hints) && b.case_hints.length > 0;
    if (aSimCase !== bSimCase) return aSimCase ? -1 : 1;
    const aSim = isSimPrimaryRoot(a);
    const bSim = isSimPrimaryRoot(b);
    if (aSim !== bSim) return aSim ? -1 : 1;
    const aHasSubs = a.subagents.length > 0;
    const bHasSubs = b.subagents.length > 0;
    if (aHasSubs !== bHasSubs) return aHasSubs ? -1 : 1;
    return b.tree_last_ts - a.tree_last_ts;
  });
  roots = roots.slice(0, 12).map((r) => {
    r.subagents.sort((a, b) => {
      const ar = a.state === "running" ? 2 : a.state === "scheduled" ? 1 : 0;
      const br = b.state === "running" ? 2 : b.state === "scheduled" ? 1 : 0;
      if (ar !== br) return br - ar;
      return b.last_ts_sec - a.last_ts_sec;
    });
    const { is_sub, parent_id, root_id, parent_raw_id, rawId, role, type_name, model_opt, has_running, tree_last_ts, depth, ...cleanRoot } = r;
    cleanRoot.engine = r.engine || "agy";
    cleanRoot.subagents = r.subagents.slice(0, 8);
    return cleanRoot;
  });

  const defaultRootId = roots[0]?.id || "";
  const result = {
    ok: true,
    observed_at: nowMs,
    probe_ms: Math.round(performance.now() - t0),
    active_count: activeCount,
    default_root_id: defaultRootId,
    roots,
  };
  for (const cap of [10, 8, 6, 4, 3]) {
    if (Buffer.byteLength(JSON.stringify(result), "utf8") <= 11000) break;
    result.roots = result.roots.slice(0, cap).map((r) => ({ ...r, subagents: r.subagents.slice(0, 5) }));
  }
  localAgentsCache = { at: nowMs, scope: scopeStr, data: result };
  return result;
}

const MAX_STRUCTURED_BYTES = 900 * 1024;

function enforceToolPayloadBudget(data) {
  if (!data || typeof data !== "object") return data;
  if (Buffer.byteLength(JSON.stringify(data), "utf8") <= MAX_STRUCTURED_BYTES) return data;
  const trimmed = { ...data, budget_trimmed: true };
  if (trimmed.trace_detail && typeof trimmed.trace_detail === "object") {
    const td = { ...trimmed.trace_detail };
    if (Array.isArray(td.decisions)) td.decisions = td.decisions.slice(0, 10);
    if (Array.isArray(td.timing_spans)) td.timing_spans = td.timing_spans.slice(0, 10);
    if (Array.isArray(td.incidents)) td.incidents = td.incidents.slice(0, 5);
    trimmed.trace_detail = td;
  }
  if (trimmed.detail && typeof trimmed.detail === "object") {
    const det = { ...trimmed.detail };
    if (Array.isArray(det.log_lines) && det.log_lines.length > 40) det.log_lines = det.log_lines.slice(-40);
    if (Array.isArray(det.plots) && det.plots.length > 24) det.plots = det.plots.slice(0, 24);
    if (det.transparent_cards && typeof det.transparent_cards === "object") {
      const tc = { ...det.transparent_cards };
      if (tc.theory && typeof tc.theory === "object") {
        tc.theory = { ...tc.theory, derivation_summary: String(tc.theory.derivation_summary || "").slice(0, 600) };
      }
      if (tc.assembly && Array.isArray(tc.assembly.spans) && tc.assembly.spans.length > 10) {
        tc.assembly = { ...tc.assembly, spans: tc.assembly.spans.slice(0, 10) };
      }
      det.transparent_cards = tc;
    }
    if (det.asset_lineage?.causal_chain) {
      const cc = { ...det.asset_lineage.causal_chain };
      if (Array.isArray(cc.loop_events) && cc.loop_events.length > 20) cc.loop_events = cc.loop_events.slice(-20);
      det.asset_lineage = { ...det.asset_lineage, causal_chain: cc };
    }
    trimmed.detail = det;
  }
  if (Buffer.byteLength(JSON.stringify(trimmed), "utf8") > MAX_STRUCTURED_BYTES && trimmed.pool_detail?.items) {
    trimmed.pool_detail = { ...trimmed.pool_detail, items: trimmed.pool_detail.items.slice(0, 40) };
  }
  if (Buffer.byteLength(JSON.stringify(trimmed), "utf8") > MAX_STRUCTURED_BYTES && Array.isArray(trimmed.asset_catalog?.pools)) {
    trimmed.asset_catalog = {
      ...trimmed.asset_catalog,
      pools: trimmed.asset_catalog.pools.map((p) => ({ ...p, top_items: Array.isArray(p.top_items) ? p.top_items.slice(0, 2) : [] })),
    };
  }
  if (Buffer.byteLength(JSON.stringify(trimmed), "utf8") > MAX_STRUCTURED_BYTES && Array.isArray(trimmed.lineage_markers)) {
    trimmed.lineage_markers = trimmed.lineage_markers.slice(-30);
  }
  if (Buffer.byteLength(JSON.stringify(trimmed), "utf8") > MAX_STRUCTURED_BYTES && Array.isArray(trimmed.cases) && trimmed.cases.length > 16) {
    trimmed.cases = trimmed.cases.slice(0, 16);
  }
  if (Buffer.byteLength(JSON.stringify(trimmed), "utf8") > MAX_STRUCTURED_BYTES && Array.isArray(trimmed.recent_incidents)) {
    trimmed.recent_incidents = trimmed.recent_incidents.slice(0, 4);
  }
  if (Buffer.byteLength(JSON.stringify(trimmed), "utf8") > MAX_STRUCTURED_BYTES && Array.isArray(trimmed.hits)) {
    trimmed.hits = trimmed.hits.slice(0, 6);
  }
  if (Buffer.byteLength(JSON.stringify(trimmed), "utf8") > MAX_STRUCTURED_BYTES && trimmed.trace_detail) {
    trimmed.trace_detail = { trace_id: String(trimmed.trace_detail.trace_id || ""), truncated: true };
  }
  if (Buffer.byteLength(JSON.stringify(trimmed), "utf8") > MAX_STRUCTURED_BYTES) {
    return {
      ok: Boolean(data.ok),
      budget_trimmed: true,
      hard_capped: true,
      ts: typeof data.ts === "string" ? data.ts : "",
      error: typeof data.error === "string" ? data.error.slice(0, 300) : undefined,
    };
  }
  return trimmed;
}

const server = new McpServer({
  name: "Itasca Cockpit",
  version: "5.5.0",
});

registerAppResource(
  server,
  "Itasca Cockpit UI",
  APP_URI,
  {
    description: "High-density 0-Token read-only 5-tab cockpit for Itasca simulation compute, L1 lock, physics telemetry, side-by-side plot comparison, 115k+ FTS5, and live MCP link topology.",
    mimeType: RESOURCE_MIME_TYPE,
    _meta: { ui: { prefersBorder: false } },
  },
  async () => {
    const html = await fs.readFile(HTML_PATH, "utf-8");
    return {
      contents: [{ uri: APP_URI, mimeType: RESOURCE_MIME_TYPE, text: html }],
    };
  },
);

registerAppTool(
  server,
  "open_itasca_cockpit",
  {
    title: "Itasca 驾驶舱",
    description:
      "Open the live Itasca-MCP 5-tab simulation cockpit in the side pane (0-Token live refresh of CPU/budget matrix, RAM/Disk, L1 lock, rock-mechanics KPIs/cracks/energy, plot comparison, 115k+ FTS5 search, and live MCP link topology).",
    inputSchema: z.object({
      tab: z.enum(["pulse", "cases", "parity", "fts", "links"]).optional().describe("Optional initial tab."),
      case_id: z.string().optional().describe("Optional case_id to pre-select."),
    }),
    _meta: {
      ui: { resourceUri: APP_URI },
      "com.google.antigravity/ui": {
        entrypoints: [
          { type: "aux_pane", title: "Itasca 驾驶舱" },
          { type: "global", title: "Itasca 驾驶舱" },
        ],
      },
    },
  },
  async ({ tab, case_id }) => {
    const initPayload = {
      initialTab: tab || "pulse",
      initialCase: case_id || "",
      sshTarget: SSH_TARGET,
      openedAt: new Date().toISOString(),
    };
    return {
      content: [
        {
          type: "text",
          text: `Itasca 驾驶舱 v5.5.0 已打开（目标模拟机 ${SSH_TARGET}，默认 Tab=${initPayload.initialTab}，所有实时探针走 0-Token app-only 只读通道）。`,
        },
      ],
      structuredContent: initPayload,
    };
  },
);

let cachedAppBuildMeta = { mtimeMs: 0, buildId: "" };
function getCurrentAppBuildId() {
  try {
    const st = fsSync.statSync(HTML_PATH);
    if (st.mtimeMs === cachedAppBuildMeta.mtimeMs && cachedAppBuildMeta.buildId) {
      return cachedAppBuildMeta.buildId;
    }
    const head = fsSync.readFileSync(HTML_PATH, "utf8").slice(0, 256);
    const m = head.match(/data-build-id="([0-9a-f]{8})"/i);
    cachedAppBuildMeta = { mtimeMs: st.mtimeMs, buildId: m ? m[1] : "" };
    return cachedAppBuildMeta.buildId;
  } catch {
    return "";
  }
}

registerAppTool(
  server,
  "cockpit_host_status",
  {
    description: "Read-only host telemetry: CPU, RAM breakdown, Disk D, solvers, 9011/9012, L1 lock, dynamic budget, git head.",
    inputSchema: z.object({}),
    _meta: { ui: { visibility: ["app"] } },
  },
  async () => {
    const tsPromise = getTailscaleSnapshot(260);
    const v2Promise = probeV2SupervisorHealth();
    try {
      const now = Date.now();
      const prevCpuRaw =
        lastCpuSample && now - lastCpuSample.at >= 1000 && now - lastCpuSample.at <= 60_000
          ? lastCpuSample.raw
          : null;
      const forcePs = FORCE_PS_PROBE || now < win32CooldownUntil;
      const [data, tailscale, v2Supervisor] = await Promise.all([
        singleflight("host_status", () =>
          runSimPython(PY_HOST_STATUS, { force_ps: forcePs, prev_cpu_raw: prevCpuRaw }, 12000),
        ),
        tsPromise,
        v2Promise,
      ]);
      const sshMeta = {
        mux_requested: data?._meta?.mux_requested || (SSH_MUX_ENABLED ? "mux" : "direct"),
        mux_effective: data?._meta?.mux || (SSH_MUX_ENABLED ? "mux" : "direct"),
        attempts: data?._meta?.attempts || 1,
        rtt_ms: data?._meta?.probe_ms || 0,
      };
      const link = buildLinkTopologyPayload({ ok: true, sshMeta, tailscale, v2Supervisor, remoteData: data, errorMsg: "" });
      const agents = probeLocalAgents(data?.lock?.scope || "");
      const appBuildId = getCurrentAppBuildId();
      const safeData = enforceToolPayloadBudget({ ...data, link, agents, ...(appBuildId ? { app_build_id: appBuildId } : {}) });
      const summaryTxt = `host=${safeData.hostname || "simulation"} cpu=${safeData.cpu_pct ?? "?"}% v2=${v2Supervisor?.ok ? "ok" : "down"}`;
      return { content: [{ type: "text", text: summaryTxt }], structuredContent: safeData };
    } catch (e) {
      const em = String(e?.message || e).slice(0, 2000);
      const [tailscale, v2Supervisor] = await Promise.all([tsPromise, v2Promise]);
      const link = buildLinkTopologyPayload({
        ok: false,
        sshMeta: e?.sshMeta || { rtt_ms: 0, attempts: 1, error: em },
        tailscale,
        v2Supervisor,
        remoteData: null,
        errorMsg: em,
      });
      const agents = probeLocalAgents("");
      const err = enforceToolPayloadBudget({ ok: false, error: em, link, agents });
      return { isError: true, content: [{ type: "text", text: `host_status error: ${em}` }], structuredContent: err };
    }
  },
);

registerAppTool(
  server,
  "cockpit_list_cases",
  {
    description: "Read-only list of recent simulation cases, extracted rock-mechanics physics, pipeline stages, logs, plots, and optional on-demand trace_id detail.",
    inputSchema: z.object({ case_id: z.string().optional(), trace_id: z.string().optional() }),
    _meta: { ui: { visibility: ["app"] } },
  },
  async ({ case_id, trace_id }) => {
    if (case_id && !isSafeCaseId(case_id)) {
      return { isError: true, content: [{ type: "text", text: "Invalid case_id" }] };
    }
    const tid = (trace_id || "").trim();
    if (tid && !/^[A-Za-z0-9._-]{3,64}$/.test(tid)) {
      return { isError: true, content: [{ type: "text", text: "Invalid trace_id" }] };
    }
    const cid = case_id || "";
    try {
      if (!V2_HEALTH_DISABLE && (!lastClockCalibration.calibrated_at || Date.now() - lastClockCalibration.calibrated_at > 30_000)) {
        await probeV2SupervisorHealth();
      }
      const data = await singleflight(`list_cases:${cid}:${tid}`, async () => {
        const resData = await runSimPython(PY_LIST_CASES, { case_id: cid, trace_id: tid }, 14000);
        if (resData && resData.ok !== false && resData.detail && typeof resData.detail === "object") {
          const facts = resData.detail.lineage_facts || {};
          delete resData.detail.lineage_facts;
          const agentSig = extractCaseAgentSignal(AGY_DATA_DIR, _DatabaseSync, resData.detail.case_id || cid);
          resData.detail.asset_lineage = computeAssetLineage({
            caseId: resData.detail.case_id || cid,
            facts,
            localAgentContext: agentSig,
            lineageEvents: facts.lineage_events,
            clockOffsetMs: lastClockCalibration.clock_offset_ms,
          });
          try {
            const detCaseId = String(resData.detail.case_id || cid || "");
            const al = resData.detail.asset_lineage;
            const tr = resData.detail.timing_rollup || {};
            const phy = resData.detail.physics || {};
            const groupsN = Array.isArray(phy.groups) ? phy.groups.length : 0;
            const pCount = Number(resData.detail.scale_particles || 0);
            const doneMods = (al?.modules || []).filter((m) => m.status === "done" || m.status === "active").length;
            const clsTrace = String(facts?.closeout_meta?.closeout_trace_id || "").trim();
            const baseTrace = clsTrace || ((tr.trace_ids && tr.trace_ids[0]) ? String(tr.trace_ids[0]) : `${detCaseId}_baseline`);
            const runId = baseTrace;
            const sigObj = {
              am: al?.active_module,
              rc: al?.rework_count,
              sc: tr.span_count,
              ts: tr.total_sec,
              wu: tr.wall_union_sec,
              p: pCount,
              g: groupsN,
              th: tr.threads ?? null,
              eff: tr.effective_solve_pct ?? null,
              tr: tr.trace_ids || [],
              ttft: agentSig?.avg_ttft_s ?? null,
              tok: agentSig?.avg_tokens_per_turn ?? null,
              cls: Boolean(facts?.closeout_meta?.accepted),
              ms: (al?.modules || []).map((m) => `${m.id}:${m.status}:${m.latest_mtime_ms}`),
            };
            const sigHash = computeContentSig(sigObj);
            const sigStr = `${detCaseId}:${sigHash}`;
            const modSamples = agentSig && agentSig.current_model && al?.active_module
              ? [{
                  module: al.active_module,
                  model: agentSig.current_model,
                  effort: agentSig.current_effort || "-",
                  ttft_s: agentSig.avg_ttft_s ?? null,
                  llm_total_s: agentSig.avg_llm_total_s ?? null,
                  tokens: agentSig.avg_tokens_per_turn ?? null,
                  wall_ms: agentSig.wall_ms ?? (Number(tr.wall_union_sec) > 0 ? Math.round(Number(tr.wall_union_sec) * 1000) : null),
                  first_pass: Number(al?.rework_count || 0) === 0,
                  reworked: Number(al?.rework_count || 0) > 0,
                }]
              : [];
            if (detCaseId && (doneMods > 0 || Number(tr.span_count || 0) > 0 || Boolean(agentSig?.current_model))) {
              recordRunSnapshot(defaultProvenanceDir(), {
                case_id: detCaseId,
                run_id: runId,
                content_sig: sigStr,
                recorded_at_ms: Date.now(),
                complexity: classifyComplexityTier({ particles: pCount, groups: groupsN }),
                particles_or_zones: pCount,
                groups_count: groupsN,
                threads: tr.threads ?? null,
                solve_sec: tr.total_sec ?? null,
                wall_union_ms: Math.round(Number(tr.wall_union_sec ?? tr.total_sec ?? 0) * 1000),
                first_pass_rate: Number(al?.rework_count || 0) === 0 && doneMods >= 4 ? 1.0 : (doneMods >= 4 ? 0.5 : null),
                rework_count: Number(al?.rework_count || 0),
                effective_solve_pct: tr.effective_solve_pct ?? null,
                avg_ttft_s: agentSig?.avg_ttft_s ?? null,
                avg_tokens_per_turn: agentSig?.avg_tokens_per_turn ?? null,
                module_samples: modSamples,
              });
            }
          } catch {}
        }
        return resData;
      });
      const safeData = enforceToolPayloadBudget(data);
      const summaryTxt = tid
        ? `trace=${tid} spans=${safeData.trace_detail?.timing_spans?.length || 0} decisions=${safeData.trace_detail?.decisions?.length || 0}`
        : `cases=${safeData.cases?.length || 0} selected=${safeData.detail?.case_id || cid || "none"}`;
      return { content: [{ type: "text", text: summaryTxt }], structuredContent: safeData };
    } catch (e) {
      const em = String(e?.message || e).slice(0, 2000);
      return { isError: true, content: [{ type: "text", text: em }], structuredContent: { ok: false, error: em } };
    }
  },
);

const MAX_SERVER_PLOT_ITEMS = 256;
const MAX_SERVER_PLOT_BYTES = 32 * 1024 * 1024;
const plotServerCache = new Map();
let plotServerCacheBytes = 0;

function makePlotServerCacheKey(srcKind, caseId, filename, mw, verKey) {
  return `${srcKind}:${caseId}/${filename}@${mw}#${verKey}`;
}

function getPlotServerCache(srcKind, caseId, filename, mw, verKey) {
  if (!verKey) return null;
  const k = makePlotServerCacheKey(srcKind, caseId, filename, mw, verKey);
  const hit = plotServerCache.get(k);
  if (!hit) return null;
  plotServerCache.delete(k);
  plotServerCache.set(k, hit);
  return hit.data;
}

function setPlotServerCache(srcKind, caseId, filename, mw, verKey, data) {
  if (!data?.ok || typeof data.data_uri !== "string") return;
  const resolvedVer = String(data.ver || verKey || "");
  if (!resolvedVer) return;
  const prefix = `${srcKind}:${caseId}/${filename}@${mw}#`;
  const keepKeys = new Set([`${prefix}${resolvedVer}`]);
  if (verKey && verKey !== resolvedVer) keepKeys.add(`${prefix}${verKey}`);
  for (const existingKey of Array.from(plotServerCache.keys())) {
    if (existingKey.startsWith(prefix) && !keepKeys.has(existingKey)) {
      const old = plotServerCache.get(existingKey);
      plotServerCache.delete(existingKey);
      if (old) plotServerCacheBytes -= old.bytes;
    }
  }
  const bytes = data.data_uri.length;
  for (const k of keepKeys) {
    const prev = plotServerCache.get(k);
    if (prev) {
      plotServerCacheBytes -= prev.bytes;
      plotServerCache.delete(k);
    }
    plotServerCache.set(k, { data, bytes });
    plotServerCacheBytes += bytes;
  }
  while (plotServerCache.size > MAX_SERVER_PLOT_ITEMS || (plotServerCacheBytes > MAX_SERVER_PLOT_BYTES && plotServerCache.size > 1)) {
    const oldestKey = plotServerCache.keys().next().value;
    if (!oldestKey) break;
    const oldest = plotServerCache.get(oldestKey);
    plotServerCache.delete(oldestKey);
    if (oldest) plotServerCacheBytes -= oldest.bytes;
  }
}

const PY_GET_MAC_GALLERY_BATCH = `
import base64, io, json, sys
from pathlib import Path

payload = json.loads(sys.stdin.read() or "{}")
reqs = payload.get("items") or []
max_batch_raw = int(payload.get("max_batch_bytes") or 0)
total_raw = 0
out = []
try:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 80_000_000
    _HAS_PIL = True
except Exception:
    _HAS_PIL = False

for req in reqs:
    fname = str(req.get("filename") or "")
    p = Path(str(req.get("path") or ""))
    max_w = max(160, min(2800, int(req.get("max_width") or 1100)))
    crop_req = req.get("crop")
    if max_batch_raw > 0 and total_raw >= max_batch_raw:
        out.append({"ok": False, "deferred": True, "filename": fname, "source": "gallery"})
        continue
    try:
        if not p.is_file() or p.is_symlink():
            out.append({"ok": False, "filename": fname, "error": f"Gallery asset not found: {fname}"})
            continue
        pst = p.stat()
        st_size = pst.st_size
        if st_size > 40_000_000:
            out.append({"ok": False, "filename": fname, "error": f"Image file exceeds 40MB limit ({st_size} B)", "win_path": str(p)})
            continue
        raw = p.read_bytes()
        mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
        w, h = 0, 0
        out_bytes = raw
        lossless = False
        crop_box = None
        if _HAS_PIL:
            with Image.open(io.BytesIO(raw)) as im:
                w, h = int(im.size[0]), int(im.size[1])
                is_thumb = max_w <= 480
                if isinstance(crop_req, dict) and (not is_thumb) and max_batch_raw <= 0 and w > 0 and h > 0:
                    cx = max(0.0, min(0.99, float(crop_req.get("x", 0.0))))
                    cy = max(0.0, min(0.99, float(crop_req.get("y", 0.0))))
                    cw = max(0.02, min(1.0 - cx, float(crop_req.get("w", 1.0))))
                    ch = max(0.02, min(1.0 - cy, float(crop_req.get("h", 1.0))))
                    x0 = max(0, min(w - 1, int(round(cx * w))))
                    y0 = max(0, min(h - 1, int(round(cy * h))))
                    x1 = max(x0 + 1, min(w, int(round((cx + cw) * w))))
                    y1 = max(y0 + 1, min(h, int(round((cy + ch) * h))))
                    tile = im.crop((x0, y0, x1, y1))
                    tw, th = int(tile.size[0]), int(tile.size[1])
                    if max(tw, th) > max_w:
                        tile.thumbnail((max_w, max_w), Image.Resampling.LANCZOS)
                    crop_box = {
                        "x": x0 / float(w),
                        "y": y0 / float(h),
                        "w": (x1 - x0) / float(w),
                        "h": (y1 - y0) / float(h),
                        "px_w": int(tile.size[0]),
                        "px_h": int(tile.size[1]),
                    }
                    _has_webp = False
                    try:
                        from PIL import features as _pil_feat
                        _has_webp = bool(_pil_feat.check("webp"))
                    except Exception:
                        _has_webp = False
                    _tile_done = False
                    if _has_webp:
                        _tb = io.BytesIO()
                        _t_src = tile.convert("RGB") if tile.mode not in ("RGB", "RGBA") else tile
                        _t_src.save(_tb, format="WEBP", lossless=True, quality=50, method=3)
                        if _t_src is not tile:
                            _t_src.close()
                        _tbytes = _tb.getvalue()
                        if len(_tbytes) <= 680_000:
                            out_bytes = _tbytes
                            mime = "image/webp"
                            lossless = True
                            _tile_done = True
                    if not _tile_done:
                        _pbuf = io.BytesIO()
                        tile.save(_pbuf, format="PNG", optimize=True)
                        _pbytes = _pbuf.getvalue()
                        if len(_pbytes) <= 680_000:
                            out_bytes = _pbytes
                            mime = "image/png"
                            lossless = True
                            _tile_done = True
                    if not _tile_done:
                        _rgb_t = tile.convert("RGB")
                        if _has_webp:
                            for _tq in (92, 86, 80, 72):
                                _wb = io.BytesIO()
                                _rgb_t.save(_wb, format="WEBP", quality=_tq, method=4)
                                out_bytes = _wb.getvalue()
                                mime = "image/webp"
                                if len(out_bytes) <= 680_000:
                                    break
                        else:
                            for _tq, _tsub in ((92, 0), (86, 0), (80, 2), (72, 2)):
                                _jb = io.BytesIO()
                                _rgb_t.save(_jb, format="JPEG", quality=_tq, subsampling=_tsub)
                                out_bytes = _jb.getvalue()
                                mime = "image/jpeg"
                                if len(out_bytes) <= 680_000:
                                    break
                        _rgb_t.close()
                    tile.close()
                elif (not is_thumb) and max_batch_raw <= 0 and len(raw) <= 680_000:
                    out_bytes = raw
                    lossless = True
                elif max(w, h) > max_w or len(raw) > (120_000 if is_thumb else 680_000):
                    _has_webp = False
                    if not is_thumb:
                        try:
                            from PIL import features as _pil_feat
                            _has_webp = bool(_pil_feat.check("webp"))
                        except Exception:
                            _has_webp = False
                    _wl_ok = False
                    if _has_webp and (not is_thumb) and max_batch_raw <= 0 and len(raw) <= 2_200_000:
                        _wbuf = io.BytesIO()
                        _w_src = im.convert("RGB") if im.mode not in ("RGB", "RGBA") else im
                        _w_src.save(_wbuf, format="WEBP", lossless=True, quality=50, method=3)
                        if _w_src is not im:
                            _w_src.close()
                        _wb = _wbuf.getvalue()
                        if len(_wb) <= 680_000:
                            out_bytes = _wb
                            mime = "image/webp"
                            lossless = True
                            _wl_ok = True
                    if not _wl_ok:
                        im_out = im.copy()
                        if max(w, h) > max_w:
                            resample = Image.Resampling.BILINEAR if is_thumb else Image.Resampling.LANCZOS
                            im_out.thumbnail((max_w, max_w), resample)
                        has_alpha = im_out.mode in ("RGBA", "LA") or (im_out.mode == "P" and "transparency" in im_out.info)
                        if has_alpha:
                            rgba = im_out.convert("RGBA")
                            rgb_im = Image.new("RGB", rgba.size, (255, 255, 255))
                            rgb_im.paste(rgba, mask=rgba.split()[-1])
                            rgba.close()
                        else:
                            rgb_im = im_out.convert("RGB")
                        im_out.close()
                        buf = io.BytesIO()
                        if is_thumb:
                            rgb_im.save(buf, format="JPEG", quality=76)
                            out_bytes = buf.getvalue()
                            mime = "image/jpeg"
                        elif _has_webp:
                            rgb_im.save(buf, format="WEBP", quality=90, method=4)
                            out_bytes = buf.getvalue()
                            mime = "image/webp"
                            if len(out_bytes) > 680_000:
                                for _fb_w, _fb_q in ((None, 84), (None, 76), (2200, 82), (1800, 80), (1400, 76), (1000, 72)):
                                    _cand_im = rgb_im.copy() if _fb_w else rgb_im
                                    if _fb_w and max(_cand_im.size) > _fb_w:
                                        _cand_im.thumbnail((_fb_w, _fb_w), Image.Resampling.LANCZOS)
                                    _fb_buf = io.BytesIO()
                                    _cand_im.save(_fb_buf, format="WEBP", quality=_fb_q, method=4)
                                    if _cand_im is not rgb_im:
                                        _cand_im.close()
                                    out_bytes = _fb_buf.getvalue()
                                    if len(out_bytes) <= 680_000:
                                        break
                        else:
                            rgb_im.save(buf, format="JPEG", quality=92, subsampling=0)
                            out_bytes = buf.getvalue()
                            mime = "image/jpeg"
                            if len(out_bytes) > 680_000:
                                for _fb_w, _fb_q, _fb_sub in ((None, 86, 0), (2000, 84, 0), (1600, 82, 0), (1280, 76, 2), (960, 70, 2), (720, 62, 2)):
                                    _cand_im = rgb_im.copy() if _fb_w else rgb_im
                                    if _fb_w and max(_cand_im.size) > _fb_w:
                                        _cand_im.thumbnail((_fb_w, _fb_w), Image.Resampling.LANCZOS)
                                    _fb_buf = io.BytesIO()
                                    _cand_im.save(_fb_buf, format="JPEG", quality=_fb_q, subsampling=_fb_sub)
                                    if _cand_im is not rgb_im:
                                        _cand_im.close()
                                    out_bytes = _fb_buf.getvalue()
                                    if len(out_bytes) <= 680_000:
                                        break
                        rgb_im.close()
        if len(out_bytes) > 680_000:
            out.append({"ok": False, "filename": fname, "error": f"Image too large ({len(out_bytes)} B) after compression", "win_path": str(p)})
        elif max_batch_raw > 0 and total_raw > 0 and total_raw + len(out_bytes) > max_batch_raw:
            out.append({"ok": False, "deferred": True, "filename": fname, "source": "gallery"})
        else:
            total_raw += len(out_bytes)
            b64 = base64.b64encode(out_bytes).decode("ascii")
            item_out = {
                "ok": True,
                "case_id": "__gallery__",
                "filename": fname,
                "source": "gallery",
                "win_path": str(p),
                "orig_kb": round(len(raw) / 1024.0, 1),
                "sent_kb": round(len(out_bytes) / 1024.0, 1),
                "width": w,
                "height": h,
                "lossless": lossless,
                "ver": f"{pst.st_mtime_ns}:{st_size}",
                "data_uri": f"data:{mime};base64,{b64}",
            }
            if crop_box is not None:
                item_out["crop_box"] = crop_box
            out.append(item_out)
    except Exception as exc:
        out.append({"ok": False, "filename": fname, "error": f"Gallery decode failed: {str(exc)[:140]}", "win_path": str(p)})

print(json.dumps({"ok": True, "items": out}, ensure_ascii=False))
`;

let _cachedMacPy = "";
function resolveMacPython() {
  if (_cachedMacPy) return _cachedMacPy;
  const candidates = [
    process.env.ITASCA_MAC_PY,
    path.join(os.homedir(), ".local", "bin", "python3"),
    "/opt/homebrew/bin/python3",
    "/usr/local/bin/python3",
  ].filter(Boolean);
  for (const c of candidates) {
    try {
      fsSync.accessSync(c, fsSync.constants.X_OK);
      _cachedMacPy = c;
      return _cachedMacPy;
    } catch {}
  }
  _cachedMacPy = "python3";
  return _cachedMacPy;
}

let _galleryAllowCache = { regPath: "", sig: "", assetsDir: "", allowed: new Set() };
function getGalleryRegistryWhitelist() {
  const regPath = process.env.ITASCA_GALLERY_REGISTRY || path.join(os.homedir(), "Documents", "itasca-visual-gallery", "registry.json");
  const assetsDir = path.join(path.dirname(regPath), "assets");
  try {
    const st = fsSync.statSync(regPath, { bigint: true });
    const sig = `${st.mtimeNs}:${st.size}`;
    if (_galleryAllowCache.regPath === regPath && _galleryAllowCache.sig === sig) {
      return _galleryAllowCache;
    }
    const parsed = JSON.parse(fsSync.readFileSync(regPath, "utf8"));
    const allowed = new Set();
    if (Array.isArray(parsed)) {
      for (const it of parsed) {
        const af = typeof it?.asset_file === "string" ? it.asset_file.trim() : "";
        if (af && isSafeImageName(af, "gallery")) allowed.add(af);
      }
    }
    _galleryAllowCache = { regPath, sig, assetsDir, allowed };
    return _galleryAllowCache;
  } catch {
    return { regPath, sig: "", assetsDir, allowed: new Set() };
  }
}

function resolveSafeGalleryAssetPath(filename) {
  if (!isSafeImageName(filename, "gallery")) {
    return { ok: false, blocked: true, error: "Blocked unsafe gallery filename" };
  }
  const { assetsDir, allowed } = getGalleryRegistryWhitelist();
  if (!allowed.has(filename)) {
    return { ok: false, blocked: true, error: `Blocked unregistered gallery asset: ${filename}` };
  }
  let realAssets;
  try {
    const dirLst = fsSync.lstatSync(assetsDir);
    if (!dirLst.isDirectory() || dirLst.isSymbolicLink()) {
      return { ok: false, blocked: true, error: "Blocked invalid gallery assets directory" };
    }
    realAssets = fsSync.realpathSync(assetsDir);
  } catch {
    return { ok: false, blocked: false, error: "Gallery assets directory unavailable" };
  }
  const candPath = path.join(assetsDir, filename);
  let lst;
  try {
    lst = fsSync.lstatSync(candPath, { bigint: true });
  } catch {
    return { ok: false, blocked: false, error: `Gallery asset not found: ${filename}` };
  }
  if (lst.isSymbolicLink()) {
    return { ok: false, blocked: true, error: `Blocked symlink gallery asset: ${filename}` };
  }
  if (!lst.isFile()) {
    return { ok: false, blocked: true, error: `Blocked non-file gallery asset: ${filename}` };
  }
  let realFile;
  try {
    realFile = fsSync.realpathSync(candPath);
  } catch {
    return { ok: false, blocked: true, error: `Blocked unreadable gallery asset: ${filename}` };
  }
  const prefix = realAssets.endsWith(path.sep) ? realAssets : `${realAssets}${path.sep}`;
  if (!realFile.startsWith(prefix)) {
    return { ok: false, blocked: true, error: `Blocked gallery path escape: ${filename}` };
  }
  if (Number(lst.size) > 40_000_000) {
    return { ok: false, blocked: false, error: `Image file exceeds 40MB limit (${lst.size} B)` };
  }
  return { ok: true, filePath: realFile, ver: `${lst.mtimeNs}:${lst.size}` };
}

function readMacGalleryBatch(reqs, maxBatchBytes = 0) {
  return new Promise((resolve, reject) => {
    const pyBin = resolveMacPython();
    const child = execFile(
      pyBin,
      ["-B", "-X", "utf8", "-c", PY_GET_MAC_GALLERY_BATCH],
      { timeout: 15000, maxBuffer: 8 * 1024 * 1024 },
      (err, stdout, stderr) => {
        if (err) {
          reject(new Error(`Mac gallery reader failed: ${String(stderr || err.message || err).slice(0, 400)}`));
          return;
        }
        try {
          resolve(JSON.parse(String(stdout || "{}")));
        } catch (parseErr) {
          reject(new Error(`Mac gallery JSON parse failed: ${String(parseErr?.message || parseErr).slice(0, 200)}`));
        }
      },
    );
    child.stdin.end(JSON.stringify({ items: reqs, ...(maxBatchBytes > 0 ? { max_batch_bytes: maxBatchBytes } : {}) }));
  });
}

registerAppTool(
  server,
  "cockpit_get_plot_image",
  {
    description: "Read-only compressed or lossless preview/ROI-crop image (<1 MiB data URI) for a case, roadmap, theory, or Mac visual gallery plot.",
    inputSchema: z.object({
      case_id: z.string(),
      filename: z.string(),
      max_width: z.number().int().min(200).max(2800).optional(),
      ver: z.string().max(80).optional(),
      source: z.enum(["case", "roadmap", "theory", "gallery"]).optional(),
      crop: z
        .object({
          x: z.number().min(0).max(0.99),
          y: z.number().min(0).max(0.99),
          w: z.number().min(0.02).max(1),
          h: z.number().min(0.02).max(1),
        })
        .optional(),
    }),
    _meta: { ui: { visibility: ["app"] } },
  },
  async ({ case_id, filename, max_width, ver, source, crop }) => {
    const srcKind =
      source === "roadmap" ? "roadmap" : source === "theory" ? "theory" : source === "gallery" ? "gallery" : "case";
    if (!isSafeCaseId(case_id) || !isSafeImageName(filename, srcKind)) {
      return { isError: true, content: [{ type: "text", text: "Blocked unsafe case_id or filename" }] };
    }
    const mw = max_width || 1100;
    const verKey = typeof ver === "string" ? ver : "";
    const normCrop =
      crop && Number.isFinite(crop.x) && Number.isFinite(crop.y) && Number.isFinite(crop.w) && Number.isFinite(crop.h)
        ? {
            x: Math.round(Math.max(0, Math.min(0.99, crop.x)) * 1000) / 1000,
            y: Math.round(Math.max(0, Math.min(0.99, crop.y)) * 1000) / 1000,
            w: Math.round(Math.max(0.02, Math.min(1, crop.w)) * 1000) / 1000,
            h: Math.round(Math.max(0.02, Math.min(1, crop.h)) * 1000) / 1000,
          }
        : null;
    const cropTag = normCrop ? `|c=${normCrop.x},${normCrop.y},${normCrop.w},${normCrop.h}` : "";
    if (srcKind === "gallery") {
      const resolved = resolveSafeGalleryAssetPath(filename);
      if (!resolved.ok) {
        return {
          isError: Boolean(resolved.blocked),
          content: [{ type: "text", text: resolved.error }],
          structuredContent: { ok: false, error: resolved.error },
        };
      }
      const effVer = verKey || resolved.ver;
      const cacheName = `${filename}${cropTag}`;
      const cached = getPlotServerCache("gallery", "__gallery__", cacheName, mw, effVer);
      if (cached) {
        return { content: [{ type: "text", text: `${filename} (${cached.sent_kb} KB, cache)` }], structuredContent: cached };
      }
      try {
        const data = await singleflight(`plot:gallery:__gallery__/${cacheName}@${mw}`, async () => {
          const req = { filename, path: resolved.filePath, max_width: mw, ...(normCrop ? { crop: normCrop } : {}) };
          const resp = await readMacGalleryBatch([req]);
          return resp?.items?.[0] || { ok: false, error: "Gallery reader returned empty result" };
        });
        setPlotServerCache("gallery", "__gallery__", cacheName, mw, effVer, data);
        return { content: [{ type: "text", text: data.ok ? `${filename} (${data.sent_kb} KB)` : data.error }], structuredContent: data };
      } catch (e) {
        const em = String(e?.message || e).slice(0, 2000);
        return { isError: true, content: [{ type: "text", text: em }], structuredContent: { ok: false, error: em } };
      }
    }
    const cacheName = `${filename}${cropTag}`;
    const cached = getPlotServerCache(srcKind, case_id, cacheName, mw, verKey);
    if (cached) {
      return { content: [{ type: "text", text: `${filename} (${cached.sent_kb} KB, cache)` }], structuredContent: cached };
    }
    try {
      const data = await singleflight(`plot:${srcKind}:${case_id}/${cacheName}@${mw}`, () =>
        runSimPython(PY_GET_PLOT, { case_id, filename, max_width: mw, source: srcKind, ...(normCrop ? { crop: normCrop } : {}) }, 15000),
      );
      setPlotServerCache(srcKind, case_id, cacheName, mw, verKey, data);
      return { content: [{ type: "text", text: data.ok ? `${filename} (${data.sent_kb} KB)` : data.error }], structuredContent: data };
    } catch (e) {
      const em = String(e?.message || e).slice(0, 2000);
      return { isError: true, content: [{ type: "text", text: em }], structuredContent: { ok: false, error: em } };
    }
  },
);

registerAppTool(
  server,
  "cockpit_get_plot_thumbs",
  {
    description: "Read-only batched compressed thumbnails (up to 8 per round-trip, backed by versioned Mac LRU cache; Mac gallery assets read locally with 0 SSH).",
    inputSchema: z.object({
      case_id: z.string(),
      items: z
        .array(
          z.object({
            filename: z.string(),
            ver: z.string().max(80).optional(),
            source: z.enum(["case", "roadmap", "theory", "gallery"]).optional(),
          }),
        )
        .min(1)
        .max(8),
      max_width: z.number().int().min(160).max(480).optional(),
    }),
    _meta: { ui: { visibility: ["app"] } },
  },
  async ({ case_id, items, max_width }) => {
    if (!isSafeCaseId(case_id)) {
      return { isError: true, content: [{ type: "text", text: "Blocked unsafe case_id" }] };
    }
    const mw = max_width || 320;
    const results = new Array(items.length);
    const simMisses = [];
    const galleryMisses = [];
    for (let i = 0; i < items.length; i++) {
      const rawIt = items[i];
      const srcKind =
        rawIt.source === "roadmap" ? "roadmap" : rawIt.source === "theory" ? "theory" : rawIt.source === "gallery" ? "gallery" : "case";
      const fname = String(rawIt.filename || "");
      const verKey = typeof rawIt.ver === "string" ? rawIt.ver : "";
      if (!isSafeImageName(fname, srcKind)) {
        results[i] = { ok: false, filename: fname, source: srcKind, error: "Blocked unsafe filename" };
        continue;
      }
      if (srcKind === "gallery") {
        const resolved = resolveSafeGalleryAssetPath(fname);
        if (!resolved.ok) {
          results[i] = { ok: false, filename: fname, source: "gallery", error: resolved.error };
          continue;
        }
        const effVer = verKey || resolved.ver;
        const cached = getPlotServerCache("gallery", "__gallery__", fname, mw, effVer);
        if (cached) {
          results[i] = { ...cached, source: "gallery", cached: true };
        } else {
          galleryMisses.push({ idx: i, filename: fname, ver: effVer, filePath: resolved.filePath });
        }
        continue;
      }
      const cached = getPlotServerCache(srcKind, case_id, fname, mw, verKey);
      if (cached) {
        results[i] = { ...cached, source: srcKind, cached: true };
      } else {
        simMisses.push({ idx: i, filename: fname, ver: verKey, source: srcKind });
      }
    }
    const tasks = [];
    if (galleryMisses.length > 0) {
      tasks.push(
        (async () => {
          try {
            const batchKey = `plot_batch:gallery@${mw}:${galleryMisses.map((m) => m.filename).join(",")}`;
            const batchResp = await singleflight(batchKey, () =>
              readMacGalleryBatch(
                galleryMisses.map((m) => ({ filename: m.filename, path: m.filePath, max_width: mw })),
                480_000,
              ),
            );
            const respItems = Array.isArray(batchResp?.items) ? batchResp.items : [];
            for (let j = 0; j < galleryMisses.length; j++) {
              const m = galleryMisses[j];
              const got = respItems[j] || { ok: false, filename: m.filename, source: "gallery", error: "Gallery batch item missing" };
              if (got?.ok) setPlotServerCache("gallery", "__gallery__", m.filename, mw, m.ver, got);
              results[m.idx] = { ...got, source: "gallery" };
            }
          } catch (e) {
            const em = String(e?.message || e).slice(0, 2000);
            for (const m of galleryMisses) {
              results[m.idx] = { ok: false, filename: m.filename, source: "gallery", error: em };
            }
          }
        })(),
      );
    }
    if (simMisses.length > 0) {
      tasks.push(
        (async () => {
          try {
            const batchKey = `plot_batch:${case_id}@${mw}:${simMisses.map((m) => `${m.source}:${m.filename}`).join(",")}`;
            const batchResp = await singleflight(batchKey, () =>
              runSimPython(
                PY_GET_PLOT_BATCH,
                { case_id, items: simMisses.map(({ filename, source }) => ({ filename, source })), max_width: mw },
                15000,
              ),
            );
            const respItems = Array.isArray(batchResp?.items) ? batchResp.items : [];
            for (let j = 0; j < simMisses.length; j++) {
              const m = simMisses[j];
              const got = respItems[j] || { ok: false, filename: m.filename, source: m.source, error: batchResp?.error || "Batch item missing" };
              if (got?.ok) setPlotServerCache(m.source, case_id, m.filename, mw, m.ver, got);
              results[m.idx] = { ...got, source: m.source };
            }
          } catch (e) {
            const em = String(e?.message || e).slice(0, 2000);
            for (const m of simMisses) {
              results[m.idx] = { ok: false, filename: m.filename, source: m.source, error: em };
            }
          }
        })(),
      );
    }
    if (tasks.length > 0) await Promise.all(tasks);
    // Hard aggregate budget cap across cached + fresh items so batch tool payload always stays strictly < 1 MiB
    const MAX_THUMBS_URI_CHARS = 700_000;
    let aggUriChars = 0;
    for (let i = 0; i < results.length; i++) {
      const r = results[i];
      if (r?.ok && typeof r.data_uri === "string") {
        const uriLen = r.data_uri.length;
        if (aggUriChars > 0 && aggUriChars + uriLen > MAX_THUMBS_URI_CHARS) {
          results[i] = { ok: false, deferred: true, filename: r.filename, source: r.source || "case" };
        } else {
          aggUriChars += uriLen;
        }
      }
    }
    const okCount = results.filter((r) => r?.ok).length;
    const cacheHits = results.filter((r) => r?.ok && r?.cached).length;
    const payload = { ok: true, case_id, max_width: mw, items: results, cache_hits: cacheHits };
    return {
      content: [{ type: "text", text: `thumbs ${okCount}/${items.length} ok (${cacheHits} cached)` }],
      structuredContent: payload,
    };
  },
);

registerAppTool(
  server,
  "cockpit_search_fts",
  {
    description: "0-Token read-only search against knowledge_fts_v2.sqlite3 (115k+ rows) with software/version_family filters.",
    inputSchema: z.object({
      query: z.string(),
      software: z.string().optional(),
      version_family: z.string().optional(),
      limit: z.number().int().min(1).max(25).optional(),
    }),
    _meta: { ui: { visibility: ["app"] } },
  },
  async ({ query, software, version_family, limit }) => {
    const payload = { query, software: software || "", version_family: version_family || "", limit: limit || 12 };
    try {
      const data = await singleflight(`fts:${JSON.stringify(payload)}`, () => runSimPython(PY_SEARCH_FTS, payload, 10000));
      const safeData = enforceToolPayloadBudget(data);
      return { content: [{ type: "text", text: `${safeData.count ?? 0} hits in ${safeData.elapsed_ms ?? 0}ms` }], structuredContent: safeData };
    } catch (e) {
      const em = String(e?.message || e).slice(0, 2000);
      return { isError: true, content: [{ type: "text", text: em }], structuredContent: { ok: false, error: em } };
    }
  },
);

function readMacVisualGalleryPool(provUsedHits = {}) {
  const regPath = process.env.ITASCA_GALLERY_REGISTRY || path.join(os.homedir(), "Documents", "itasca-visual-gallery", "registry.json");
  const assetsDir = path.join(path.dirname(regPath), "assets");
  let raw = [];
  let mtimeMs = 0;
  try {
    const st = fsSync.statSync(regPath);
    mtimeMs = Math.round(st.mtimeMs);
    const parsed = JSON.parse(fsSync.readFileSync(regPath, "utf8"));
    if (Array.isArray(parsed)) raw = parsed;
  } catch {}
  const items = raw.map((it) => {
    const id = String(it?.id || "").slice(0, 48);
    const tierRaw = String(it?.tier || "");
    const promo = tierRaw.startsWith("S") || tierRaw.startsWith("A") ? "PROMOTED" : tierRaw.startsWith("B") ? "WATCH" : "HELD";
    const cpid = String(it?.case_pid || "").replace(/^urn:itasca:(?:case|work):/i, "");
    const addedStr = String(it?.added_at || "").slice(0, 16);
    const addedTs = addedStr ? Date.parse(addedStr.replace(" ", "T")) : NaN;
    const assetFile = String(it?.asset_file || "").slice(0, 64);
    let assetVer = "";
    if (assetFile && isSafeImageName(assetFile, "gallery")) {
      try {
        const ast = fsSync.lstatSync(path.join(assetsDir, assetFile), { bigint: true });
        if (ast.isFile() && !ast.isSymbolicLink()) assetVer = `${ast.mtimeNs}:${ast.size}`;
      } catch {}
    }
    return {
      id,
      subpool: "visual-gallery",
      title: String(it?.title || id).slice(0, 72),
      tier: promo,
      evidence_tier: tierRaw.slice(0, 32) || "gallery",
      badge: String(it?.badge || "").slice(0, 28),
      paper_ref: String(it?.paper_ref || "").slice(0, 32),
      case_id: cpid.slice(0, 48),
      asset_file: assetFile,
      ver: assetVer,
      added_at: addedStr,
      hits: Number(provUsedHits?.[id] || 0),
      mtime_ms: Number.isFinite(addedTs) ? addedTs : mtimeMs,
    };
  });
  const promoCounts = { PROMOTED: 0, WATCH: 0, HELD: 0, DEMOTED: 0 };
  const subCounts = {};
  for (const it of items) {
    if (promoCounts[it.tier] !== undefined) promoCounts[it.tier] += 1;
    const sk = it.evidence_tier || "gallery";
    subCounts[sk] = (subCounts[sk] || 0) + 1;
  }
  const sorted = [...items].sort((a, b) => (b.hits - a.hits) || (b.mtime_ms - a.mtime_ms));
  return {
    summary: {
      id: "M5",
      label: "永久视觉画廊",
      host: "mac",
      count: items.length,
      subpools: subCounts,
      promo_counts: promoCounts,
      intake_hits: items.reduce((acc, x) => acc + (x.hits || 0), 0),
      latest_mtime_ms: sorted[0]?.mtime_ms || mtimeMs,
      top_items: sorted.slice(0, 5),
    },
    allItems: sorted,
  };
}

registerAppTool(
  server,
  "cockpit_parity_evolution",
  {
    description: "Read-only cross-case parity matrix + 7-Pool Asset Catalog (Win 6 pools + Mac visual gallery) + evolution_ledger & Promotion Gate.",
    inputSchema: z.object({
      pool: z.enum(["M1", "M2", "M3", "M4", "M5", "M6", "M7"]).optional().describe("Optional pool ID to drill down into full pool items."),
      pool_offset: z.number().int().min(0).max(5000).optional().describe("Optional item offset for pool pagination."),
      pool_limit: z.number().int().min(10).max(500).optional().describe("Optional page size for pool pagination."),
    }),
    _meta: { ui: { visibility: ["app"] } },
  },
  async ({ pool, pool_offset, pool_limit } = {}) => {
    const reqPool = typeof pool === "string" ? pool.trim().toUpperCase() : "";
    const reqOffset = Number.isFinite(pool_offset) ? Math.max(0, Math.trunc(pool_offset)) : 0;
    const reqLimit = Number.isFinite(pool_limit) ? Math.max(10, Math.min(500, Math.trunc(pool_limit))) : 120;
    try {
      const safeData = await singleflight(`parity_evolution:${reqPool}:${reqOffset}:${reqLimit}`, async () => {
        const raw = await runSimPython(
          PY_PARITY_EVOLUTION,
          { pool: reqPool, pool_offset: reqOffset, pool_limit: reqLimit },
          12000,
        );
        const data = raw && typeof raw === "object" ? { ...raw } : { ok: false };
        if (data.ok !== false) {
          const closeoutVetoes = Array.isArray(data.vetoed_case_ids)
            ? data.vetoed_case_ids
            : (Array.isArray(data.matrix) ? data.matrix : [])
                .filter((r) => r.closeout_vetoed)
                .map((r) => r.case_id);
          data.promotion_gate = evaluatePromotionGate({
            incidents: data.recent_incidents || [],
            autoRules: data.admission_summary?.auto_rules || [],
            ppcCards: data.ppc_cards || [],
            errataItems: data.errata_items || [],
            presetItems: data.preset_items || [],
            contrastItems: data.contrast_items || [],
            clusterAudit: data.cluster_audit || null,
            closeoutVetoes,
          });
          try {
            data.provenance_summary = buildProvenanceSummary(defaultProvenanceDir());
          } catch {}
          const macM5 = readMacVisualGalleryPool(data.prov_used_hits || {});
          const remotePools = Array.isArray(data.remote_pools) ? data.remote_pools : [];
          const poolMap = new Map(remotePools.map((p) => [p.id, p]));
          poolMap.set("M5", macM5.summary);
          const orderedPools = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"].map((pid) => poolMap.get(pid)).filter(Boolean);
          const totalAssets = orderedPools.reduce((acc, p) => acc + Number(p.count || 0), 0);
          const totalIntakeHits = orderedPools.reduce((acc, p) => acc + Number(p.intake_hits || 0), 0);
          const aggPromo = { PROMOTED: 0, WATCH: 0, HELD: 0, DEMOTED: 0 };
          for (const p of orderedPools) {
            for (const k of ["PROMOTED", "WATCH", "HELD", "DEMOTED"]) {
              aggPromo[k] += Number(p.promo_counts?.[k] || 0);
            }
          }
          data.asset_catalog = {
            total_assets: totalAssets,
            total_intake_hits: totalIntakeHits,
            promo_counts: aggPromo,
            latest_delta: data.latest_delta || { case_id: "", ts_ms: 0, added_count: 0, items: [] },
            pools: orderedPools,
          };
          if (reqPool === "M5") {
            const m5Slice = macM5.allItems.slice(reqOffset, reqOffset + reqLimit);
            data.pool_detail = {
              pool_id: "M5",
              label: "永久视觉画廊",
              host: "mac",
              total: macM5.allItems.length,
              offset: reqOffset,
              limit: reqLimit,
              has_more: reqOffset + m5Slice.length < macM5.allItems.length,
              items: m5Slice,
            };
          }
          delete data.remote_pools;
          delete data.prov_used_hits;
          delete data.errata_items;
          delete data.preset_items;
          delete data.contrast_items;
        }
        return enforceToolPayloadBudget(data);
      });
      return { content: [{ type: "text", text: `${safeData.matrix?.length || 0} cases, ${safeData.asset_catalog?.total_assets || 0} assets` }], structuredContent: safeData };
    } catch (e) {
      const em = String(e?.message || e).slice(0, 2000);
      return { isError: true, content: [{ type: "text", text: em }], structuredContent: { ok: false, error: em } };
    }
  },
);

registerAppTool(
  server,
  "cockpit_trace_timeline",
  {
    description: "On-demand 0-Token distributed trace timeline across main + multi-level nested subagents with per-turn model/effort/TTFT/stream/tokens and Mac<->Win clock calibration.",
    inputSchema: z.object({
      root_id: z.string().optional().describe("Optional root conversation UUID."),
      max_turns: z.number().int().min(10).max(200).optional().describe("Optional max turns per agent lane (default 60)."),
      case_id: z.string().optional().describe("Optional case_id context."),
    }),
    _meta: { ui: { visibility: ["app"] } },
  },
  async ({ root_id, max_turns, case_id }) => {
    const rid = typeof root_id === "string" ? root_id.trim() : "";
    if (rid && !UUID_RE.test(rid) && !CODEX_ROOT_ID_RE.test(rid)) {
      return { isError: true, content: [{ type: "text", text: "Invalid root_id" }], structuredContent: { ok: false, error: "Invalid root_id" } };
    }
    const cid = typeof case_id === "string" ? case_id.trim() : "";
    if (cid && !isSafeCaseId(cid)) {
      return { isError: true, content: [{ type: "text", text: "Invalid case_id" }], structuredContent: { ok: false, error: "Invalid case_id" } };
    }
    try {
      if (!V2_HEALTH_DISABLE && (!lastClockCalibration.calibrated_at || Date.now() - lastClockCalibration.calibrated_at > 30_000)) {
        await probeV2SupervisorHealth();
      }
      let localData = buildTraceTimeline({
        agyDataDir: AGY_DATA_DIR,
        codexDataDir: CODEX_DATA_DIR,
        DatabaseSyncCtor: _DatabaseSync,
        rootId: rid,
        maxTurns: max_turns || 60,
        clockOffsetMs: lastClockCalibration.clock_offset_ms,
        clockMeta: lastClockCalibration,
        remoteSpans: [],
        lineageEvents: [],
      });
      let targetCid = cid;
      if (!targetCid && localData?.ok !== false && Array.isArray(localData?.lanes) && localData.lanes.length > 0) {
        const hintSrc = `${localData.lanes[0]?.title || ""} ${localData.lanes[0]?.focus || ""}`;
        const mCid = hintSrc.match(/\b((?:V\d{2}[a-z]?|S\d{2}|CMP|SMOKE)_[A-Za-z0-9_.-]+|(?:V\d{2}[a-z]?|S\d{2}))\b/i);
        if (mCid && isSafeCaseId(mCid[1])) targetCid = mCid[1];
      }
      const pinnedRootId = rid || (localData?.ok !== false ? String(localData?.root_id || "") : "");
      let remoteSpans = [];
      let lineageEvents = [];
      let remoteSpansErr = "";
      if (!V2_HEALTH_DISABLE && targetCid) {
        try {
          const rSp = await singleflight(`case_spans:${targetCid}`, () => runSimPython(`${PY_OPEN_V2_DB_RO}\n${PY_CASE_TIMING_SPANS}`, { case_id: targetCid }, 3500));
          if (rSp && Array.isArray(rSp.spans)) remoteSpans = rSp.spans;
          if (rSp && Array.isArray(rSp.lineage_events)) lineageEvents = rSp.lineage_events;
        } catch (re) {
          remoteSpansErr = String(re?.message || re).slice(0, 120);
        }
      }
      const data = (remoteSpans.length > 0 || lineageEvents.length > 0)
        ? buildTraceTimeline({
            agyDataDir: AGY_DATA_DIR,
            codexDataDir: CODEX_DATA_DIR,
            DatabaseSyncCtor: _DatabaseSync,
            rootId: pinnedRootId,
            caseId: targetCid,
            maxTurns: max_turns || 60,
            clockOffsetMs: lastClockCalibration.clock_offset_ms,
            clockMeta: lastClockCalibration,
            remoteSpans,
            lineageEvents,
          })
        : localData;
      if (remoteSpansErr) data.remote_spans_err = remoteSpansErr;
      const safeData = enforceToolPayloadBudget(data);
      return {
        content: [{ type: "text", text: `root=${safeData.root_id || "none"} lanes=${safeData.lanes?.length || 0} turns=${safeData.total_turns ?? 0}` }],
        structuredContent: safeData,
      };
    } catch (e) {
      const em = String(e?.message || e).slice(0, 2000);
      return { isError: true, content: [{ type: "text", text: em }], structuredContent: { ok: false, error: em } };
    }
  },
);

const transport = new StdioServerTransport();
await server.connect(transport);
