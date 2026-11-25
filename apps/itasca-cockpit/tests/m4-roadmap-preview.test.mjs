import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync, spawn } from "node:child_process";
import { stripTypeScriptTypes } from "node:module";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(__dirname, "..");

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
    await rpc("initialize", { protocolVersion: "2024-11-05", capabilities: {}, clientInfo: { name: "m4-test", version: "1.0" } });
    child.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");
    return await fn(rpc);
  } finally {
    try { child.kill("SIGTERM"); } catch {}
  }
}

test("M4-H1a: _verifier_blocking_veto catches BLOCKING FAIL at byte 9001 inside a 26KB audit file", () => {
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
    # Put BLOCKING FAIL at byte ~9001 inside a 26KB file (outside old 8KB head + 16KB tail window)
    pad_head = "# ok line padding for audit body\\n" * 280  # ~9240 bytes
    pad_tail = "# trailing clean checklist item\\n" * 550   # ~17600 bytes
    content = pad_head[:9000] + "\\nBLOCKING FAIL: middle-of-file regression\\n" + pad_tail
    assert len(content.encode("utf-8")) > 25000
    ver_p.write_text(content, encoding="utf-8")
    os.utime(ver_p, (2000, 2000))
    assert _verifier_blocking_veto(d, cls_p) is True, "Failed to detect BLOCKING FAIL at byte 9001!"
print("H1A_OK")
`;
  const out = execFileSync("python3", ["-B", "-c", pyCheck], { encoding: "utf8" });
  assert.ok(out.includes("H1A_OK"));
});

test("M4-H1b: PY_PARITY_EVOLUTION computes vetoed_case_ids BEFORE matrix[:16] slice and emits it in output JSON", () => {
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  const pyParity = srvSrc.split("const PY_PARITY_EVOLUTION = `")[1].split("`;")[0];
  const idxVeto = pyParity.indexOf("vetoed_case_ids");
  const idxSlice = pyParity.indexOf("matrix = matrix[:16]");
  assert.ok(idxVeto >= 0, "Missing vetoed_case_ids in PY_PARITY_EVOLUTION");
  assert.ok(idxSlice >= 0 && idxVeto < idxSlice, "vetoed_case_ids must be computed BEFORE matrix[:16] slice!");
  assert.ok(pyParity.includes('"vetoed_case_ids":'), "vetoed_case_ids missing from PY_PARITY_EVOLUTION output dict");
});

test("M4-H2: computeContentSig produces distinct hashes when ts or trace changes and identical hashes for same input", async () => {
  const mod = await import("../bin/run-provenance.mjs");
  assert.equal(typeof mod.computeContentSig, "function", "Missing computeContentSig export");
  const base = { am: "code", rc: 0, sc: 5, ts: 10.2, ms: ["code:done:100"], tr: ["tr_1"] };
  const diffTs = { am: "code", rc: 0, sc: 5, ts: 42.7, ms: ["code:done:100"], tr: ["tr_1"] };
  const diffTrace = { am: "code", rc: 0, sc: 5, ts: 10.2, ms: ["code:done:100"], tr: ["tr_2"] };
  const reordered = { tr: ["tr_1"], ms: ["code:done:100"], ts: 10.2, sc: 5, rc: 0, am: "code" };
  assert.notEqual(mod.computeContentSig(base), mod.computeContentSig(diffTs));
  assert.notEqual(mod.computeContentSig(base), mod.computeContentSig(diffTrace));
  assert.equal(mod.computeContentSig(base), mod.computeContentSig(reordered));
});

test("M4-H3: recordRunSnapshot deduplicates alternating A/B refreshes and never compares run_n against identical run_prev", async () => {
  const mod = await import("../bin/run-provenance.mjs");
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "m4-h3-"));
  try {
    const snapA = { case_id: "V04_H3", run_id: "run_A", content_sig: "sig_A", recorded_at_ms: 1000, rework_count: 1 };
    const snapB = { case_id: "V04_H3", run_id: "run_B", content_sig: "sig_B", recorded_at_ms: 2000, rework_count: 0 };
    for (let i = 0; i < 250; i++) {
      mod.recordRunSnapshot(tmpDir, snapA);
      mod.recordRunSnapshot(tmpDir, snapB);
    }
    const idxLines = fs.readFileSync(path.join(tmpDir, "run_provenance_index.jsonl"), "utf8").trim().split("\n");
    assert.equal(idxLines.length, 2, `Expected 2 deduped lines, got ${idxLines.length}`);

    mod.recordRunSnapshot(tmpDir, { case_id: "V04_H3", run_id: "run_C", content_sig: "sig_C", recorded_at_ms: 3000, rework_count: 0 });
    const summary = mod.buildProvenanceSummary(tmpDir);
    assert.ok(summary.latest_diff, "Missing latest_diff");
    assert.notEqual(summary.latest_diff.run_n, summary.latest_diff.run_prev);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("M4-H4: buildStratifiedModelMatrix separates Paired vs Unpaired buckets without polluting Paired averages", async () => {
  const mod = await import("../bin/run-provenance.mjs");
  const runs = [
    {
      case_id: "Case_X",
      run_id: "rx1",
      complexity: "M",
      module_samples: [
        { module: "code", model: "ModelA", effort: "High", ttft_s: 1.0, llm_total_s: 2.0, tokens: 1000, wall_ms: 5000, first_pass: true, reworked: false },
        { module: "code", model: "ModelB", effort: "High", ttft_s: 2.0, llm_total_s: 4.0, tokens: 1500, wall_ms: 6000, first_pass: true, reworked: false },
      ],
    },
    {
      case_id: "Case_Y",
      run_id: "ry1",
      complexity: "M",
      module_samples: [
        { module: "code", model: "ModelA", effort: "High", ttft_s: 99.0, llm_total_s: 120.0, tokens: 50000, wall_ms: 90000, first_pass: false, reworked: true },
      ],
    },
  ];
  const matrix = mod.buildStratifiedModelMatrix(runs);
  const pairedA = matrix.find((r) => r.pairing === "Paired" && r.model === "ModelA");
  const pairedB = matrix.find((r) => r.pairing === "Paired" && r.model === "ModelB");
  const unpairedA = matrix.find((r) => r.pairing === "Unpaired" && r.model === "ModelA");
  assert.equal(pairedA?.avg_ttft_s, 1.0, `Paired ModelA polluted: ${JSON.stringify(pairedA)}`);
  assert.equal(pairedB?.avg_ttft_s, 2.0);
  assert.equal(unpairedA?.avg_ttft_s, 99.0);
});

test("M4-H5: cockpit_get_plot_image blocks roadmap.svg, traversal, and non-hashed roadmap names", async () => {
  await callMcp(
    {
      ITASCA_SIM_SSH: "nobody@127.0.0.1",
      ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_m4_key",
      ITASCA_SSH_MUX: "0",
      ITASCA_V2_HEALTH_DISABLE: "1",
    },
    async (rpc) => {
      const rSvg = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "V04_x", filename: "roadmap.svg", source: "roadmap" } });
      assert.equal(rSvg.result?.isError, true, "roadmap.svg must be blocked");
      assert.ok((rSvg.result?.content?.[0]?.text || "").includes("Blocked"), "roadmap.svg must be blocked before SSH");
      const rTrav = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "V04_x", filename: "../x.png", source: "roadmap" } });
      assert.equal(rTrav.result?.isError, true, "traversal must be blocked");
      assert.ok((rTrav.result?.content?.[0]?.text || "").includes("Blocked"), "traversal must be blocked before SSH");
      const rBadHash = await rpc("tools/call", { name: "cockpit_get_plot_image", arguments: { case_id: "V04_x", filename: "roadmap_abc.png", source: "roadmap" } });
      assert.equal(rBadHash.result?.isError, true, "non-hashed roadmap filename must be blocked");
      assert.ok((rBadHash.result?.content?.[0]?.text || "").includes("Blocked"), "non-hashed filename must be blocked before SSH");
    },
  );
});

test("M4-lineage & plotCacheKey: roadmap PNG excluded from asset-lineage and plotCacheKey isolates source", async () => {
  const { classifyCaseArtifact } = await import("../bin/asset-lineage.mjs");
  assert.equal(classifyCaseArtifact("outputs/plots/roadmap_1a2b3c4d.png"), null);

  const pcSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "plot-cache.ts"), "utf8");
  const stripped = stripTypeScriptTypes(pcSrc)
    .replace(/^import .*$/gm, "")
    .replace(/^export /gm, "");
  const mod = new Function(`${stripped}\nreturn { plotCacheKey };`)();
  const k1 = mod.plotCacheKey("Case1", "roadmap_1a2b3c4d.png", 480, "v1", "roadmap");
  const k2 = mod.plotCacheKey("Case1", "roadmap_1a2b3c4d.png", 480, "v1");
  assert.notEqual(k1, k2);
});

test("S1 (Red->Green): roadmap thumbnail renders even when backend ver differs from initial ir_hash/ver", async () => {
  const pcSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "plot-cache.ts"), "utf8");
  const js = stripTypeScriptTypes(pcSrc)
    .replace(/^import .*$/gm, "")
    .replace(/^export /gm, "");
  const slot = {
    dataset: { slot: "CaseA/roadmap_12345678.png", ver: "ir_hash_abc", source: "roadmap" },
    img: null,
    innerHTML: "",
    querySelector(sel) {
      return sel === "img" ? this.img : null;
    },
    appendChild(el) {
      if (el?.tagName === "IMG" || el?.src) this.img = el;
    },
  };
  const doc = {
    querySelectorAll(selector) {
      return selector.includes("CaseA/roadmap_12345678.png") ? [slot] : [];
    },
    createElement(tag) {
      return { tagName: tag.toUpperCase(), className: "", classList: { add() {} } };
    },
  };
  const tool = async () => ({ ok: true, ver: "1730000000000000000:512", data_uri: "data:image/png;base64,AA==" });
  const mod = new Function("callCockpitTool", "safeImgDataUri", "document", "CSS", `${js}\nreturn { loadPlotImage, enqueueThumb, plotCache, plotCacheKey };`)(
    tool,
    (x) => x,
    doc,
    { escape: (x) => x },
  );
  mod.enqueueThumb("CaseA", "roadmap_12345678.png", "ir_hash_abc", "roadmap");
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(slot.img, "Thumbnail <img> must be inserted into slot when backend returns mtime:size ver");
  const hit = mod.plotCache.get(mod.plotCacheKey("CaseA", "roadmap_12345678.png", 480, "ir_hash_abc", "roadmap"));
  assert.equal(hit?.ok, true, "Alias cache entry under initial ver must hit on re-render");
});

test("S2 (Red->Green): compare-viewer preserves plot source across Prev/Next navigation and filmstrip", () => {
  const cvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "compare-viewer.ts"), "utf8");
  assert.match(cvSrc, /loadPlotImage\(v\.caseId,\s*nextMeta\.name,\s*1100,\s*plotVersion\(nextMeta\),\s*nextSrc\)/, "selectViewerIndex must forward nextMeta.source");
  assert.match(cvSrc, /plotCacheKey\(v\.caseId,\s*p\.name,\s*480,\s*plotVersion\(p\),\s*pSrc\)/, "filmstrip lookup must forward p.source");
});

test("M4-H6 (Cross-verify #8): roadmap regex guard, explicit PIL decode errors, clean singleflight, and complete contentHash", () => {
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  assert.match(srvSrc, /roadmap_\[0-9a-f\]\{8,16\}/i, "PY_LIST_CASES must validate roadmap PNG regex before available=true");
  const getPlotIdx = srvSrc.indexOf("const PY_GET_PLOT = `");
  const getPlotBlock = srvSrc.slice(getPlotIdx, srvSrc.indexOf("const PY_SEARCH_FTS", getPlotIdx));
  assert.ok(!/except Exception:\s*\n\s*pass/.test(getPlotBlock), "PY_GET_PLOT must not silently swallow PIL decode exceptions");
  const gpToolIdx = srvSrc.indexOf('"cockpit_get_plot_image"');
  const gpToolBlock = srvSrc.slice(gpToolIdx, gpToolIdx + 900);
  assert.ok(!gpToolBlock.includes("#${verKey}"), "singleflight key in cockpit_get_plot_image must not fragment on unused verKey");

  const casesSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "cases.ts"), "utf8");
  const hashLine = casesSrc.split("\n").find((l) => l.includes("det.roadmap?.available")) || "";
  assert.ok(hashLine.includes("nodes") && hashLine.includes("edges") && hashLine.includes("template"), `cases.ts contentHash missing roadmap fields: ${hashLine}`);
});
