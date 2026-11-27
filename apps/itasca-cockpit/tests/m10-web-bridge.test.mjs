import test from "node:test";
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import {
  createWebBridgeServer,
  McpStdioBridge,
  buildHostShellHtml,
  isAllowedHostHeader,
  signSessionToken,
  verifySessionToken,
  ALLOWED_TOOLS,
} from "../bin/web-bridge.mjs";

function writeFakeMcpServer(dir, mode = "normal") {
  const scriptPath = path.join(dir, `fake-mcp-${mode}.mjs`);
  if (mode === "hang-init") {
    fs.writeFileSync(
      scriptPath,
      `setInterval(() => {}, 10000);`,
      "utf8",
    );
    return scriptPath;
  }
  fs.writeFileSync(
    scriptPath,
    `import readline from "node:readline";
const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on("line", (line) => {
  if (!line.trim()) return;
  const msg = JSON.parse(line);
  if (msg.method === "initialize") {
    process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: msg.id, result: { protocolVersion: "2024-11-05", serverInfo: { name: "fake", version: "1.0" }, capabilities: {} } }) + "\\n");
    return;
  }
  if (msg.method === "tools/call") {
    const name = msg.params?.name;
    const args = msg.params?.arguments || {};
    if (args.crash) {
      process.exit(42);
    }
    const delay = Number(args.delayMs || 0);
    setTimeout(() => {
      process.stdout.write(JSON.stringify({
        jsonrpc: "2.0",
        id: msg.id,
        result: {
          content: [{ type: "text", text: JSON.stringify({ ok: true, tool: name, pid: process.pid, echo: args }) }],
          structuredContent: { ok: true, tool: name, pid: process.pid, echo: args },
        },
      }) + "\\n");
    }, delay);
  }
});
`,
    "utf8",
  );
  return scriptPath;
}

function rawHttpRequest({ port, method = "GET", path: reqPath = "/health", headers = {}, body = "" }) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: "127.0.0.1", port, method, path: reqPath, headers }, (res) => {
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => resolve({ status: res.statusCode, body: Buffer.concat(chunks).toString("utf8") }));
    });
    req.on("error", reject);
    if (body) req.write(body);
    req.end();
  });
}

test("M10-1: host shell sanitizes deep links and preserves mobile viewport/PWA tags", () => {
  const html = buildHostShellHtml({
    initialTab: "cases",
    initialCase: "case-01<script>alert(1)</script>",
    forcedTheme: "light",
  });
  assert.match(html, /viewport-fit=cover/);
  assert.match(html, /100dvh/);
  assert.match(html, /manifest\.webmanifest/);
  assert.ok(!html.includes("<script>alert(1)</script>"), "XSS payload must be escaped");

  const badTabHtml = buildHostShellHtml({ initialTab: "evil_tab", forcedTheme: "purple" });
  assert.match(badTabHtml, /"initialTab":""/);
  assert.match(badTabHtml, /"forcedTheme":""/);
});

test("M10-2: Host allowlist blocks DNS rebinding while permitting loopback and Tailscale hosts", () => {
  assert.equal(isAllowedHostHeader("127.0.0.1:19085"), true);
  assert.equal(isAllowedHostHeader("localhost:19085"), true);
  assert.equal(isAllowedHostHeader("lmac-mini.tail463092.ts.net:8443"), true);
  assert.equal(isAllowedHostHeader("100.119.77.36:19085"), true);
  assert.equal(isAllowedHostHeader("evil.attacker.com:19085"), false);
  assert.equal(isAllowedHostHeader("100.63.1.1:19085"), false);
  assert.equal(isAllowedHostHeader("bad host!!"), false);
});

test("M10-3: web bridge enforces Host/CSRF/allowlist, 4-call cap, and recovers from child crash", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "cockpit-m10-"));
  const fakeServer = writeFakeMcpServer(tmpDir, "normal");
  const fakeAppHtml = path.join(tmpDir, "app.html");
  fs.writeFileSync(fakeAppHtml, "<!DOCTYPE html><html><body>OK_APP</body></html>", "utf8");

  const bridge = new McpStdioBridge({
    serverPath: fakeServer,
    restartBackoffMs: 50,
    callTimeoutMs: 5_000,
  });
  const srv = createWebBridgeServer({
    host: "127.0.0.1",
    port: 0,
    appHtmlPath: fakeAppHtml,
    bridge,
    authEnabled: false,
  });
  const { port } = await srv.listen();
  const base = `http://127.0.0.1:${port}`;

  try {
    // 1. Health + static routes
    const hRes = await fetch(`${base}/health`);
    assert.equal(hRes.status, 200);
    const hJson = await hRes.json();
    assert.equal(hJson.ok, true);
    assert.equal(hJson.maxInFlight, 4);

    const cRes = await fetch(`${base}/cockpit.html`);
    assert.equal(cRes.status, 200);
    assert.match(cRes.headers.get("content-security-policy") || "", /connect-src 'none'/);

    // 2. DNS rebinding / spoofed Host header rejected with 403 (and does not crash server)
    const spoofed = await rawHttpRequest({ port, path: "/health", headers: { Host: "evil.rebind.test:19085" } });
    assert.equal(spoofed.status, 403);

    // 3. Malformed Host header rejected cleanly without unhandled rejection
    const badHost = await rawHttpRequest({ port, path: "/health", headers: { Host: "bad host:xyz" } });
    assert.equal(badHost.status, 403);

    // 4. Missing X-Cockpit-Bridge & cross-origin rejected
    const noHdr = await fetch(`${base}/api/mcp`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: "cockpit_host_status", arguments: {} }),
    });
    assert.equal(noHdr.status, 403);

    const crossOrigin = await fetch(`${base}/api/mcp`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Cockpit-Bridge": "1",
        Origin: "https://evil.example",
      },
      body: JSON.stringify({ name: "cockpit_host_status", arguments: {} }),
    });
    assert.equal(crossOrigin.status, 403);

    // 5. Disallowed tool rejected
    const badTool = await fetch(`${base}/api/mcp`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Cockpit-Bridge": "1" },
      body: JSON.stringify({ name: "itasca_submit", arguments: {} }),
    });
    assert.equal(badTool.status, 403);
    assert.equal(ALLOWED_TOOLS.size, 8);

    // 6. Enforce AGENTS.md 4-call concurrency cap (5th concurrent call gets 429)
    const five = await Promise.all(
      [1, 2, 3, 4, 5].map((i) =>
        fetch(`${base}/api/mcp`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Cockpit-Bridge": "1" },
          body: JSON.stringify({ name: "cockpit_host_status", arguments: { i, delayMs: 120 } }),
        }).then(async (r) => ({ status: r.status, json: await r.json() })),
      ),
    );
    const okCount = five.filter((x) => x.status === 200).length;
    const rateLimitedCount = five.filter((x) => x.status === 429).length;
    assert.equal(okCount, 4);
    assert.equal(rateLimitedCount, 1);

    const firstPid = five.find((x) => x.status === 200).json.structuredContent.pid;

    // 7. Crash child and verify automatic recovery with new PID
    const crashResp = await fetch(`${base}/api/mcp`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Cockpit-Bridge": "1" },
      body: JSON.stringify({ name: "cockpit_host_status", arguments: { crash: true } }),
    });
    assert.equal(crashResp.status, 502);

    const recovered = await fetch(`${base}/api/mcp`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Cockpit-Bridge": "1" },
      body: JSON.stringify({ name: "cockpit_host_status", arguments: { afterCrash: true } }),
    });
    assert.equal(recovered.status, 200);
    const recJson = await recovered.json();
    assert.notEqual(recJson.structuredContent.pid, firstPid);
  } finally {
    await srv.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("M10-4 (Red-team): hanging initialize times out and reaps child without leaking zombie", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "cockpit-m10-hang-"));
  const hangServer = writeFakeMcpServer(tmpDir, "hang-init");
  const bridge = new McpStdioBridge({
    serverPath: hangServer,
    initTimeoutMs: 250,
    restartBackoffMs: 20,
  });

  try {
    await assert.rejects(() => bridge.ensureReady(), /timeout/i);
    assert.equal(bridge.status().pid, null, "Timed-out child must be cleared and reaped");
  } finally {
    await bridge.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("M10-5 (Mobile Scroll Guard): host shell embeds overscroll containment, session restore, and momentum-safe scroll guard", () => {
  const html = buildHostShellHtml();
  assert.match(html, /\.tab-pane\{overscroll-behavior-y:contain/);
  assert.match(html, /installMobileScrollGuard/);
  assert.match(html, /itasca_cockpit_mobile_scroll_v1/);
  assert.match(html, /prev > 120 && top === 0/);
  assert.match(html, /apple-touch-icon" sizes="180x180" href="\/icon-180\.png"/);
  assert.match(html, /win\.Element\.prototype, "innerHTML"/);
});

test("M10-6 (Compression & ETag): /cockpit.html serves brotli/gzip with Vary and 304 Not Modified", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "cockpit-m10-zip-"));
  const fakeServer = writeFakeMcpServer(tmpDir, "normal");
  const fakeAppHtml = path.join(tmpDir, "app.html");
  const bigHtml = "<!DOCTYPE html><html><body>" + "itasca-cockpit-payload ".repeat(2000) + "</body></html>";
  fs.writeFileSync(fakeAppHtml, bigHtml, "utf8");

  const bridge = new McpStdioBridge({ serverPath: fakeServer, restartBackoffMs: 20 });
  const srv = createWebBridgeServer({ host: "127.0.0.1", port: 0, appHtmlPath: fakeAppHtml, bridge, authEnabled: false });
  const { port } = await srv.listen();

  try {
    // 1. Brotli compression + ETag + Vary
    const brRes = await rawHttpRequest({
      port,
      path: "/cockpit.html",
      headers: { Host: `127.0.0.1:${port}`, "Accept-Encoding": "gzip, deflate, br" },
    });
    assert.equal(brRes.status, 200);
    assert.ok(Buffer.byteLength(brRes.body) < Buffer.byteLength(bigHtml) * 0.2, "Brotli must shrink payload >80%");

    // 2. Fetch via standard fetch to inspect ETag and verify 304
    const first = await fetch(`http://127.0.0.1:${port}/cockpit.html`);
    assert.equal(first.status, 200);
    const etag = first.headers.get("etag");
    assert.ok(etag && etag.startsWith('"'), "ETag must be set");
    assert.equal(first.headers.get("vary"), "Accept-Encoding");
    assert.equal(first.headers.get("cache-control"), "no-cache, must-revalidate");

    const cached = await fetch(`http://127.0.0.1:${port}/cockpit.html`, {
      headers: { "If-None-Match": `W/${etag}` },
    });
    assert.equal(cached.status, 304);
    assert.equal((await cached.text()).length, 0);
  } finally {
    await srv.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("M10-7 (Funnel Auth & Rate Limit): blocks unauthenticated /cockpit.html & /api/mcp, locks after 5 failures, allows valid 30d Cookie", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "cockpit-m10-auth-"));
  const fakeServer = writeFakeMcpServer(tmpDir, "normal");
  const fakeAppHtml = path.join(tmpDir, "app.html");
  fs.writeFileSync(fakeAppHtml, "<!DOCTYPE html><html><body>SECRET_COCKPIT</body></html>", "utf8");

  const passcode = "TEST1-TEST2-TEST3-TEST4";
  const salt = crypto.randomBytes(16).toString("hex");
  const passcodeHash = crypto.scryptSync(passcode, salt, 32, { N: 16384, r: 8, p: 1 }).toString("hex");
  const cookieSecret = crypto.randomBytes(32).toString("hex");
  const authPath = path.join(tmpDir, "web-auth.json");
  fs.writeFileSync(
    authPath,
    JSON.stringify({ version: 1, kdf: "scrypt", scrypt: { N: 16384, r: 8, p: 1, keylen: 32 }, salt, passcodeHash, cookieSecret }),
    "utf8",
  );

  const bridge = new McpStdioBridge({ serverPath: fakeServer, restartBackoffMs: 20 });
  const srv = createWebBridgeServer({
    host: "127.0.0.1",
    port: 0,
    appHtmlPath: fakeAppHtml,
    bridge,
    authEnabled: true,
    authConfigPath: authPath,
  });
  const { port } = await srv.listen();
  const base = `http://127.0.0.1:${port}`;

  try {
    // 1. Unauthenticated / returns login page, /cockpit.html & /api/mcp return 401
    const rootRes = await fetch(`${base}/`);
    assert.equal(rootRes.status, 200);
    assert.match(await rootRes.text(), /login-form/);

    const cockpit401 = await fetch(`${base}/cockpit.html`);
    assert.equal(cockpit401.status, 401);

    const mcp401 = await fetch(`${base}/api/mcp`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Cockpit-Bridge": "1" },
      body: JSON.stringify({ name: "cockpit_host_status", arguments: {} }),
    });
    assert.equal(mcp401.status, 401);

    // 2. Tampered or expired cookie rejected with 401
    const tampered = await fetch(`${base}/cockpit.html`, {
      headers: { Cookie: "itasca_session=ZmFrZQ.badsignature" },
    });
    assert.equal(tampered.status, 401);

    const expiredToken = signSessionToken({ version: 1, cookieSecret, passcodeFp: passcodeHash.slice(0, 12) }, -10);
    assert.equal(verifySessionToken(expiredToken, { version: 1, cookieSecret, passcodeFp: passcodeHash.slice(0, 12) }), null);
    const expiredRes = await fetch(`${base}/cockpit.html`, {
      headers: { Cookie: `itasca_session=${expiredToken}` },
    });
    assert.equal(expiredRes.status, 401);

    // 2b. Weak/empty cookieSecret must fail-closed on startup
    const weakAuthPath = path.join(tmpDir, "weak-auth.json");
    fs.writeFileSync(weakAuthPath, JSON.stringify({ version: 1, salt, passcodeHash, cookieSecret: "" }), "utf8");
    assert.throws(() => createWebBridgeServer({ host: "127.0.0.1", port: 0, appHtmlPath: fakeAppHtml, bridge, authEnabled: true, authConfigPath: weakAuthPath }), /Invalid or weak/);

    // 3. Brute-force 5 wrong attempts from same forwarded IP -> 6th returns 429
    for (let i = 0; i < 5; i++) {
      const bad = await fetch(`${base}/api/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Cockpit-Bridge": "1", "X-Forwarded-For": "203.0.113.9" },
        body: JSON.stringify({ passcode: "WRONG-PASS" }),
      });
      assert.equal(bad.status, 401);
    }
    const locked = await fetch(`${base}/api/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Cockpit-Bridge": "1", "X-Forwarded-For": "203.0.113.9" },
      body: JSON.stringify({ passcode }),
    });
    assert.equal(locked.status, 429);

    // 4. Valid login from clean IP sets HttpOnly + SameSite=Strict cookie and unlocks cockpit + /api/mcp
    const loginOk = await fetch(`${base}/api/login`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Cockpit-Bridge": "1",
        "X-Forwarded-For": "198.51.100.22",
        "X-Forwarded-Proto": "https",
      },
      body: JSON.stringify({ passcode }),
    });
    assert.equal(loginOk.status, 200);
    const setCookie = loginOk.headers.get("set-cookie") || "";
    assert.match(setCookie, /itasca_session=/);
    assert.match(setCookie, /HttpOnly/);
    assert.match(setCookie, /Secure/);
    assert.match(setCookie, /SameSite=Lax/);
    assert.match(setCookie, /Expires=/);
    const cookiePair = setCookie.split(";")[0];

    const cockpit200 = await fetch(`${base}/cockpit.html`, { headers: { Cookie: cookiePair } });
    assert.equal(cockpit200.status, 200);
    assert.equal(await cockpit200.text(), "<!DOCTYPE html><html><body>SECRET_COCKPIT</body></html>");

    const mcp200 = await fetch(`${base}/api/mcp`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Cockpit-Bridge": "1", Cookie: cookiePair },
      body: JSON.stringify({ name: "cockpit_host_status", arguments: {} }),
    });
    assert.equal(mcp200.status, 200);

    // 5. Logout revokes jti server-side so replaying copied cookie returns 401
    const logoutRes = await fetch(`${base}/api/logout`, {
      method: "POST",
      headers: { "X-Cockpit-Bridge": "1", Cookie: cookiePair },
    });
    assert.equal(logoutRes.status, 200);
    const replayAfterLogout = await fetch(`${base}/cockpit.html`, { headers: { Cookie: cookiePair } });
    assert.equal(replayAfterLogout.status, 401);
  } finally {
    await srv.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("M10-8 (Cache-Busting & Auto-Upgrade): shell injects ?v=<buildId>, /health exposes appBuildId, and hot-rebuild updates URL + ETag", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "cockpit-buildid-"));
  const fakeServer = writeFakeMcpServer(tmpDir, "normal");
  const fakeHtml = path.join(tmpDir, "app.html");
  fs.writeFileSync(fakeHtml, '<!DOCTYPE html><html lang="zh-CN" data-build-id="aa11bb22"><body>V1</body></html>', "utf8");
  const bridge = new McpStdioBridge({ serverPath: fakeServer, restartBackoffMs: 20 });
  const srv = createWebBridgeServer({ host: "127.0.0.1", port: 0, appHtmlPath: fakeHtml, bridge, authEnabled: false });
  const { port } = await srv.listen();
  const base = `http://127.0.0.1:${port}`;
  try {
    // 1. Shell injects ?v=<buildId> and auto-upgrade guard; /health exposes appBuildId
    const shellV1 = await (await fetch(`${base}/`)).text();
    assert.match(shellV1, /<iframe id="cockpit-frame" src="\/cockpit\.html\?v=aa11bb22"/);
    assert.match(shellV1, /function maybeUpgradeFrame\(/);
    assert.match(shellV1, /reqGen !== frameGen/);
    assert.match(shellV1, /visibilitychange/);
    assert.match(shellV1, /app_build_id/);

    const healthV1 = await (await fetch(`${base}/health`)).json();
    assert.equal(healthV1.appBuildId, "aa11bb22");

    // 2. /cockpit.html?v=aa11bb22 serves 200 with must-revalidate + ETag, and 304 on matching If-None-Match
    const c1 = await fetch(`${base}/cockpit.html?v=aa11bb22`);
    assert.equal(c1.status, 200);
    assert.match(c1.headers.get("cache-control") || "", /no-cache.*must-revalidate/);
    const etag1 = c1.headers.get("etag");
    assert.ok(etag1 && etag1.startsWith('"'));
    const c1NotMod = await fetch(`${base}/cockpit.html?v=aa11bb22`, { headers: { "If-None-Match": etag1 } });
    assert.equal(c1NotMod.status, 304);

    // 3. Rebuilding dist/app.html immediately rotates shell ?v=, /health appBuildId, and ETag without server restart
    const nextTime = new Date(Date.now() + 2000);
    fs.writeFileSync(fakeHtml, '<!DOCTYPE html><html lang="zh-CN" data-build-id="cc33dd44"><body>V2_UPDATED</body></html>', "utf8");
    fs.utimesSync(fakeHtml, nextTime, nextTime);

    const shellV2 = await (await fetch(`${base}/`)).text();
    assert.match(shellV2, /<iframe id="cockpit-frame" src="\/cockpit\.html\?v=cc33dd44"/);
    const healthV2 = await (await fetch(`${base}/health`)).json();
    assert.equal(healthV2.appBuildId, "cc33dd44");
    const c2 = await fetch(`${base}/cockpit.html?v=cc33dd44`, { headers: { "If-None-Match": etag1 } });
    assert.equal(c2.status, 200);
    assert.notEqual(c2.headers.get("etag"), etag1);
    assert.match(await c2.text(), /V2_UPDATED/);
  } finally {
    await srv.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
