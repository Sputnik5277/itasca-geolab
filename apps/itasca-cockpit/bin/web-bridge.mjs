#!/usr/bin/env node
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import zlib from "node:zlib";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const PLUGIN_ROOT = path.resolve(__dirname, "..");

export const ALLOWED_TOOLS = new Set([
  "open_itasca_cockpit",
  "cockpit_host_status",
  "cockpit_list_cases",
  "cockpit_get_plot_image",
  "cockpit_get_plot_thumbs",
  "cockpit_search_fts",
  "cockpit_parity_evolution",
  "cockpit_trace_timeline",
]);

const VALID_TABS = new Set(["pulse", "cases", "parity", "fts", "links"]);
const MAX_BODY_BYTES = 64 * 1024;
const MAX_STDERR_CHARS = 16 * 1024;
const MAX_STDOUT_LINE_BYTES = 2 * 1024 * 1024;
const MAX_IN_FLIGHT = 4; // Matches AGENTS.md hard limit: in-flight tools/call <= 4
const DEFAULT_CALL_TIMEOUT_MS = 35_000;
const RESTART_BACKOFF_MS = 2_000;
const SESSION_COOKIE_NAME = "itasca_session";
const SESSION_TTL_SECONDS = 30 * 24 * 3600; // 30 days
const DEFAULT_AUTH_PATH = path.join(
  process.env.HOME || "/Users/l",
  ".gemini",
  "antigravity",
  "itasca-cockpit",
  "web-auth.json",
);

export function loadAuthConfig(authPath = DEFAULT_AUTH_PATH) {
  const raw = fs.readFileSync(authPath, "utf8");
  const cfg = JSON.parse(raw);
  if (
    !cfg ||
    typeof cfg.salt !== "string" ||
    cfg.salt.length < 16 ||
    typeof cfg.passcodeHash !== "string" ||
    !/^[0-9a-f]{64}$/i.test(cfg.passcodeHash) ||
    typeof cfg.cookieSecret !== "string" ||
    cfg.cookieSecret.length < 32
  ) {
    throw new Error("Invalid or weak web-auth.json configuration");
  }
  const passcodeHashBuf = Buffer.from(cfg.passcodeHash, "hex");
  return {
    version: Number(cfg.version || 1),
    salt: cfg.salt,
    passcodeHashBuf,
    passcodeFp: cfg.passcodeHash.slice(0, 12),
    cookieSecret: cfg.cookieSecret,
    scrypt: cfg.scrypt || { N: 16384, r: 8, p: 1, keylen: 32 },
  };
}

export function verifyPasscodeAsync(passcode, authCfg) {
  if (typeof passcode !== "string" || !passcode || passcode.length > 256) {
    return Promise.resolve(false);
  }
  const normalized = passcode.trim();
  const { N = 16384, r = 8, p = 1, keylen = 32 } = authCfg.scrypt || {};
  return new Promise((resolve) => {
    crypto.scrypt(normalized, authCfg.salt, keylen, { N, r, p }, (err, derived) => {
      if (err || !derived || derived.length !== authCfg.passcodeHashBuf.length) {
        resolve(false);
        return;
      }
      resolve(crypto.timingSafeEqual(derived, authCfg.passcodeHashBuf));
    });
  });
}

export function signSessionToken(authCfg, ttlSeconds = SESSION_TTL_SECONDS, nowSec = Math.floor(Date.now() / 1000)) {
  const jti = crypto.randomBytes(12).toString("base64url");
  const payloadObj = {
    v: authCfg.version,
    pf: authCfg.passcodeFp || "",
    jti,
    exp: nowSec + ttlSeconds,
  };
  const payload = Buffer.from(JSON.stringify(payloadObj), "utf8").toString("base64url");
  const sig = crypto.createHmac("sha256", authCfg.cookieSecret).update(payload).digest("base64url");
  return `${payload}.${sig}`;
}

export function verifySessionToken(
  token,
  authCfg,
  nowSec = Math.floor(Date.now() / 1000),
  revokedJtis = null,
) {
  if (typeof token !== "string" || !token.includes(".")) return null;
  const parts = token.split(".");
  if (parts.length !== 2) return null;
  const [payloadB64, sigB64] = parts;
  const expectedSig = crypto.createHmac("sha256", authCfg.cookieSecret).update(payloadB64).digest("base64url");
  const a = Buffer.from(sigB64, "utf8");
  const b = Buffer.from(expectedSig, "utf8");
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) return null;
  try {
    const parsed = JSON.parse(Buffer.from(payloadB64, "base64url").toString("utf8"));
    if (Number(parsed?.v) !== authCfg.version) return null;
    if (authCfg.passcodeFp && parsed?.pf !== authCfg.passcodeFp) return null;
    if (typeof parsed?.exp !== "number" || parsed.exp <= nowSec) return null;
    if (revokedJtis && parsed?.jti && revokedJtis.has(parsed.jti)) return null;
    return parsed;
  } catch {
    return null;
  }
}

function parseCookies(cookieHeader) {
  const out = {};
  if (typeof cookieHeader !== "string" || !cookieHeader) return out;
  for (const part of cookieHeader.split(";")) {
    const idx = part.indexOf("=");
    if (idx <= 0) continue;
    const k = part.slice(0, idx).trim();
    const v = part.slice(idx + 1).trim();
    if (k) out[k] = v;
  }
  return out;
}

function getClientIp(req) {
  const remote = req.socket?.remoteAddress || "unknown";
  const isLoopback = remote === "127.0.0.1" || remote === "::1" || remote === "::ffff:127.0.0.1";
  const xff = req.headers["x-forwarded-for"];
  if (isLoopback && typeof xff === "string" && xff.trim()) {
    const hops = xff.split(",").map((s) => s.trim()).filter(Boolean);
    for (let i = hops.length - 1; i >= 0; i--) {
      if (hops[i] !== "127.0.0.1" && hops[i] !== "::1") return hops[i];
    }
  }
  return remote;
}

function isHttpsRequest(req) {
  const proto = String(req.headers["x-forwarded-proto"] || "").toLowerCase();
  if (proto === "https") return true;
  const host = String(req.headers.host || "").toLowerCase();
  return host.includes(".ts.net");
}

function isPureLocalRequest(req) {
  const remote = req.socket?.remoteAddress || "";
  const isLoopback = remote === "127.0.0.1" || remote === "::1" || remote === "::ffff:127.0.0.1";
  const host = String(req.headers.host || "").toLowerCase();
  return isLoopback && !req.headers["x-forwarded-for"] && !host.includes(".ts.net");
}

class LoginRateLimiter {
  constructor({ windowMs = 15 * 60_000, maxPerIp = 5 } = {}) {
    this.windowMs = windowMs;
    this.maxPerIp = maxPerIp;
    this.byIp = new Map();
  }

  _prune(list, now) {
    const cutoff = now - this.windowMs;
    while (list.length > 0 && list[0] <= cutoff) list.shift();
  }

  check(ip, now = Date.now()) {
    const list = this.byIp.get(ip);
    if (list) {
      this._prune(list, now);
      if (list.length === 0) this.byIp.delete(ip);
      else if (list.length >= this.maxPerIp) {
        return { allowed: false, retryAfterSec: Math.max(1, Math.ceil((list[0] + this.windowMs - now) / 1000)) };
      }
    }
    return { allowed: true, retryAfterSec: 0 };
  }

  recordFailure(ip, now = Date.now()) {
    if (!this.byIp.has(ip)) {
      if (this.byIp.size >= 2000) {
        const oldestKey = this.byIp.keys().next().value;
        this.byIp.delete(oldestKey);
      }
      this.byIp.set(ip, []);
    }
    const list = this.byIp.get(ip);
    this._prune(list, now);
    list.push(now);
  }

  clearIp(ip) {
    this.byIp.delete(ip);
  }
}

export function buildLoginPageHtml() {
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
<meta name="apple-mobile-web-app-title" content="Itasca 驾驶舱" />
<link rel="manifest" href="/manifest.webmanifest" />
<link rel="icon" type="image/svg+xml" href="/icon.svg" />
<link rel="apple-touch-icon" sizes="180x180" href="/icon-180.png" />
<title>Itasca 驾驶舱 · 验证</title>
<style>
:root { --bg:#0f1114; --card:#16191d; --fg:#eceef1; --fg2:#939ba6; --bd:rgba(236,238,241,.12); --acc:#2dd4bf; --acc-fg:#0b1315; --err:#f87171; }
@media (prefers-color-scheme: light) {
  :root { --bg:#f5f7fb; --card:#ffffff; --fg:#111827; --fg2:#4b5563; --bd:rgba(17,24,39,.13); --acc:#0f766e; --acc-fg:#ffffff; --err:#b91c1c; }
}
* { box-sizing:border-box; }
html,body { margin:0; padding:0; width:100%; height:100%; height:100dvh; background:var(--bg); color:var(--fg); font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC",sans-serif; font-size:14px; line-height:1.5; display:flex; align-items:center; justify-content:center; padding:env(safe-area-inset-top,16px) 20px env(safe-area-inset-bottom,16px); }
.card { width:100%; max-width:340px; background:var(--card); border:1px solid var(--bd); border-radius:16px; padding:24px 20px; }
.head { display:flex; align-items:center; gap:12px; margin-bottom:16px; }
.head img { width:40px; height:40px; border-radius:8px; }
.title { font-size:18px; font-weight:600; margin:0; }
.sub { font-size:13px; color:var(--fg2); margin:4px 0 0; }
input { width:100%; padding:12px; border-radius:8px; border:1px solid var(--bd); background:var(--bg); color:var(--fg); font-size:14px; font-family:ui-monospace,"SF Mono",Menlo,monospace; letter-spacing:.04em; outline:none; }
input:focus { border-color:var(--acc); }
input:focus-visible, button:focus-visible { outline:2px solid var(--acc); outline-offset:2px; }
button { width:100%; margin-top:12px; padding:12px; border:0; border-radius:8px; background:var(--acc); color:var(--acc-fg); font-size:14px; font-weight:600; cursor:pointer; }
button:disabled { opacity:.6; }
.err { margin-top:12px; font-size:13px; color:var(--err); min-height:20px; }
@media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation:none !important; transition:none !important; } }
</style>
</head>
<body>
<form class="card" id="login-form" autocomplete="off">
  <div class="head">
    <img src="/icon-180.png" alt="Itasca" />
    <div>
      <h1 class="title">Itasca 驾驶舱</h1>
      <p class="sub">输入访问口令 · 30 天内免重复验证</p>
    </div>
  </div>
  <input id="pass" type="password" inputmode="text" autocapitalize="characters" spellcheck="false" placeholder="XXXXX-XXXXX-XXXXX-XXXXX" required autofocus />
  <button type="submit" id="btn">进入驾驶舱</button>
  <div class="err" id="err"></div>
</form>
<script>
(() => {
  const form = document.getElementById("login-form");
  const input = document.getElementById("pass");
  const btn = document.getElementById("btn");
  const err = document.getElementById("err");
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.textContent = "";
    btn.disabled = true;
    btn.textContent = "验证中…";
    try {
      const resp = await fetch("/api/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-Cockpit-Bridge": "1" },
        body: JSON.stringify({ passcode: input.value.trim() }),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data.ok) {
        window.location.reload();
        return;
      }
      err.textContent = data.error || ("验证失败 (" + resp.status + ")");
    } catch (ex) {
      err.textContent = "网络异常，请重试";
    } finally {
      btn.disabled = false;
      btn.textContent = "进入驾驶舱";
    }
  });
})();
</script>
</body>
</html>`;
}

function isTailscaleCgnatIp(hostname) {
  const m = /^100\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(hostname);
  if (!m) return false;
  const o2 = Number(m[1]);
  const o3 = Number(m[2]);
  const o4 = Number(m[3]);
  return o2 >= 64 && o2 <= 127 && o3 <= 255 && o4 <= 255;
}

export function isAllowedHostHeader(hostHeader, extraHosts = []) {
  if (typeof hostHeader !== "string" || !hostHeader.trim()) return false;
  let parsed;
  try {
    parsed = new URL(`http://${hostHeader.trim()}`);
  } catch {
    return false;
  }
  const h = parsed.hostname.toLowerCase();
  if (h === "127.0.0.1" || h === "localhost" || h === "[::1]" || h === "::1") return true;
  if (h.endsWith(".ts.net") && h.length > 7 && !h.includes("..")) return true;
  if (isTailscaleCgnatIp(h)) return true;
  if (extraHosts.some((allowed) => allowed.toLowerCase() === h)) return true;
  return false;
}

export class McpStdioBridge {
  constructor(options = {}) {
    this.serverPath = options.serverPath || path.join(PLUGIN_ROOT, "bin", "server.mjs");
    this.nodeBin = options.nodeBin || process.execPath;
    this.env = options.env || process.env;
    this.callTimeoutMs = options.callTimeoutMs || DEFAULT_CALL_TIMEOUT_MS;
    this.initTimeoutMs = options.initTimeoutMs || 10_000;
    this.restartBackoffMs = options.restartBackoffMs ?? RESTART_BACKOFF_MS;

    this.proc = null;
    this.stderrRing = "";
    this.nextId = 1;
    this.pending = new Map();
    this.readyPromise = null;
    this.ready = false;
    this.closed = false;
    this.lastExitAt = 0;
    this.restartCount = 0;
    this.startedAt = null;
  }

  status() {
    return {
      ready: this.ready,
      pid: this.proc && !this.proc.killed && this.proc.exitCode === null ? this.proc.pid : null,
      pendingCount: this.pending.size,
      restartCount: this.restartCount,
      startedAt: this.startedAt,
      lastExitAt: this.lastExitAt || null,
    };
  }

  async ensureReady() {
    if (this.closed) throw new Error("Bridge is closed");
    if (this.ready && this.proc && this.proc.exitCode === null) return;
    if (this.readyPromise) return this.readyPromise;

    this.readyPromise = (async () => {
      const elapsed = Date.now() - this.lastExitAt;
      if (this.lastExitAt > 0 && elapsed < this.restartBackoffMs) {
        await new Promise((r) => setTimeout(r, this.restartBackoffMs - elapsed));
      }
      if (this.closed) throw new Error("Bridge is closed");
      await this._spawnAndHandshake();
    })();

    try {
      await this.readyPromise;
    } finally {
      this.readyPromise = null;
    }
  }

  _reapProc(proc) {
    if (!proc || proc.exitCode !== null) return;
    try {
      proc.kill("SIGTERM");
    } catch {}
    const killTimer = setTimeout(() => {
      if (proc.exitCode === null) {
        try {
          proc.kill("SIGKILL");
        } catch {}
      }
    }, 1_500);
    killTimer.unref?.();
  }

  async _spawnAndHandshake() {
    const proc = spawn(this.nodeBin, [this.serverPath], {
      stdio: ["pipe", "pipe", "pipe"],
      env: { ...this.env },
    });
    this.proc = proc;
    this.ready = false;
    this.startedAt = new Date().toISOString();

    // Per-child isolated stdout buffer prevents stale child output from corrupting framing
    let childBuf = "";

    const onTerminate = (reason) => {
      if (this.proc !== proc) return;
      this.ready = false;
      this.proc = null;
      this.lastExitAt = Date.now();
      this.restartCount += 1;
      for (const [, entry] of this.pending) {
        clearTimeout(entry.timer);
        entry.reject(new Error(`MCP server exited (${reason})`));
      }
      this.pending.clear();
    };

    // Guard against async EPIPE on stdin when child exits mid-write
    proc.stdin.on("error", (err) => {
      onTerminate(`stdin:${err?.code || err?.message || "error"}`);
      this._reapProc(proc);
    });

    proc.stderr.on("data", (chunk) => {
      if (this.proc !== proc) return;
      this.stderrRing += chunk.toString("utf8");
      if (this.stderrRing.length > MAX_STDERR_CHARS) {
        this.stderrRing = this.stderrRing.slice(-MAX_STDERR_CHARS);
      }
    });

    proc.stdout.on("data", (chunk) => {
      if (this.proc !== proc) return;
      childBuf += chunk.toString("utf8");
      if (childBuf.length > MAX_STDOUT_LINE_BYTES && !childBuf.includes("\n")) {
        childBuf = "";
        onTerminate("stdout_line_overflow");
        this._reapProc(proc);
        return;
      }
      let nl;
      while ((nl = childBuf.indexOf("\n")) >= 0) {
        const line = childBuf.slice(0, nl).trim();
        childBuf = childBuf.slice(nl + 1);
        if (!line) continue;
        let msg;
        try {
          msg = JSON.parse(line);
        } catch {
          continue;
        }
        if (msg.id !== undefined && this.pending.has(msg.id)) {
          const entry = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          clearTimeout(entry.timer);
          if (msg.error) {
            entry.reject(new Error(msg.error.message || JSON.stringify(msg.error)));
          } else {
            entry.resolve(msg.result);
          }
        }
      }
    });

    proc.on("error", (err) => onTerminate(err.message));
    proc.on("exit", (code, sig) => onTerminate(`code=${code} sig=${sig}`));

    try {
      await this._rawRequest(
        "initialize",
        {
          protocolVersion: "2024-11-05",
          capabilities: {},
          clientInfo: { name: "itasca-cockpit-web-bridge", version: "1.0.0" },
        },
        this.initTimeoutMs,
      );
      this._rawNotify("notifications/initialized", {});
      this.ready = true;
    } catch (err) {
      // Reap failed/timed-out child so retries never leak zombie servers
      if (this.proc === proc) {
        this.proc = null;
        this.ready = false;
        this.lastExitAt = Date.now();
      }
      this._reapProc(proc);
      throw err;
    }
  }

  _rawNotify(method, params) {
    if (!this.proc || !this.proc.stdin || this.proc.stdin.destroyed || !this.proc.stdin.writable) {
      throw new Error("MCP stdin unavailable");
    }
    this.proc.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", method, params })}\n`);
  }

  _rawRequest(method, params, timeoutMs = this.callTimeoutMs) {
    if (!this.proc || !this.proc.stdin || this.proc.stdin.destroyed || !this.proc.stdin.writable) {
      return Promise.reject(new Error("MCP stdin unavailable"));
    }
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`MCP request timeout (${timeoutMs}ms): ${method}`));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer });
      try {
        this.proc.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", id, method, params })}\n`);
      } catch (err) {
        this.pending.delete(id);
        clearTimeout(timer);
        reject(err);
      }
    });
  }

  async callTool(name, args = {}) {
    if (!ALLOWED_TOOLS.has(name)) {
      const err = new Error(`Tool not allowed: ${name}`);
      err.statusCode = 403;
      throw err;
    }
    await this.ensureReady();
    return this._rawRequest("tools/call", { name, arguments: args || {} });
  }

  async close() {
    this.closed = true;
    this.ready = false;
    const proc = this.proc;
    this.proc = null;
    for (const [, entry] of this.pending) {
      clearTimeout(entry.timer);
      entry.reject(new Error("Bridge closed"));
    }
    this.pending.clear();
    if (proc && proc.exitCode === null) {
      proc.kill("SIGTERM");
      await new Promise((resolve) => {
        const killTimer = setTimeout(() => {
          try {
            proc.kill("SIGKILL");
          } catch {}
          resolve();
        }, 2_000);
        proc.once("exit", () => {
          clearTimeout(killTimer);
          resolve();
        });
      });
    }
  }
}

function readCachedAsset(filePath, cacheEntry) {
  const st = fs.statSync(filePath);
  if (cacheEntry.mtimeMs === st.mtimeMs && cacheEntry.size === st.size && cacheEntry.raw) {
    return cacheEntry;
  }
  const raw = fs.readFileSync(filePath);
  const hash = crypto.createHash("sha256").update(raw).digest("hex").slice(0, 16);
  const head = raw.subarray(0, 256).toString("utf8");
  const buildMatch = head.match(/data-build-id="([0-9a-f]{8})"/i);
  cacheEntry.mtimeMs = st.mtimeMs;
  cacheEntry.size = st.size;
  cacheEntry.raw = raw;
  cacheEntry.etag = `"${hash}"`;
  cacheEntry.buildId = buildMatch ? buildMatch[1].toLowerCase() : "";
  cacheEntry.br = zlib.brotliCompressSync(raw, {
    params: { [zlib.constants.BROTLI_PARAM_QUALITY]: 5 },
  });
  cacheEntry.gz = zlib.gzipSync(raw, { level: 6 });
  return cacheEntry;
}

function pickEncoding(req) {
  const ae = String(req.headers["accept-encoding"] || "").toLowerCase();
  if (/\bbr\b/.test(ae)) return "br";
  if (/\bgzip\b/.test(ae)) return "gzip";
  return "identity";
}

function etagMatches(ifNoneMatch, etag) {
  if (!ifNoneMatch || !etag) return false;
  const cleanTarget = etag.replace(/^W\//, "").trim();
  return String(ifNoneMatch)
    .split(",")
    .some((part) => {
      const token = part.trim();
      if (token === "*") return true;
      return token.replace(/^W\//, "").trim() === cleanTarget;
    });
}

function sendDynamicCompressed(req, res, statusCode, headers, textOrBuf) {
  const raw = Buffer.isBuffer(textOrBuf) ? textOrBuf : Buffer.from(String(textOrBuf), "utf8");
  const outHeaders = { ...headers, Vary: "Accept-Encoding" };
  let body = raw;
  if (raw.length >= 1024) {
    const enc = pickEncoding(req);
    if (enc === "br") {
      body = zlib.brotliCompressSync(raw, {
        params: { [zlib.constants.BROTLI_PARAM_QUALITY]: 4 },
      });
      outHeaders["Content-Encoding"] = "br";
    } else if (enc === "gzip") {
      body = zlib.gzipSync(raw, { level: 4 });
      outHeaders["Content-Encoding"] = "gzip";
    }
  }
  outHeaders["Content-Length"] = String(body.length);
  res.writeHead(statusCode, outHeaders);
  res.end(body);
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    req.on("data", (chunk) => {
      total += chunk.length;
      if (total > MAX_BODY_BYTES) {
        const err = new Error("Payload too large");
        err.statusCode = 413;
        reject(err);
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => {
      try {
        const raw = Buffer.concat(chunks).toString("utf8");
        resolve(raw ? JSON.parse(raw) : {});
      } catch {
        const err = new Error("Invalid JSON body");
        err.statusCode = 400;
        reject(err);
      }
    });
    req.on("error", reject);
  });
}

function isSameOriginAllowed(req, extraHosts = []) {
  const host = req.headers.host;
  if (!isAllowedHostHeader(host, extraHosts)) {
    return false;
  }
  const secFetchSite = req.headers["sec-fetch-site"];
  if (secFetchSite && secFetchSite !== "same-origin" && secFetchSite !== "none") {
    return false;
  }
  const origin = req.headers.origin;
  if (origin) {
    try {
      const u = new URL(origin);
      if (u.host.toLowerCase() !== host.trim().toLowerCase()) return false;
    } catch {
      return false;
    }
  }
  return true;
}

export function buildHostShellHtml({ initialTab = "", initialCase = "", forcedTheme = "", buildId = "" } = {}) {
  const safeTab = VALID_TABS.has(initialTab) ? initialTab : "";
  const safeCase = typeof initialCase === "string" ? initialCase.slice(0, 120) : "";
  const safeTheme = forcedTheme === "light" || forcedTheme === "dark" ? forcedTheme : "";
  const safeBuildId = typeof buildId === "string" && /^[0-9a-f]{8}$/i.test(buildId.trim()) ? buildId.trim().toLowerCase() : "";
  const iframeSrc = safeBuildId ? `/cockpit.html?v=${safeBuildId}` : "/cockpit.html";
  const bootConfig = JSON.stringify({
    initialTab: safeTab,
    initialCase: safeCase,
    forcedTheme: safeTheme,
    buildId: safeBuildId,
  }).replace(/</g, "\\u003c");

  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
<meta name="apple-mobile-web-app-title" content="Itasca 驾驶舱" />
<meta name="theme-color" content="#0f1114" media="(prefers-color-scheme: dark)" />
<meta name="theme-color" content="#f5f7fb" media="(prefers-color-scheme: light)" />
<link rel="manifest" href="/manifest.webmanifest" />
<link rel="icon" type="image/svg+xml" href="/icon.svg" />
<link rel="apple-touch-icon" sizes="180x180" href="/icon-180.png" />
<title>Itasca 驾驶舱</title>
<style>
:root { --shell-bg: #0f1114; }
@media (prefers-color-scheme: light) { :root { --shell-bg: #f5f7fb; } }
:root[data-theme="dark"] { --shell-bg: #020617; }
:root[data-theme="light"] { --shell-bg: #f5f7fb; }
* { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  width: 100%;
  height: 100%;
  height: 100dvh;
  overflow: hidden;
  background: var(--shell-bg);
  -webkit-text-size-adjust: 100%;
}
body {
  padding-top: env(safe-area-inset-top, 0px);
  padding-bottom: env(safe-area-inset-bottom, 0px);
  padding-left: env(safe-area-inset-left, 0px);
  padding-right: env(safe-area-inset-right, 0px);
}
#cockpit-frame {
  display: block;
  width: 100%;
  height: 100%;
  border: 0;
  background: var(--shell-bg);
}
</style>
</head>
<body>
<iframe id="cockpit-frame" src="${iframeSrc}" title="Itasca 驾驶舱"></iframe>
<script>
(() => {
  const BOOT = ${bootConfig};
  const frame = document.getElementById("cockpit-frame");
  const mediaDark = window.matchMedia("(prefers-color-scheme: dark)");
  const BUILD_ID_RE = /^[0-9a-f]{8}$/i;
  const UPGRADE_COOLDOWN_MS = 15000;
  let loadedBuildId = BOOT.buildId || "";
  let lastUpgradeAt = 0;
  let frameGen = 0;

  function currentTheme() {
    if (BOOT.forcedTheme) return BOOT.forcedTheme;
    return mediaDark.matches ? "dark" : "light";
  }

  function syncShellTheme(theme) {
    document.documentElement.dataset.theme = theme;
  }

  syncShellTheme(currentTheme());

  let initialized = false;
  let deepLinkSent = false;
  const SCROLL_STORAGE_KEY = "itasca_cockpit_mobile_scroll_v1";
  const TAB_STORAGE_KEY = "itasca_cockpit_mobile_tab_v1";

  function saveState(tab, scrollMap) {
    try {
      if (tab) sessionStorage.setItem(TAB_STORAGE_KEY, tab);
      if (scrollMap) sessionStorage.setItem(SCROLL_STORAGE_KEY, JSON.stringify(scrollMap));
    } catch {}
  }

  function loadState() {
    try {
      const tab = sessionStorage.getItem(TAB_STORAGE_KEY) || "";
      const raw = sessionStorage.getItem(SCROLL_STORAGE_KEY);
      const scrollMap = raw ? JSON.parse(raw) : {};
      return { tab, scrollMap: scrollMap && typeof scrollMap === "object" ? scrollMap : {} };
    } catch {
      return { tab: "", scrollMap: {} };
    }
  }

  function installMobileScrollGuard() {
    let doc;
    try {
      doc = frame && frame.contentDocument;
    } catch {
      return;
    }
    if (!doc || doc.documentElement.dataset.mobileScrollGuard === "1") return;
    const allPanes = doc.querySelectorAll(".tab-pane");
    if (!allPanes.length) return;
    doc.documentElement.dataset.mobileScrollGuard = "1";

    const persisted = loadState();
    const stableScroll = Object.assign({}, persisted.scrollMap);
    let lastUserInputAt = 0;
    let lastTabSwitchAt = 0;
    let pendingRestorePaneId = "";
    let restoredAfterReload = false;

    // Prevent accidental pull-to-refresh while scrolling panes on mobile
    const style = doc.createElement("style");
    style.textContent = "html,body,.tab-pane{overscroll-behavior-y:contain;-webkit-overflow-scrolling:touch;overflow-anchor:auto;}";
    (doc.head || doc.documentElement).appendChild(style);

    let saveTimer = null;
    const scheduleSaveState = (tab, scrollMap) => {
      if (saveTimer) clearTimeout(saveTimer);
      saveTimer = setTimeout(() => {
        saveTimer = null;
        saveState(tab, scrollMap);
      }, 150);
    };

    // Physical root-cause fix for iOS Safari scroll-to-top during 5s innerHTML rebuilds:
    // Lock element min-height during innerHTML replacement (re-entrant safe via WeakMap) and preserve active .tab-pane.scrollTop
    try {
      const win = frame.contentWindow;
      const desc = win && win.Element && Object.getOwnPropertyDescriptor(win.Element.prototype, "innerHTML");
      const minHOrig = new WeakMap();
      if (desc && typeof desc.set === "function" && typeof desc.get === "function") {
        Object.defineProperty(win.Element.prototype, "innerHTML", {
          configurable: true,
          enumerable: desc.enumerable,
          get() {
            return desc.get.call(this);
          },
          set(val) {
            const pane = this.closest ? this.closest(".tab-pane.active") : null;
            const prevTop = pane ? pane.scrollTop : 0;
            const shouldLock = Boolean(pane && prevTop > 0 && this !== pane && this.style);
            if (shouldLock) {
              const h = this.offsetHeight || 0;
              if (h > 40) {
                if (!minHOrig.has(this)) minHOrig.set(this, this.style.minHeight || "");
                this.style.minHeight = h + "px";
              }
            }
            desc.set.call(this, val);
            if (pane && prevTop > 0) {
              const maxS = Math.max(0, pane.scrollHeight - pane.clientHeight);
              const target = Math.min(prevTop, maxS);
              if (Math.abs(pane.scrollTop - target) > 2) {
                pane.scrollTop = target;
              }
              requestAnimationFrame(() => {
                if (minHOrig.has(this)) {
                  this.style.minHeight = minHOrig.get(this) || "";
                  minHOrig.delete(this);
                }
                const max2 = Math.max(0, pane.scrollHeight - pane.clientHeight);
                const t2 = Math.min(prevTop, max2);
                if (pane.classList.contains("active") && Math.abs(pane.scrollTop - t2) > 2) {
                  pane.scrollTop = t2;
                }
              });
            } else if (minHOrig.has(this)) {
              this.style.minHeight = minHOrig.get(this) || "";
              minHOrig.delete(this);
            }
          },
        });
      }
    } catch {}

    const markUserInput = () => {
      lastUserInputAt = Date.now();
      restoredAfterReload = true;
      pendingRestorePaneId = "";
    };
    ["touchstart", "touchmove", "touchend", "wheel", "pointerdown", "keydown"].forEach((evt) => {
      doc.addEventListener(evt, markUserInput, { passive: true, capture: true });
    });

    doc.addEventListener(
      "click",
      (ev) => {
        const t = ev.target && ev.target.closest ? ev.target.closest(".tab-btn") : null;
        if (t && t.dataset && t.dataset.tab) {
          lastTabSwitchAt = Date.now();
          saveState(t.dataset.tab, stableScroll);
        }
      },
      true,
    );

    const getActivePane = () => doc.querySelector(".tab-pane.active");

    const scheduleRestore = (pane) => {
      if (!pane || !pane.id) return;
      const expected = Number(stableScroll[pane.id] || 0);
      if (expected <= 20) return;
      if (Date.now() - lastUserInputAt < 350) return;
      if (Date.now() - lastTabSwitchAt < 400) return;

      const applyIfReset = () => {
        if (!pane.classList.contains("active")) return;
        if (Date.now() - lastUserInputAt < 350) return;
        if (Date.now() - lastTabSwitchAt < 400) return;
        const cur = pane.scrollTop;
        const maxS = Math.max(0, pane.scrollHeight - pane.clientHeight);
        if (maxS <= 20) return;
        if (cur === 0 || (expected - cur > 80 && cur < 40)) {
          pane.scrollTop = Math.min(expected, maxS);
        }
      };

      applyIfReset();
      requestAnimationFrame(applyIfReset);
      setTimeout(applyIfReset, 60);
    };

    const bindPane = (pane) => {
      if (!pane || !pane.id || pane.dataset.scrollGuardBound === "1") return;
      pane.dataset.scrollGuardBound = "1";

      pane.addEventListener(
        "scroll",
        () => {
          const top = pane.scrollTop;
          const userRecent = Date.now() - lastUserInputAt < 500;
          const prev = Number(stableScroll[pane.id] || 0);
          // Only intercept sudden single-frame jump to 0 (>120px drop) caused by DOM rebuild,
          // never fight gradual momentum scrolling back to top.
          if (!userRecent && prev > 120 && top === 0 && Date.now() - lastTabSwitchAt > 400) {
            scheduleRestore(pane);
            return;
          }
          stableScroll[pane.id] = top;
          const activeTab = doc.querySelector(".tab-btn.active")?.dataset?.tab || "";
          scheduleSaveState(activeTab, stableScroll);
        },
        { passive: true },
      );

      const mo = new MutationObserver(() => {
        if (!pane.classList.contains("active")) return;
        if (!restoredAfterReload && pendingRestorePaneId === pane.id) {
          const want = Number(stableScroll[pane.id] || 0);
          const maxS = Math.max(0, pane.scrollHeight - pane.clientHeight);
          if (want > 20 && maxS >= Math.min(want, 120)) {
            restoredAfterReload = true;
            pendingRestorePaneId = "";
            pane.scrollTop = Math.min(want, maxS);
            return;
          }
        }
        scheduleRestore(pane);
      });
      mo.observe(pane, { childList: true, subtree: true });
    };

    allPanes.forEach(bindPane);

    // Fallback guard if a mobile browser scrolls outer window instead of .tab-pane
    let outerStableY = 0;
    window.addEventListener(
      "scroll",
      () => {
        const y = window.scrollY || 0;
        const userRecent = Date.now() - lastUserInputAt < 500;
        if (!userRecent && outerStableY > 120 && y === 0 && Date.now() - lastTabSwitchAt > 400) {
          window.scrollTo(0, outerStableY);
          return;
        }
        outerStableY = y;
      },
      { passive: true },
    );

    // Expose hook for tools/call wrapper to capture & guard active pane around RPC responses
    window.__captureActivePaneScroll = () => {
      const p = getActivePane();
      if (!p || !p.id) return null;
      if (p.scrollTop > 0) stableScroll[p.id] = p.scrollTop;
      return { pane: p, prev: Number(stableScroll[p.id] || p.scrollTop || 0) };
    };
    window.__guardActivePaneScroll = (snap) => {
      if (!snap || !snap.pane) return;
      scheduleRestore(snap.pane);
    };

    if (!BOOT.initialTab && !BOOT.initialCase && persisted.tab) {
      pendingRestorePaneId = "pane-" + persisted.tab;
    } else {
      pendingRestorePaneId = "pane-" + (BOOT.initialTab || "pulse");
    }
  }

  frame.addEventListener("load", installMobileScrollGuard);
  if (frame.contentDocument && frame.contentDocument.readyState === "complete") {
    installMobileScrollGuard();
  }

  function postToFrame(payload) {
    if (!frame || !frame.contentWindow) return;
    frame.contentWindow.postMessage(payload, window.location.origin);
  }

  function maybeUpgradeFrame(nextBuildId) {
    const next = typeof nextBuildId === "string" && BUILD_ID_RE.test(nextBuildId.trim())
      ? nextBuildId.trim().toLowerCase()
      : "";
    if (!next) return false;
    let current = loadedBuildId;
    try {
      const docBuild = frame && frame.contentDocument && frame.contentDocument.documentElement
        ? frame.contentDocument.documentElement.dataset.buildId || ""
        : "";
      if (BUILD_ID_RE.test(docBuild)) current = docBuild.toLowerCase();
    } catch {}
    if (!current) {
      loadedBuildId = next;
      return false;
    }
    if (next === current) {
      loadedBuildId = next;
      return false;
    }
    const now = Date.now();
    if (now - lastUpgradeAt < UPGRADE_COOLDOWN_MS) return false;
    lastUpgradeAt = now;
    loadedBuildId = next;
    frameGen += 1;
    initialized = false;
    deepLinkSent = false;
    if (frame) frame.src = "/cockpit.html?v=" + encodeURIComponent(next);
    return true;
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") return;
    fetch("/health", { cache: "no-store", credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then((info) => {
        if (info && typeof info.appBuildId === "string") {
          maybeUpgradeFrame(info.appBuildId);
        }
      })
      .catch(() => {});
  });

  function sendDeepLinkIfNeeded() {
    if (deepLinkSent) return;
    const savedTab = !BOOT.initialTab && !BOOT.initialCase ? loadState().tab : "";
    const targetTab = BOOT.initialTab || savedTab;
    if (!targetTab && !BOOT.initialCase) return;
    deepLinkSent = true;
    const sc = {};
    if (targetTab) sc.initialTab = targetTab;
    if (BOOT.initialCase) sc.initialCase = BOOT.initialCase;
    postToFrame({
      jsonrpc: "2.0",
      method: "ui/notifications/tool-result",
      params: { structuredContent: sc, content: [] },
    });
  }

  mediaDark.addEventListener("change", () => {
    if (BOOT.forcedTheme) return;
    const t = currentTheme();
    syncShellTheme(t);
    if (initialized) {
      postToFrame({
        jsonrpc: "2.0",
        method: "ui/notifications/host-context-changed",
        params: { theme: t },
      });
    }
  });

  window.addEventListener("message", async (ev) => {
    if (ev.origin !== window.location.origin) return;
    if (!frame || ev.source !== frame.contentWindow) return;
    const msg = ev.data;
    if (!msg || msg.jsonrpc !== "2.0") return;
    const reqGen = frameGen;

    const reply = (result) => {
      if (reqGen !== frameGen || msg.id === undefined) return;
      postToFrame({ jsonrpc: "2.0", id: msg.id, result });
    };
    const replyError = (code, message) => {
      if (reqGen !== frameGen || msg.id === undefined) return;
      postToFrame({ jsonrpc: "2.0", id: msg.id, error: { code, message } });
    };

    if (msg.method === "ui/initialize") {
      const theme = currentTheme();
      syncShellTheme(theme);
      reply({
        protocolVersion: msg.params?.protocolVersion || "2026-01-26",
        hostInfo: { name: "itasca-cockpit-mobile-host", version: "1.0.0" },
        hostCapabilities: {},
        hostContext: { theme },
      });
      return;
    }

    if (msg.method === "ui/notifications/initialized") {
      initialized = true;
      sendDeepLinkIfNeeded();
      return;
    }

    if (msg.method === "tools/call") {
      const name = msg.params?.name;
      const args = msg.params?.arguments || {};
      try {
        const resp = await fetch("/api/mcp", {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-Cockpit-Bridge": "1",
          },
          body: JSON.stringify({ name, arguments: args }),
        });
        const data = await resp.json().catch(() => ({ ok: false, error: "Invalid bridge response" }));
        if (reqGen !== frameGen) return;
        if (!resp.ok) {
          replyError(-32000, data?.error || ("HTTP " + resp.status));
          return;
        }
        if (name === "cockpit_host_status") {
          const srvBuild = data && data.structuredContent && typeof data.structuredContent.app_build_id === "string"
            ? data.structuredContent.app_build_id
            : "";
          if (srvBuild && maybeUpgradeFrame(srvBuild)) {
            return;
          }
        }
        const scrollSnap = typeof window.__captureActivePaneScroll === "function"
          ? window.__captureActivePaneScroll()
          : null;
        reply(data);
        if (scrollSnap && typeof window.__guardActivePaneScroll === "function") {
          setTimeout(() => window.__guardActivePaneScroll(scrollSnap), 0);
        }
      } catch (err) {
        replyError(-32000, err?.message || String(err));
      }
      return;
    }

    if (msg.id !== undefined) {
      reply({});
    }
  });
})();
</script>
</body>
</html>`;
}

export function createWebBridgeServer(options = {}) {
  const host = options.host || "127.0.0.1";
  const port = options.port ?? 19085;
  const appHtmlPath = options.appHtmlPath || path.join(PLUGIN_ROOT, "dist", "app.html");
  const logoPath = options.logoPath || path.join(PLUGIN_ROOT, "assets", "logo.svg");
  const iconPngPath = options.iconPngPath || path.join(PLUGIN_ROOT, "assets", "icon-180.png");
  const icon192Path = options.icon192Path || path.join(PLUGIN_ROOT, "assets", "icon-192.png");
  const icon512Path = options.icon512Path || path.join(PLUGIN_ROOT, "assets", "icon-512.png");
  const bridge = options.bridge || new McpStdioBridge(options.bridgeOptions || {});
  const extraHosts = options.extraHosts || [];
  const maxInFlight = options.maxInFlight ?? MAX_IN_FLIGHT;
  const authEnabled = options.authEnabled ?? true;
  const authCfg = authEnabled
    ? (options.authConfig || loadAuthConfig(options.authConfigPath || process.env.ITASCA_WEB_AUTH_PATH || DEFAULT_AUTH_PATH))
    : null;
  const rateLimiter = new LoginRateLimiter(options.rateLimitOptions || {});
  const revokedJtis = new Map(); // jti -> expSec
  let inFlightLogins = 0;
  const MAX_IN_FLIGHT_LOGINS = 2;

  const pruneRevoked = () => {
    const nowSec = Math.floor(Date.now() / 1000);
    for (const [jti, exp] of revokedJtis) {
      if (exp <= nowSec) revokedJtis.delete(jti);
    }
  };
  const getSession = (req) => {
    if (!authEnabled) return { v: 1 };
    const cookies = parseCookies(req.headers.cookie || "");
    return verifySessionToken(cookies[SESSION_COOKIE_NAME], authCfg, Math.floor(Date.now() / 1000), revokedJtis);
  };
  const isAuthenticated = (req) => Boolean(getSession(req));

  const appHtmlCache = { mtimeMs: 0, size: 0, raw: null, br: null, gz: null, etag: "", buildId: "" };
  const logoCache = { mtimeMs: 0, size: 0, raw: null, br: null, gz: null, etag: "", buildId: "" };
  const iconPngCache = { mtimeMs: 0, size: 0, raw: null, br: null, gz: null, etag: "", buildId: "" };
  const icon192Cache = { mtimeMs: 0, size: 0, raw: null, br: null, gz: null, etag: "", buildId: "" };
  const icon512Cache = { mtimeMs: 0, size: 0, raw: null, br: null, gz: null, etag: "", buildId: "" };
  const getCurrentBuildId = () => {
    try {
      return readCachedAsset(appHtmlPath, appHtmlCache).buildId || "";
    } catch {
      return "";
    }
  };
  let inFlightCalls = 0;

  const manifestJson = JSON.stringify(
    {
      name: "Itasca 驾驶舱",
      short_name: "Itasca",
      description: "Itasca-GeoLab v2 实时运行态五维驾驶舱",
      start_url: "/",
      display: "standalone",
      background_color: "#0f1114",
      theme_color: "#0f1114",
      icons: [
        { src: "/icon-180.png", sizes: "180x180", type: "image/png" },
        { src: "/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any maskable" },
        { src: "/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any maskable" },
        { src: "/icon.svg", sizes: "any", type: "image/svg+xml" },
      ],
    },
    null,
    2,
  );

  const handleRequest = async (req, res) => {
    res.setHeader("X-Content-Type-Options", "nosniff");
    res.setHeader("Referrer-Policy", "no-referrer");

    if (!isAllowedHostHeader(req.headers.host || "", extraHosts)) {
      res.writeHead(403, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify({ ok: false, error: "Forbidden Host header" }));
      return;
    }

    let reqUrl;
    try {
      reqUrl = new URL(req.url || "/", `http://${req.headers.host.trim()}`);
    } catch {
      res.writeHead(400, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify({ ok: false, error: "Malformed request URL" }));
      return;
    }
    const pathname = reqUrl.pathname;

    if (req.method === "GET" && pathname === "/health") {
      if (authEnabled && !isAuthenticated(req) && !isPureLocalRequest(req)) {
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
        res.end(JSON.stringify({ ok: true }));
        return;
      }
      const st = bridge.status();
      res.writeHead(200, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
      res.end(
        JSON.stringify({
          ok: true,
          service: "itasca-cockpit-web-bridge",
          authEnabled,
          inFlightCalls,
          maxInFlight,
          mcp: st,
          appHtmlExists: fs.existsSync(appHtmlPath),
          appBuildId: getCurrentBuildId(),
        }),
      );
      return;
    }

    if (req.method === "POST" && pathname === "/api/login") {
      if (!authEnabled) {
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ ok: true }));
        return;
      }
      if (!isSameOriginAllowed(req, extraHosts) || req.headers["x-cockpit-bridge"] !== "1") {
        res.writeHead(403, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ ok: false, error: "Forbidden cross-origin or missing bridge header" }));
        return;
      }
      const clientIp = getClientIp(req);
      const preGate = rateLimiter.check(clientIp);
      if (!preGate.allowed) {
        res.writeHead(429, {
          "Content-Type": "application/json; charset=utf-8",
          "Retry-After": String(preGate.retryAfterSec),
          "Cache-Control": "no-store",
        });
        res.end(JSON.stringify({ ok: false, error: `尝试次数过多，请 ${preGate.retryAfterSec} 秒后再试` }));
        return;
      }
      if (inFlightLogins >= MAX_IN_FLIGHT_LOGINS) {
        res.writeHead(429, { "Content-Type": "application/json; charset=utf-8", "Retry-After": "2", "Cache-Control": "no-store" });
        res.end(JSON.stringify({ ok: false, error: "登录验证繁忙，请稍后重试" }));
        return;
      }
      inFlightLogins += 1;
      try {
        let body;
        try {
          body = await readJsonBody(req);
        } catch (err) {
          res.writeHead(err?.statusCode || 400, { "Content-Type": "application/json; charset=utf-8" });
          res.end(JSON.stringify({ ok: false, error: err?.message || "Invalid JSON" }));
          return;
        }
        // Double-check rate limit after awaiting body to prevent concurrent burst bypass
        const postGate = rateLimiter.check(clientIp);
        if (!postGate.allowed) {
          res.writeHead(429, {
            "Content-Type": "application/json; charset=utf-8",
            "Retry-After": String(postGate.retryAfterSec),
            "Cache-Control": "no-store",
          });
          res.end(JSON.stringify({ ok: false, error: `尝试次数过多，请 ${postGate.retryAfterSec} 秒后再试` }));
          return;
        }
        const passcode = typeof body?.passcode === "string" ? body.passcode : "";
        const ok = await verifyPasscodeAsync(passcode, authCfg);
        if (!ok) {
          rateLimiter.recordFailure(clientIp);
          res.writeHead(401, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
          res.end(JSON.stringify({ ok: false, error: "口令错误" }));
          return;
        }
        rateLimiter.clearIp(clientIp);
        const token = signSessionToken(authCfg, SESSION_TTL_SECONDS);
        const secureAttr = isHttpsRequest(req) ? "; Secure" : "";
        const expiresUtc = new Date(Date.now() + SESSION_TTL_SECONDS * 1000).toUTCString();
        res.writeHead(200, {
          "Content-Type": "application/json; charset=utf-8",
          "Cache-Control": "no-store",
          "Set-Cookie": `${SESSION_COOKIE_NAME}=${token}; HttpOnly${secureAttr}; SameSite=Lax; Path=/; Max-Age=${SESSION_TTL_SECONDS}; Expires=${expiresUtc}`,
        });
        res.end(JSON.stringify({ ok: true }));
      } finally {
        inFlightLogins = Math.max(0, inFlightLogins - 1);
      }
      return;
    }

    if (req.method === "POST" && pathname === "/api/logout") {
      if (!isSameOriginAllowed(req, extraHosts) || req.headers["x-cockpit-bridge"] !== "1") {
        res.writeHead(403, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ ok: false, error: "Forbidden" }));
        return;
      }
      if (authEnabled) {
        const sess = getSession(req);
        if (sess?.jti) {
          pruneRevoked();
          revokedJtis.set(sess.jti, sess.exp);
        }
      }
      const secureAttr = isHttpsRequest(req) ? "; Secure" : "";
      res.writeHead(200, {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store",
        "Set-Cookie": `${SESSION_COOKIE_NAME}=; HttpOnly${secureAttr}; SameSite=Lax; Path=/; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT`,
      });
      res.end(JSON.stringify({ ok: true }));
      return;
    }

    if (req.method === "GET" && pathname === "/") {
      if (!isAuthenticated(req)) {
        sendDynamicCompressed(
          req,
          res,
          200,
          {
            "Content-Type": "text/html; charset=utf-8",
            "Cache-Control": "no-store",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy":
              "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self'; connect-src 'self'; manifest-src 'self'; frame-ancestors 'none'",
          },
          buildLoginPageHtml(),
        );
        return;
      }
      const html = buildHostShellHtml({
        initialTab: reqUrl.searchParams.get("tab") || "",
        initialCase: reqUrl.searchParams.get("case") || "",
        forcedTheme: reqUrl.searchParams.get("theme") || "",
        buildId: getCurrentBuildId(),
      });
      sendDynamicCompressed(
        req,
        res,
        200,
        {
          "Content-Type": "text/html; charset=utf-8",
          "Cache-Control": "no-store",
          "X-Frame-Options": "DENY",
          "Content-Security-Policy":
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self'; frame-src 'self'; connect-src 'self'; manifest-src 'self'; frame-ancestors 'none'",
        },
        html,
      );
      return;
    }

    if (req.method === "GET" && pathname === "/cockpit.html") {
      if (!isAuthenticated(req)) {
        res.writeHead(401, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
        res.end(JSON.stringify({ ok: false, error: "Unauthorized" }));
        return;
      }
      try {
        const asset = readCachedAsset(appHtmlPath, appHtmlCache);
        const baseHeaders = {
          "Content-Type": "text/html; charset=utf-8",
          "Cache-Control": "no-cache, must-revalidate",
          ETag: asset.etag,
          Vary: "Accept-Encoding",
          "X-Frame-Options": "SAMEORIGIN",
          "Content-Security-Policy":
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'; frame-ancestors 'self'",
        };
        if (etagMatches(req.headers["if-none-match"], asset.etag)) {
          res.writeHead(304, baseHeaders);
          res.end();
          return;
        }
        const enc = pickEncoding(req);
        const payload = enc === "br" ? asset.br : enc === "gzip" ? asset.gz : asset.raw;
        if (enc !== "identity") baseHeaders["Content-Encoding"] = enc;
        baseHeaders["Content-Length"] = String(payload.length);
        res.writeHead(200, baseHeaders);
        res.end(payload);
      } catch (err) {
        res.writeHead(500, { "Content-Type": "text/plain; charset=utf-8" });
        res.end(`Failed to load dist/app.html: ${err.message}`);
      }
      return;
    }

    if (req.method === "GET" && pathname === "/manifest.webmanifest") {
      res.writeHead(200, {
        "Content-Type": "application/manifest+json; charset=utf-8",
        "Cache-Control": "public, max-age=3600",
      });
      res.end(manifestJson);
      return;
    }

    if (req.method === "GET" && (pathname === "/icon-180.png" || pathname === "/icon-192.png" || pathname === "/icon-512.png")) {
      const targetPath = pathname === "/icon-192.png" ? icon192Path : pathname === "/icon-512.png" ? icon512Path : iconPngPath;
      const targetCache = pathname === "/icon-192.png" ? icon192Cache : pathname === "/icon-512.png" ? icon512Cache : iconPngCache;
      try {
        const asset = readCachedAsset(targetPath, targetCache);
        const headers = {
          "Content-Type": "image/png",
          "Cache-Control": "public, max-age=86400",
          ETag: asset.etag,
        };
        if (etagMatches(req.headers["if-none-match"], asset.etag)) {
          res.writeHead(304, headers);
          res.end();
          return;
        }
        headers["Content-Length"] = String(asset.raw.length);
        res.writeHead(200, headers);
        res.end(asset.raw);
      } catch {
        res.writeHead(404);
        res.end("Not found");
      }
      return;
    }

    if (req.method === "GET" && pathname === "/icon.svg") {
      try {
        const asset = readCachedAsset(logoPath, logoCache);
        const headers = {
          "Content-Type": "image/svg+xml; charset=utf-8",
          "Cache-Control": "public, max-age=3600",
          ETag: asset.etag,
          Vary: "Accept-Encoding",
        };
        if (etagMatches(req.headers["if-none-match"], asset.etag)) {
          res.writeHead(304, headers);
          res.end();
          return;
        }
        const enc = pickEncoding(req);
        const payload = enc === "br" ? asset.br : enc === "gzip" ? asset.gz : asset.raw;
        if (enc !== "identity") headers["Content-Encoding"] = enc;
        headers["Content-Length"] = String(payload.length);
        res.writeHead(200, headers);
        res.end(payload);
      } catch {
        res.writeHead(404);
        res.end("Not found");
      }
      return;
    }

    if (req.method === "POST" && pathname === "/api/mcp") {
      if (!isSameOriginAllowed(req, extraHosts) || req.headers["x-cockpit-bridge"] !== "1") {
        res.writeHead(403, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ ok: false, error: "Forbidden cross-origin or missing bridge header" }));
        return;
      }
      if (!isAuthenticated(req)) {
        res.writeHead(401, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
        res.end(JSON.stringify({ ok: false, error: "Unauthorized" }));
        return;
      }
      if (Math.max(inFlightCalls, bridge.pending.size) >= maxInFlight) {
        res.writeHead(429, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ ok: false, error: `Too many concurrent requests (limit ${maxInFlight})` }));
        return;
      }
      inFlightCalls += 1;
      try {
        const body = await readJsonBody(req);
        const name = typeof body?.name === "string" ? body.name : "";
        const args =
          body?.arguments && typeof body.arguments === "object" && !Array.isArray(body.arguments)
            ? body.arguments
            : {};
        if (!ALLOWED_TOOLS.has(name)) {
          res.writeHead(403, { "Content-Type": "application/json; charset=utf-8" });
          res.end(JSON.stringify({ ok: false, error: `Tool not allowed: ${name || "(empty)"}` }));
          return;
        }
        const result = await bridge.callTool(name, args);
        sendDynamicCompressed(
          req,
          res,
          200,
          { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" },
          JSON.stringify(result),
        );
      } catch (err) {
        const code = err?.statusCode || 502;
        res.writeHead(code, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ ok: false, error: err?.message || String(err) }));
      } finally {
        inFlightCalls = Math.max(0, inFlightCalls - 1);
      }
      return;
    }

    res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
    res.end("Not found");
  };

  const server = http.createServer((req, res) => {
    void handleRequest(req, res).catch((err) => {
      if (!res.headersSent) {
        res.writeHead(500, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ ok: false, error: err?.message || "Internal bridge error" }));
      } else {
        try {
          res.end();
        } catch {}
      }
    });
  });

  server.requestTimeout = 40_000;
  server.headersTimeout = 10_000;

  return {
    server,
    bridge,
    async listen() {
      await new Promise((resolve, reject) => {
        server.once("error", reject);
        server.listen(port, host, () => {
          server.off("error", reject);
          resolve();
        });
      });
      const addr = server.address();
      return { host: addr.address, port: addr.port };
    },
    async close() {
      await new Promise((resolve) => server.close(() => resolve()));
      await bridge.close();
    },
  };
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === __filename;
if (isMain) {
  const host = process.env.ITASCA_WEB_BRIDGE_HOST || "127.0.0.1";
  const port = Number(process.env.ITASCA_WEB_BRIDGE_PORT || 19085);
  const instance = createWebBridgeServer({ host, port });

  const shutdown = async (sig) => {
    console.error(`[web-bridge] received ${sig}, shutting down...`);
    await instance.close();
    process.exit(0);
  };
  process.on("SIGINT", () => void shutdown("SIGINT"));
  process.on("SIGTERM", () => void shutdown("SIGTERM"));

  const bound = await instance.listen();
  console.error(`[web-bridge] listening on http://${bound.host}:${bound.port}`);
  // Pre-warm MCP child process so first mobile request avoids cold-start latency
  void instance.bridge.ensureReady().catch((err) => {
    console.error(`[web-bridge] pre-warm deferred: ${err?.message || err}`);
  });
}
