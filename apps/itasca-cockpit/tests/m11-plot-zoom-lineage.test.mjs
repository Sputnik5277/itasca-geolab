import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(__dirname, "..");

function spawnMcpServer() {
  const srv = spawn(process.execPath, [path.join(PLUGIN_ROOT, "bin", "server.mjs")], {
    stdio: ["pipe", "pipe", "pipe"],
    env: { ...process.env, ITASCA_TAILSCALE_DISABLE: "1", ITASCA_V2_HEALTH_DISABLE: "1" },
  });
  let buf = "";
  let id = 1;
  const waiters = new Map();
  srv.stdout.on("data", (d) => {
    buf += d.toString("utf8");
    for (let idx = buf.indexOf("\n"); idx >= 0; idx = buf.indexOf("\n")) {
      const line = buf.slice(0, idx).trim();
      buf = buf.slice(idx + 1);
      if (!line.startsWith("{")) continue;
      try {
        const msg = JSON.parse(line);
        if (msg.id && waiters.has(msg.id)) {
          const fn = waiters.get(msg.id);
          waiters.delete(msg.id);
          fn(msg);
        }
      } catch {}
    }
  });
  const rpc = (method, params) =>
    new Promise((res, rej) => {
      const myId = id++;
      const t = setTimeout(() => rej(new Error(`RPC timeout: ${method}`)), 8000);
      waiters.set(myId, (m) => {
        clearTimeout(t);
        res(m);
      });
      srv.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", id: myId, method, params })}\n`);
    });
  return { srv, rpc };
}

test("M11-1 (Stage A): cockpit_get_plot_thumbs blocks traversal, bad case_id, and svg payloads", async () => {
  const { srv, rpc } = spawnMcpServer();
  try {
    await rpc("initialize", { protocolVersion: "2024-11-05", capabilities: {}, clientInfo: { name: "m11-test", version: "1" } });
    const badCid = await rpc("tools/call", {
      name: "cockpit_get_plot_thumbs",
      arguments: { case_id: "../etc", items: [{ filename: "a.png" }] },
    });
    assert.equal(badCid.result?.isError, true, "Unsafe case_id must be rejected with isError");

    const badItems = await rpc("tools/call", {
      name: "cockpit_get_plot_thumbs",
      arguments: {
        case_id: "CMP_V02_Test",
        items: [
          { filename: "../secret.png" },
          { filename: "roadmap.svg", source: "roadmap" },
          { filename: "../bad.png", source: "theory" },
        ],
      },
    });
    const items = badItems.result?.structuredContent?.items || [];
    assert.equal(items.length, 3);
    assert.ok(items.every((it) => it.ok === false && /Blocked/i.test(String(it.error || ""))), `Expected all unsafe items blocked, got ${JSON.stringify(items)}`);
  } finally {
    srv.kill();
  }
});

test("M11-2 (Stage B): single-image lightbox exposes 1x-6x zoom controls, instant cached open, and 1600px UHD upgrade", () => {
  const cvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "compare-viewer.ts"), "utf8");
  assert.match(cvSrc, /Math\.min\(6,\s*z\)/, "clampZoom must allow up to 6x zoom");
  assert.match(cvSrc, /id="btn-zoom-in"/, "Single/compare lightbox must include zoom-in button");
  assert.match(cvSrc, /id="btn-zoom-out"/, "Single/compare lightbox must include zoom-out button");
  assert.match(cvSrc, /getCachedPlotFallback\(/, "openSingleViewer must open immediately from cached thumbnail");
  assert.match(cvSrc, /maybeUpgradeSingleToUhd\(/, "Single-image zoom must trigger 1600px UHD upgrade");
  assert.match(cvSrc, /viewer\.zoom <= 1\.05[\s\S]*setViewerZoom\(2\.5\)/, "Double-click at 1x must zoom in to 2.5x");
});

test("M11-3 (Stage C): isGuardianLane never mislabels browser QA verifier as sim_verifier guardian", async () => {
  const { isGuardianLane } = await import("../bin/trace-timeline.mjs");
  assert.equal(isGuardianLane({ type_name: "browser", role: "Post-Fix Cockpit Browser Verifier", is_sub: true }), false);
  assert.equal(isGuardianLane({ type_name: "self", role: "Cockpit Browser Verifier", is_sub: true }), false);
  assert.equal(isGuardianLane({ type_name: "sim_verifier", role: "Full-Pipeline Sim Verifier", is_sub: true }), true);
  assert.equal(isGuardianLane({ type_name: "self", role: "Cross-Verify Guardian", is_sub: true }), true);
});

test("M11-4 (Stage C): asset-lineage classifies outputs/code/* as M3, settles recovered RENDER_COMPLETED, and exposes backjump_total", async () => {
  const { computeAssetLineage } = await import("../bin/asset-lineage.mjs");
  const t0 = 1795680000000;
  const al = computeAssetLineage({
    caseId: "CMP_V02_RecoverTest",
    facts: {
      files: [
        { path: "outputs/theory/theory_spec.json", mtime_ms: t0, kb: 7.3 },
        { path: "outputs/paper_extraction.json", mtime_ms: t0 + 10000, kb: 53.4 },
        { path: "outputs/code/pfc3d_ucs_runner.py", mtime_ms: t0 + 20000, kb: 24.0 },
        { path: "outputs/code/generate_phase3b_pub_figures.py", mtime_ms: t0 + 30000, kb: 45.0 },
        { path: "outputs/v2_manifest.json", mtime_ms: t0 + 40000, kb: 19.6 },
        { path: "outputs/plots/REPRO-L1-06.png", mtime_ms: t0 + 50000, kb: 546.8 },
        { path: "evidence/autoloop-closeout.json", mtime_ms: t0 + 60000, kb: 1.0 },
      ],
    },
    lineageEvents: [
      { event_id: "r_fail", event_type: "RENDER_COMPLETED", ts: (t0 + 45000) / 1000, payload: { status: "FAILED" } },
      { event_id: "r_ok", event_type: "RENDER_COMPLETED", ts: (t0 + 50000) / 1000, payload: { status: "SUCCEEDED" } },
    ],
  });
  const byId = Object.fromEntries(al.modules.map((m) => [m.id, m]));
  assert.equal(byId.theory.status, "done", "M2 theory must be done when outputs/code/* updated after paper_extraction.json");
  assert.equal(byId.code.status, "done", "M3 code must include outputs/code/*.py and not be falsely stale");
  assert.equal(byId.plot.status, "done", "Later RENDER_COMPLETED SUCCEEDED must settle earlier FAILED render on M5 plot");
  assert.equal(al.has_stale, false, "No downstream module should be falsely stale");
  assert.equal(al.causal_chain.backjump_total, 1, "backjump_total must accurately track total historical backjumps");
});

test("M11-5 (Boundary Clear): PY_GET_PLOT adaptive downscale fallback & custom code dirs (src/models/code/outputs/scripts)", async () => {
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  const getPlotIdx = srvSrc.indexOf("const PY_GET_PLOT = `");
  const getPlotBlock = srvSrc.slice(getPlotIdx, srvSrc.indexOf("const PY_GET_PLOT_BATCH", getPlotIdx));
  assert.match(getPlotBlock, /\(1280,\s*72\).*\(960,\s*68\).*\(720,\s*62\)/, "PY_GET_PLOT must include progressive downscale ladder to guarantee <= 650KB");

  const { classifyCaseArtifact } = await import("../bin/asset-lineage.mjs");
  assert.equal(classifyCaseArtifact("src/solve_ucs.p3dat"), "code");
  assert.equal(classifyCaseArtifact("models/pillar.f3dat"), "code");
  assert.equal(classifyCaseArtifact("code/driver.py"), "code");
  assert.equal(classifyCaseArtifact("outputs/scripts/run_batch.py"), "code");
  assert.equal(classifyCaseArtifact("src/render_figs.py"), "plot");
  assert.equal(classifyCaseArtifact("models/eval_summary.py"), "post_processing");
  assert.equal(classifyCaseArtifact("outputs/sim/replay_endstate.f3dat"), null, "outputs/sim replay files must not override M3 solver code");
});

test("M11-6 (Boundary Clear): build-id stale-iframe detector and 80M-pixel / 40MB 300-DPI headroom", () => {
  const appHtml = fs.readFileSync(path.join(PLUGIN_ROOT, "dist", "app.html"), "utf8");
  assert.match(appHtml.slice(0, 256), /data-build-id="[0-9a-f]{8}"/, "dist/app.html must embed 8-hex data-build-id");
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  assert.match(srvSrc, /Image\.MAX_IMAGE_PIXELS = 80_000_000/, "PY_GET_PLOT must allow 80M pixels for 300-DPI composite grids");
  assert.match(srvSrc, /st_size > 40_000_000/, "PY_GET_PLOT must allow up to 40MB raw plots");
  assert.match(srvSrc, /app_build_id:\s*appBuildId/, "cockpit_host_status must emit live app_build_id");
  const pulseSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "pulse.ts"), "utf8");
  assert.match(pulseSrc, /btn-reload-cockpit/, "pulse.ts must offer one-click refresh banner on build drift");
});
