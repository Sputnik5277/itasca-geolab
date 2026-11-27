import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(__dirname, "..");
const SERVER_PATH = path.join(PLUGIN_ROOT, "bin", "server.mjs");

// Minimal 1x1 red PNG (68 bytes)
const TINY_PNG_B64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC";

function createTempGallery() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ic-m15-gallery-"));
  const assetsDir = path.join(dir, "assets");
  fs.mkdirSync(assetsDir, { recursive: true });
  const pngBuf = Buffer.from(TINY_PNG_B64, "base64");
  fs.writeFileSync(path.join(assetsDir, "PUB-01.png"), pngBuf);
  fs.writeFileSync(path.join(assetsDir, "PUB-02.png"), pngBuf);
  fs.writeFileSync(path.join(assetsDir, "UNREG.png"), pngBuf);
  fs.writeFileSync(path.join(dir, "secret.png"), pngBuf);
  fs.symlinkSync(path.join(dir, "secret.png"), path.join(assetsDir, "LINK-01.png"));
  const regPath = path.join(dir, "registry.json");
  fs.writeFileSync(
    regPath,
    JSON.stringify(
      [
        { id: "PUB-01", tier: "S-顶刊发表", title: "Test Gallery 1", asset_file: "PUB-01.png", added_at: "2026-11-27 10:00" },
        { id: "PUB-02", tier: "A-三行对标", title: "Test Gallery 2", asset_file: "PUB-02.png", added_at: "2026-11-27 11:00" },
        { id: "LINK-01", tier: "S-顶刊发表", title: "Symlink Trap", asset_file: "LINK-01.png", added_at: "2026-11-27 11:05" },
      ],
      null,
      2,
    ),
    "utf8",
  );
  return { dir, regPath, assetsDir };
}

async function callMcp(envExtra, fn) {
  const proc = spawn(process.execPath, [SERVER_PATH], {
    env: { ...process.env, ...envExtra },
    stdio: ["pipe", "pipe", "pipe"],
  });
  let buf = "";
  const pending = new Map();
  let nextId = 1;
  proc.stdout.on("data", (chunk) => {
    buf += chunk.toString("utf8");
    const lines = buf.split("\n");
    buf = lines.pop() || "";
    for (const line of lines) {
      if (!line.trim()) continue;
      const msg = JSON.parse(line);
      if (msg.id && pending.has(msg.id)) {
        pending.get(msg.id)(msg);
        pending.delete(msg.id);
      }
    }
  });
  const rpc = (method, params) =>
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
      proc.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", id, method, params })}\n`);
    });
  try {
    await rpc("initialize", { protocolVersion: "2024-11-05", capabilities: {}, clientInfo: { name: "m15-test", version: "1.0" } });
    return await fn(rpc);
  } finally {
    proc.kill("SIGTERM");
  }
}

test("M15-1: cockpit_get_plot_image reads registered Mac gallery PNG locally (0 SSH) and caches LRU", async () => {
  const tmp = createTempGallery();
  try {
    await callMcp(
      {
        ITASCA_GALLERY_REGISTRY: tmp.regPath,
        ITASCA_SIM_SSH: "nobody@127.0.0.1",
        ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_m15_key",
        ITASCA_SSH_MUX: "0",
        ITASCA_V2_HEALTH_DISABLE: "1",
      },
      async (rpc) => {
        const r1 = await rpc("tools/call", {
          name: "cockpit_get_plot_image",
          arguments: { case_id: "__gallery__", filename: "PUB-01.png", source: "gallery", max_width: 1100 },
        });
        assert.notEqual(r1.result?.isError, true, `Expected success, got: ${JSON.stringify(r1.result)}`);
        const sc1 = r1.result?.structuredContent;
        assert.equal(sc1?.ok, true);
        assert.equal(sc1?.source, "gallery");
        assert.equal(sc1?.filename, "PUB-01.png");
        assert.ok(String(sc1?.data_uri || "").startsWith("data:image/"), "data_uri must be valid image data URI");
        assert.ok(String(sc1?.ver || "").includes(":"), "ver must contain mtimeNs:size");

        // Second call should hit Mac server LRU cache immediately
        const r2 = await rpc("tools/call", {
          name: "cockpit_get_plot_image",
          arguments: { case_id: "__gallery__", filename: "PUB-01.png", source: "gallery", max_width: 1100 },
        });
        assert.match(String(r2.result?.content?.[0]?.text || ""), /cache/, "Second gallery call must hit Mac LRU cache");
      },
    );
  } finally {
    fs.rmSync(tmp.dir, { recursive: true, force: true });
  }
});

test("M15-2: cockpit_get_plot_image blocks traversal, unregistered files, non-images, and symlinks for source=gallery", async () => {
  const tmp = createTempGallery();
  try {
    await callMcp(
      {
        ITASCA_GALLERY_REGISTRY: tmp.regPath,
        ITASCA_SIM_SSH: "nobody@127.0.0.1",
        ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_m15_key",
        ITASCA_SSH_MUX: "0",
        ITASCA_V2_HEALTH_DISABLE: "1",
      },
      async (rpc) => {
        const rTrav = await rpc("tools/call", {
          name: "cockpit_get_plot_image",
          arguments: { case_id: "__gallery__", filename: "../secret.png", source: "gallery" },
        });
        assert.equal(rTrav.result?.isError, true, "Traversal must be blocked");
        assert.match(String(rTrav.result?.content?.[0]?.text || ""), /Blocked/);

        const rUnreg = await rpc("tools/call", {
          name: "cockpit_get_plot_image",
          arguments: { case_id: "__gallery__", filename: "UNREG.png", source: "gallery" },
        });
        assert.equal(rUnreg.result?.isError, true, "Unregistered gallery file must be blocked");
        assert.match(String(rUnreg.result?.content?.[0]?.text || ""), /Blocked unregistered/);

        const rSvg = await rpc("tools/call", {
          name: "cockpit_get_plot_image",
          arguments: { case_id: "__gallery__", filename: "evil.svg", source: "gallery" },
        });
        assert.equal(rSvg.result?.isError, true, "Non-image extension must be blocked");

        const rLink = await rpc("tools/call", {
          name: "cockpit_get_plot_image",
          arguments: { case_id: "__gallery__", filename: "LINK-01.png", source: "gallery" },
        });
        assert.equal(rLink.result?.isError, true, "Symlink inside gallery assets must be blocked");
        assert.match(String(rLink.result?.content?.[0]?.text || ""), /Blocked symlink/);
      },
    );
  } finally {
    fs.rmSync(tmp.dir, { recursive: true, force: true });
  }
});

test("M15-3: cockpit_get_plot_thumbs batches Mac gallery thumbnails locally with whitelist enforcement", async () => {
  const tmp = createTempGallery();
  try {
    await callMcp(
      {
        ITASCA_GALLERY_REGISTRY: tmp.regPath,
        ITASCA_SIM_SSH: "nobody@127.0.0.1",
        ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_m15_key",
        ITASCA_SSH_MUX: "0",
        ITASCA_V2_HEALTH_DISABLE: "1",
      },
      async (rpc) => {
        const rBatch = await rpc("tools/call", {
          name: "cockpit_get_plot_thumbs",
          arguments: {
            case_id: "__gallery__",
            max_width: 320,
            items: [
              { filename: "PUB-01.png", source: "gallery" },
              { filename: "PUB-02.png", source: "gallery" },
              { filename: "UNREG.png", source: "gallery" },
              { filename: "LINK-01.png", source: "gallery" },
            ],
          },
        });
        const sc = rBatch.result?.structuredContent;
        assert.equal(sc?.ok, true);
        assert.equal(sc?.items?.length, 4);
        assert.equal(sc.items[0]?.ok, true);
        assert.equal(sc.items[1]?.ok, true);
        assert.equal(sc.items[2]?.ok, false);
        assert.match(String(sc.items[2]?.error || ""), /Blocked unregistered/);
        assert.equal(sc.items[3]?.ok, false);
        assert.match(String(sc.items[3]?.error || ""), /Blocked symlink/);

        // Repeat batch -> valid items hit server cache
        const rBatch2 = await rpc("tools/call", {
          name: "cockpit_get_plot_thumbs",
          arguments: {
            case_id: "__gallery__",
            max_width: 320,
            items: [
              { filename: "PUB-01.png", source: "gallery" },
              { filename: "PUB-02.png", source: "gallery" },
            ],
          },
        });
        assert.equal(rBatch2.result?.structuredContent?.cache_hits, 2, "Both gallery thumbnails must hit server cache");
      },
    );
  } finally {
    fs.rmSync(tmp.dir, { recursive: true, force: true });
  }
});

test("M15-4: Frontend M5 gallery wiring & compare-viewer fts tab guard", () => {
  const ftsSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "fts.ts"), "utf8");
  const cvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "compare-viewer.ts"), "utf8");
  const pcSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "plot-cache.ts"), "utf8");

  assert.match(ftsSrc, /data-source="gallery"/, "fts.ts must mark M5 thumbnails with data-source=\"gallery\"");
  assert.match(ftsSrc, /data-gallery-idx=/, "fts.ts must wire gallery preview buttons");
  assert.match(ftsSrc, /openSingleViewer\("__gallery__"/, "fts.ts must open gallery items via openSingleViewer");
  assert.match(ftsSrc, /observeVisibleThumbs/, "fts.ts must lazy-observe visible M5 thumbnails");
  assert.match(cvSrc, /if \(srcKind === "gallery"\) return store\.tab === "fts"/, "compare-viewer must allow gallery lightbox on fts tab");
  assert.match(cvSrc, /loadPlotImage\(caseId,\s*metaA\.name,\s*1100,\s*plotVersion\(metaA\),\s*srcA\)/, "openCompareViewer must forward source for A/B compare");
  assert.match(pcSrc, /"gallery"/, "plot-cache must support gallery PlotSourceKind");
  assert.match(pcSrc, /root\.closest\("\.pool-items-list"\)\s*\|\|\s*root\.closest\("\.tab-pane"\)/, "observeVisibleThumbs must resolve active scroll root instead of hardcoding #pane-cases");
  assert.match(ftsSrc, /observeVisibleThumbs\(listEl,\s*listEl\)/, "fts.ts must pass .pool-items-list as IntersectionObserver scrollRoot");
});

test("M15-5 (Red-team -> Green): 8 high-entropy 480x480 gallery thumbs enforce <1 MiB aggregate budget with deferred spill on cold & warm cache", async () => {
  const { execFileSync } = await import("node:child_process");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ic-m15-budget-"));
  const assetsDir = path.join(dir, "assets");
  fs.mkdirSync(assetsDir, { recursive: true });
  const reg = [];
  for (let i = 0; i < 8; i++) {
    const fn = `NOISE-0${i}.png`;
    reg.push({ id: `NOISE-0${i}`, tier: "S-顶刊发表", title: `Noise ${i}`, asset_file: fn, added_at: "2026-11-27 12:00" });
  }
  const pyGen = `
import random, sys
from pathlib import Path
from PIL import Image
out_dir = Path(sys.argv[1])
rng = random.Random(15)
for i in range(8):
    im = Image.frombytes("RGB", (480, 480), rng.randbytes(480 * 480 * 3))
    im.save(out_dir / f"NOISE-0{i}.png", format="PNG")
`;
  const pyBin = fs.existsSync(path.join(os.homedir(), ".local", "bin", "python3"))
    ? path.join(os.homedir(), ".local", "bin", "python3")
    : "python3";
  execFileSync(pyBin, ["-B", "-c", pyGen, assetsDir]);
  const regPath = path.join(dir, "registry.json");
  fs.writeFileSync(regPath, JSON.stringify(reg, null, 2), "utf8");

  try {
    await callMcp(
      {
        ITASCA_GALLERY_REGISTRY: regPath,
        ITASCA_SIM_SSH: "nobody@127.0.0.1",
        ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_m15_key",
        ITASCA_SSH_MUX: "0",
        ITASCA_V2_HEALTH_DISABLE: "1",
      },
      async (rpc) => {
        const itemsArg = reg.map((r) => ({ filename: r.asset_file, source: "gallery" }));
        // Cold batch: must defer tail items so total JSON stays strictly < 1 MiB
        const r1 = await rpc("tools/call", {
          name: "cockpit_get_plot_thumbs",
          arguments: { case_id: "__gallery__", max_width: 480, items: itemsArg },
        });
        const sc1 = r1.result?.structuredContent;
        const bytes1 = Buffer.byteLength(JSON.stringify(sc1), "utf8");
        assert.ok(bytes1 < 1024 * 1024, `Cold gallery batch exceeded 1 MiB: ${bytes1} bytes`);
        const ok1 = sc1.items.filter((x) => x.ok).length;
        const def1 = sc1.items.filter((x) => x.deferred).length;
        assert.ok(ok1 >= 1 && def1 >= 1, `Expected partial ok + deferred spill, got ok=${ok1} deferred=${def1}`);

        // Warm all 8 into server cache via deferred follow-up batch, then request all 8 again to verify warm-cache aggregate cap too
        const remArg = sc1.items.filter((x) => x.deferred).map((x) => ({ filename: x.filename, source: "gallery" }));
        await rpc("tools/call", {
          name: "cockpit_get_plot_thumbs",
          arguments: { case_id: "__gallery__", max_width: 480, items: remArg },
        });
        const rWarm = await rpc("tools/call", {
          name: "cockpit_get_plot_thumbs",
          arguments: { case_id: "__gallery__", max_width: 480, items: itemsArg },
        });
        const scWarm = rWarm.result?.structuredContent;
        const bytesWarm = Buffer.byteLength(JSON.stringify(scWarm), "utf8");
        assert.ok(bytesWarm < 1024 * 1024, `Warm-cache gallery batch exceeded 1 MiB: ${bytesWarm} bytes`);
        assert.ok(scWarm.items.some((x) => x.deferred), "Warm-cache 8x high-entropy batch must also defer overflow items");
      },
    );
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("M15-6 (Red->Green): <=680KB high-res gallery PNG serves lossless untouched & lightbox blocks native image drag / GPU blur", async () => {
  const { execFileSync } = await import("node:child_process");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ic-m15-lossless-"));
  const assetsDir = path.join(dir, "assets");
  fs.mkdirSync(assetsDir, { recursive: true });
  const pyGen = `
import sys
from pathlib import Path
from PIL import Image, ImageDraw
out_dir = Path(sys.argv[1])
# 2400x2000 scientific chart-like crisp PNG (~30 KB) -> must pass through 100% lossless PNG untouched
im = Image.new("RGB", (2400, 2000), (255, 255, 255))
dr = ImageDraw.Draw(im)
dr.rectangle([100, 100, 2300, 1900], outline=(0, 0, 0), width=4)
dr.line([(120, 1800), (1200, 400), (2200, 1200)], fill=(220, 38, 38), width=6)
im.save(out_dir / "CHART-HR.png", format="PNG")
`;
  const pyBin = fs.existsSync(path.join(os.homedir(), ".local", "bin", "python3"))
    ? path.join(os.homedir(), ".local", "bin", "python3")
    : "python3";
  execFileSync(pyBin, ["-B", "-c", pyGen, assetsDir]);
  const origBytes = fs.readFileSync(path.join(assetsDir, "CHART-HR.png"));
  const regPath = path.join(dir, "registry.json");
  fs.writeFileSync(
    regPath,
    JSON.stringify([{ id: "CHART-HR", tier: "S-顶刊发表", title: "High-Res Chart", asset_file: "CHART-HR.png", added_at: "2026-11-27 13:00" }]),
    "utf8",
  );
  try {
    await callMcp(
      {
        ITASCA_GALLERY_REGISTRY: regPath,
        ITASCA_SIM_SSH: "nobody@127.0.0.1",
        ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_m15_key",
        ITASCA_SSH_MUX: "0",
        ITASCA_V2_HEALTH_DISABLE: "1",
      },
      async (rpc) => {
        const r = await rpc("tools/call", {
          name: "cockpit_get_plot_image",
          arguments: { case_id: "__gallery__", filename: "CHART-HR.png", source: "gallery", max_width: 1100 },
        });
        const sc = r.result?.structuredContent;
        assert.equal(sc?.ok, true);
        assert.equal(sc?.lossless, true, "<=680KB high-res PNG must passthrough lossless");
        assert.equal(sc?.width, 2400);
        assert.equal(sc?.height, 2000);
        assert.ok(String(sc?.data_uri || "").startsWith("data:image/png;base64,"), "Lossless PNG must preserve image/png MIME");
        const decoded = Buffer.from(String(sc.data_uri).split(",")[1], "base64");
        assert.equal(decoded.equals(origBytes), true, "Returned PNG bytes must be bit-identical to original");
      },
    );
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }

  // Static guards for drag-ghost elimination, cursor-anchored zoom, GPU sharpness, and M1-M7 distinction
  const cvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "compare-viewer.ts"), "utf8");
  const uiSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "build-ui.mjs"), "utf8");
  const ftsSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "fts.ts"), "utf8");
  assert.match(cvSrc, /dragstart.*preventDefault/, "Lightbox viewport must block native dragstart");
  assert.match(cvSrc, /draggable="false"/, "Lightbox <img> elements must disable native HTML5 dragging");
  assert.match(cvSrc, /setViewerZoomAt\(/, "Wheel zoom must anchor to cursor position");
  assert.match(uiSrc, /\.lb-single \.lb-img-wrap img[^}]*-webkit-user-drag:\s*none/, "Single lightbox img must disable -webkit-user-drag");
  assert.ok(!/\.cmp-zoom-layer\s*\{[^}]*will-change:\s*transform/.test(uiSrc), ".cmp-zoom-layer must not pin will-change:transform (causes blurry 1x GPU texture upscale)");
  assert.match(ftsSrc, /POOL_UI_META/, "fts.ts must provide distinct M1-M7 stage metadata");
  assert.match(ftsSrc, /SUBPOOL_ZH/, "fts.ts must translate internal English subpool keys to Chinese");
});

test("M15-7 (Red->Green): >680KB scientific PNG upgrades to lossless WebP (<=680KB) preserving 100% native pixels", async () => {
  const { execFileSync } = await import("node:child_process");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ic-m15-webp-"));
  const assetsDir = path.join(dir, "assets");
  fs.mkdirSync(assetsDir, { recursive: true });
  const pyGen = `
import random, sys
from pathlib import Path
from PIL import Image, ImageDraw
out_dir = Path(sys.argv[1])
# Build a ~1.62MB PNG (680KB < sz <= 2.2MB) whose lossless WebP compresses well below 680KB
im = Image.new("RGB", (900, 600), (255, 255, 255))
dr = ImageDraw.Draw(im)
rng = random.Random(42)
for x in range(0, 900, 4):
    c = (rng.randint(20, 220), rng.randint(20, 220), rng.randint(20, 220))
    dr.line([(x, 0), (x, 600)], fill=c, width=2)
im.save(out_dir / "BIG-CHART.png", format="PNG", compress_level=0)
`;
  const pyBin = fs.existsSync(path.join(os.homedir(), ".local", "bin", "python3"))
    ? path.join(os.homedir(), ".local", "bin", "python3")
    : "python3";
  execFileSync(pyBin, ["-B", "-c", pyGen, assetsDir]);
  const sz = fs.statSync(path.join(assetsDir, "BIG-CHART.png")).size;
  assert.ok(sz > 680_000, `Fixture PNG must be >680KB to exercise WebP lossless path, got ${sz}`);
  const regPath = path.join(dir, "registry.json");
  fs.writeFileSync(
    regPath,
    JSON.stringify([{ id: "BIG-CHART", tier: "S-顶刊发表", title: "Big Chart", asset_file: "BIG-CHART.png", added_at: "2026-11-27 13:20" }]),
    "utf8",
  );
  try {
    await callMcp(
      {
        ITASCA_GALLERY_REGISTRY: regPath,
        ITASCA_SIM_SSH: "nobody@127.0.0.1",
        ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_m15_key",
        ITASCA_SSH_MUX: "0",
        ITASCA_V2_HEALTH_DISABLE: "1",
      },
      async (rpc) => {
        const r = await rpc("tools/call", {
          name: "cockpit_get_plot_image",
          arguments: { case_id: "__gallery__", filename: "BIG-CHART.png", source: "gallery", max_width: 2600 },
        });
        const sc = r.result?.structuredContent;
        assert.equal(sc?.ok, true);
        assert.ok(String(sc?.data_uri || "").startsWith("data:image/webp;base64,"), "Expected WebP encoding for >680KB gallery PNG");
        assert.equal(sc?.lossless, true, "Compressible >680KB scientific PNG must upgrade to lossless WebP");
        assert.equal(sc?.width, 900);
        assert.equal(sc?.height, 600);
        assert.ok(Buffer.byteLength(JSON.stringify(sc), "utf8") < 1024 * 1024);
      },
    );
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("M15-8 (Red->Green): ROI viewport crop returns native-pixel lossless tile (<1 MiB) on multi-MB giant gallery PNG", async () => {
  const { execFileSync } = await import("node:child_process");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ic-m15-roi-"));
  const assetsDir = path.join(dir, "assets");
  fs.mkdirSync(assetsDir, { recursive: true });
  const pyGen = `
import random, sys
from pathlib import Path
from PIL import Image, ImageDraw
out_dir = Path(sys.argv[1])
# Giant 4000x3000 chart whose full lossless PNG is >2.5MB, but a 25%x25% ROI tile (1000x750) is lossless & <680KB
im = Image.new("RGB", (4000, 3000), (255, 255, 255))
dr = ImageDraw.Draw(im)
rng = random.Random(7)
for i in range(400):
    x1, y1 = rng.randint(0, 3999), rng.randint(0, 2999)
    x2, y2 = rng.randint(0, 3999), rng.randint(0, 2999)
    dr.line([(x1, y1), (x2, y2)], fill=(rng.randint(0, 200), rng.randint(0, 200), rng.randint(0, 200)), width=3)
im.save(out_dir / "GIANT-4K.png", format="PNG", compress_level=0)
`;
  const pyBin = fs.existsSync(path.join(os.homedir(), ".local", "bin", "python3"))
    ? path.join(os.homedir(), ".local", "bin", "python3")
    : "python3";
  execFileSync(pyBin, ["-B", "-c", pyGen, assetsDir]);
  const regPath = path.join(dir, "registry.json");
  fs.writeFileSync(
    regPath,
    JSON.stringify([{ id: "GIANT-4K", tier: "A-三行对标", title: "Giant 4K Sheet", asset_file: "GIANT-4K.png", added_at: "2026-11-27 13:30" }]),
    "utf8",
  );
  try {
    await callMcp(
      {
        ITASCA_GALLERY_REGISTRY: regPath,
        ITASCA_SIM_SSH: "nobody@127.0.0.1",
        ITASCA_SIM_SSH_KEY: "/tmp/nonexistent_cockpit_m15_key",
        ITASCA_SSH_MUX: "0",
        ITASCA_V2_HEALTH_DISABLE: "1",
      },
      async (rpc) => {
        const r = await rpc("tools/call", {
          name: "cockpit_get_plot_image",
          arguments: {
            case_id: "__gallery__",
            filename: "GIANT-4K.png",
            source: "gallery",
            max_width: 2400,
            crop: { x: 0.25, y: 0.25, w: 0.25, h: 0.25 },
          },
        });
        const sc = r.result?.structuredContent;
        assert.equal(sc?.ok, true, `ROI crop failed: ${JSON.stringify(sc)}`);
        assert.equal(sc?.lossless, true, "ROI crop of 1000x750 region must be lossless");
        assert.equal(sc?.crop_box?.px_w, 1000);
        assert.equal(sc?.crop_box?.px_h, 750);
        assert.ok(Math.abs(sc.crop_box.x - 0.25) < 1e-4 && Math.abs(sc.crop_box.w - 0.25) < 1e-4);
        assert.ok(Buffer.byteLength(JSON.stringify(sc), "utf8") < 1024 * 1024);
      },
    );
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }

  const cvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "compare-viewer.ts"), "utf8");
  const uiSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "build-ui.mjs"), "utf8");
  assert.match(cvSrc, /scheduleRoiTileFetch\(/, "compare-viewer must schedule ROI native-pixel tiles on deep zoom");
  assert.match(cvSrc, /id="lb-roi-tile"/, "compare-viewer must render aligned ROI overlay tile");
  assert.match(cvSrc, /!tileEl\.hidden/, "scheduleRoiTileFetch must never skip when replacement DOM tile is hidden");
  assert.match(uiSrc, /\.lb-single \.lb-img-frame/, "build-ui must define tight aspect-ratio image frame for zero-drift ROI alignment");
});
