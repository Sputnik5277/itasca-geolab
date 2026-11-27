import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(__dirname, "..");
const readUtf8 = (rel) => fs.readFileSync(path.join(PLUGIN_ROOT, rel), "utf8");

test("M14-1 (Single Plain Toggle & No Guide Banner): top-bar #btn-plain is sole switch, no guide bar or links duplicate", () => {
  const buildUi = readUtf8("src/build-ui.mjs");
  const ui = readUtf8("src/ui.ts");
  const links = readUtf8("src/tabs/links.ts");
  const plain = readUtf8("src/shared/plain.ts");

  assert.match(buildUi, /id="btn-plain"/);
  assert.doesNotMatch(buildUi, /id="plain-guide-bar"/, "Opening plain mode must not show a guide banner");
  assert.doesNotMatch(buildUi, /\.plain-note\b/, "Guide banner CSS must be removed");
  assert.doesNotMatch(ui, /PLAIN_TAB_GUIDES|syncPlainGuideBar/, "Guide banner controller must be removed");
  assert.doesNotMatch(links, /btn-links-plain|geolab-arch-plain/, "Links tab must not maintain a second plain switch");
  assert.match(links, /import \{ isPlainMode \} from "\.\.\/shared\/plain"/);
  assert.match(links, /data-no-plain="1"/, "Links NODE_PLAIN custom prose must guard against double translation");
  assert.match(ui, /if \(store\.tab === "links"\) renderLinksView\(true\)/);
  assert.match(ui, /开启全局白话模式/);
  assert.match(ui, /if \(isPlainMode\(\)\) params\.set\("plain", "1"\)/);
  assert.match(plain, /PLAIN_STORAGE_KEY = "itasca_pilot_plain"/);
});

test("M14-2 (Safety Invariants): skips raw logs/paths/filenames/inputs/modals, one-pass regex, and guards recursive expansion", () => {
  const plain = readUtf8("src/shared/plain.ts");

  for (const guard of [".log-box", ".lb-path", ".case-name", ".plot-fn", ".mono-raw", ".topo-err-box", "#toast", "#cmd-modal", "#help-modal", "[data-no-plain]"]) {
    assert.ok(plain.includes(guard), `plain.ts SKIP_SELECTOR must protect ${guard}`);
  }
  assert.match(plain, /origTextMap = new WeakMap/);
  assert.match(plain, /writtenTextMap = new WeakMap/);
  assert.match(plain, /origAttrMap = new WeakMap/);
  assert.match(plain, /PLAIN_ONE_PASS_RE = new RegExp/);
  assert.match(plain, /observer\?\.disconnect\(\)/);
  assert.match(plain, /getElementById\("error-bar"\)/);
});

test("M14-3 (Full-Site Plain Coverage & Zero Half-Translation): covers M1-M7, compare modes, parity gates, links, and FTS cleanly", async () => {
  // Dynamically evaluate built-in glossary via esbuild-free import of plain.ts logic using Node's native TS stripping
  const mod = await import("../src/shared/plain.ts");
  const t = mod.translatePlainString;

  // M1-M7 exact cases.ts labels (no M3-M7 mismatch)
  assert.equal(t("M1 指令 M2 理论 M3 脚本 M4 监控 M5 成图 M6 经验 M7 收口"), "①下任务 ②查理论 ③写脚本 ④看运行 ⑤出图件 ⑥存经验 ⑦终验收");
  // Compare viewer 5 modes: zero half-Chinese/half-English leftovers
  assert.equal(t("并排 2-up / 瞬切 Blink / 叠影 Onion / 卷帘 Swipe / 差值 Diff"), "左右并排 / 来回闪切 / 透明叠图 / 拉帘对比 / 差异高亮");
  // Parity / Provenance / Gate badges
  assert.equal(t("PROMOTED DEMOTED WATCH HELD Unpaired (难度混淆) 标定达标"), "已定稿 已降级 观察中 暂缓 未配对(难度不同) 误差达标");
  // Pulse & Links technical phrases
  assert.equal(t("Agent 编排实况 · P-Core · TTFT · 违规降模 · 泳道 1 · SSH ControlMaster"), "AI 分工协作实况 · 性能大核 · 首字等待 · 误切小模型 · 第 1 段 · SSH 长连接复用");
  // Idempotency: translating an already translated string must not double-expand
  const sample = t("多工况标定对标 · 准静态能比 · 常驻督察（sim_verifier） · 7 池常驻软件定义资产目录");
  assert.equal(t(sample), sample, "One-pass translation must be idempotent without double expansion");
});

test("M14-4 (Budget & Redlines): dist/app.html stays well under 1 MiB with CRLF=0 and single plain switch", () => {
  const buf = fs.readFileSync(path.join(PLUGIN_ROOT, "dist", "app.html"));
  const html = buf.toString("utf8");

  assert.ok(buf.length < 1_048_576, `dist/app.html exceeded 1 MiB: ${buf.length}`);
  assert.ok(1_048_576 - buf.length >= 5120, `Expected >= 5 KB headroom after plain mode, got ${1_048_576 - buf.length} B`);
  assert.equal(buf.includes(0x0d), false, "dist/app.html must have CRLF=0");
  assert.match(html, /id="btn-plain"/);
  assert.doesNotMatch(html, /id="plain-guide-bar"/);
  assert.doesNotMatch(html, /id="btn-links-plain"/);
  assert.match(html, /itasca_pilot_plain/);
  // Standard Template 2 architecture diagram markers
  assert.match(html, /sw-kpis/);
  assert.match(html, /sw-legend/);
  assert.match(html, /sw-terminal/);
  assert.match(html, /sw-inline-arrow/);
  assert.match(html, /drawer-jumps/);
});
