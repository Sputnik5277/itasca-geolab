import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(__dirname, "..");

const readUtf8 = (rel) => fs.readFileSync(path.join(PLUGIN_ROOT, rel), "utf8");

test("M13-1 (Stage 1): ? help modal, M1-M7 4-color legend, static micro-hints, and truthful lightbox footer", () => {
  const buildUi = readUtf8("src/build-ui.mjs");
  const ui = readUtf8("src/ui.ts");
  const cases = readUtf8("src/tabs/cases.ts");
  const viewer = readUtf8("src/shared/compare-viewer.ts");
  const appHtml = readUtf8("dist/app.html");

  // Top-bar buttons & native dialogs exist and never force display directly on closed <dialog>
  assert.match(buildUi, /id="btn-help"/);
  assert.match(buildUi, /id="help-modal"/);
  assert.doesNotMatch(appHtml, /dialog\.cockpit-modal\{[^}]*display:/);

  // M1-M7 4-color inline legend & static micro-hints
  assert.match(cases, /class="lineage-legend muted"/);
  assert.match(cases, /lg-dot done/);
  assert.match(cases, /lg-dot stale/);
  assert.match(cases, /点行联动筛图/);
  assert.match(cases, /点图全屏放大 · 点「钉选A」/);

  // Lightbox hints must strictly match real bound shortcuts (no fake 1-5 mode keys)
  assert.match(viewer, /双击 2\.5× · 滚轮\/\+-\/0 缩放|双击 2\.5× · 滚轮\/\+\/-\/0 缩放/);
  assert.match(viewer, /闪烁态空格切换/);
  assert.doesNotMatch(viewer, /1并排|2闪烁/);

  // Help modal context-awareness and 4-overlay mutual exclusion
  assert.match(ui, /openHelpModal[\s\S]*?closeCmdModal\(\);[\s\S]*?closeLinksDrawer\(\);/);
  assert.match(ui, /HELP_TAB_GUIDES\[curTab\]/);
  assert.match(ui, /HELP_GLOSSARY/);
});

test("M13-2 (Stage 2 Coupled): Cmd+K palette, Chinese IME guard, 4-overlay exclusivity, and OS shortcut safety", () => {
  const buildUi = readUtf8("src/build-ui.mjs");
  const ui = readUtf8("src/ui.ts");

  assert.match(buildUi, /id="btn-cmd"/);
  assert.match(buildUi, /id="cmd-modal"/);
  assert.match(ui, /\(e\.metaKey \|\| e\.ctrlKey\) && !e\.altKey && \(e\.key === "k" \|\| e\.key === "K"\)/);
  // Must guard lightbox open & close other overlays
  assert.match(ui, /openCmdModal[\s\S]*?if \(!dlg \|\| isLightboxOpen\(\)\) return;[\s\S]*?closeHelpModal\(\);[\s\S]*?closeLinksDrawer\(\);/);
  // Must guard Chinese IME composition before executing Enter in Cmd+K input
  assert.match(ui, /if \(e\.isComposing \|\| \(e as any\)\.keyCode === 229\) return;/);
  // switchTab closes all 4 overlay surfaces
  assert.match(ui, /function switchTab[\s\S]*?closeLightbox\(\);[\s\S]*?closeHelpModal\(\);[\s\S]*?closeCmdModal\(\);[\s\S]*?closeLinksDrawer\(\);/);
  // Never hijacks browser shortcuts Cmd+R / Cmd+F / Cmd+W
  assert.doesNotMatch(ui, /metaKey.*key === ["'][rfwRFW]["']/);
});

test("M13-3 (Stage 2 Coupled): View state persistence restores selectedCase BEFORE first switchTab rAF and guards opaque iframes", () => {
  const ui = readUtf8("src/ui.ts");

  assert.match(ui, /VIEW_STATE_KEY = "itasca_cockpit_view_v1"/);
  assert.match(ui, /try \{\s*sessionStorage\.setItem/);
  assert.match(ui, /try \{\s*const params = new URLSearchParams\(\);[\s\S]*?window\.history\.replaceState/);
  // Regression guard for P0 boot race: store.selectedCase MUST be assigned before requestAnimationFrame(() => switchTab(...))
  const bootMatch = ui.match(/async function boot\(\) \{([\s\S]*?)poll\.setEnabled/);
  assert.ok(bootMatch, "boot() not found");
  const bootBody = bootMatch[1];
  const idxAssign = bootBody.indexOf("store.selectedCase = restored.caseId");
  const idxSwitch = bootBody.indexOf("switchTab(store.tab)");
  assert.ok(idxAssign > 0 && idxSwitch > idxAssign, "store.selectedCase must be restored before boot switchTab()");
});

test("M13-4 (Stage 2 Coupled): J/K stepping, Esc brush clear + sorted plots parity, and modal-safe clipboard copy", () => {
  const dom = readUtf8("src/shared/dom.ts");
  const cases = readUtf8("src/tabs/cases.ts");
  const viewer = readUtf8("src/shared/compare-viewer.ts");
  const ui = readUtf8("src/ui.ts");

  // Inert-safe clipboard fallback inside open <dialog>
  assert.match(dom, /querySelector<HTMLElement>\("dialog\[open\]"\) \|\| document\.body/);
  // Copy buttons wired in both lightbox modes and case detail header
  assert.match(viewer, /id="btn-lb-copy-path"/);
  assert.match(cases, /id="btn-copy-case"/);
  // All-plots view sorts brushed matches to front and shows truthful count
  assert.match(cases, /orderedPlots = store\.brushedGroup[\s\S]*?plotMatchesBrushedGroup/);
  assert.match(cases, /class="brush-banner"/);
  // Esc clears brush on cases tab, J/K step cases only on cases tab
  assert.match(ui, /e\.key === "Escape"[\s\S]*?store\.tab === "cases" && clearCasesBrush\(\)/);
  assert.match(ui, /\(e\.key === "j" \|\| e\.key === "J"\) && store\.tab === "cases"/);
  assert.match(ui, /\(e\.key === "k" \|\| e\.key === "K"\) && store\.tab === "cases"/);
});

test("M13-5 (Build & Redlines): dist/app.html < 1 MiB, CRLF=0, light --bg fallback, and narrow-width topbar media guard", () => {
  const appPath = path.join(PLUGIN_ROOT, "dist", "app.html");
  const buf = fs.readFileSync(appPath);
  const html = buf.toString("utf8");

  assert.ok(buf.length < 1_048_576, `dist/app.html must stay < 1 MiB, got ${buf.length} B`);
  assert.equal(buf.includes(0x0d), false, "dist/app.html must have CRLF=0");
  assert.match(html, /:root\[data-theme=(?:"light"|light)\]/);
  assert.match(html, /--bg:\s*var\(--color-background-primary,\s*#f5f7fb\)/);
  assert.match(html, /@media\s*\(max-width:\s*480px\)/);
  const head = html.slice(0, html.indexOf('<script type="module">'));
  assert.doesNotMatch(head, /(?:src|href|url)\s*[=(]\s*["']?https?:\/\//i, "strict CSP: zero external URLs in shell");
});

test("M13-6 (Lossless Logo Compaction): inlined brand SVG is pixel-exact equivalent and saves >= 11 KB", () => {
  const rawSvg = readUtf8("assets/logo.svg");
  const appBuf = fs.readFileSync(path.join(PLUGIN_ROOT, "dist", "app.html"));
  const appHtml = appBuf.toString("utf8");

  assert.ok(appBuf.length < 1_048_576, `dist/app.html exceeded 1 MiB: ${appBuf.length} B`);

  const logoMatch = appHtml.match(/<span class="brand-pill"[^>]*>(<svg[\s\S]*?<\/svg>)<\/span>/);
  assert.ok(logoMatch, "inlined brand SVG not found in dist/app.html");
  const builtSvg = logoMatch[1];
  assert.ok(builtSvg.length < 3000, `Expected compacted brand SVG < 3 KB, got ${builtSvg.length} B`);
  assert.ok(Buffer.byteLength(rawSvg, "utf8") - Buffer.byteLength(builtSvg, "utf8") >= 11_000, "Expected >= 11 KB SVG compaction savings");

  // Reconstruct pixel maps from raw <rect>s and built <path>s and assert 100% pixel-grid identity
  const pxRaw = new Map();
  for (const m of rawSvg.matchAll(/<rect\s+x="(\d+)"\s+y="(\d+)"\s+width="(\d+)"\s+height="(\d+)"\s+fill="([^"]+)"\s*\/>/g)) {
    const [x0, y0, w, h, fill] = [Number(m[1]), Number(m[2]), Number(m[3]), Number(m[4]), m[5]];
    for (let dy = 0; dy < h; dy++) for (let dx = 0; dx < w; dx++) pxRaw.set(`${x0 + dx},${y0 + dy}`, fill);
  }
  const pxBuilt = new Map();
  for (const pm of builtSvg.matchAll(/<path\s+fill="([^"]+)"\s+d="([^"]+)"\s*\/>/g)) {
    const fill = pm[1];
    for (const sm of pm[2].matchAll(/M(\d+)\s+(\d+)h(\d+)v1h-\3z/g)) {
      const [x0, y0, w] = [Number(sm[1]), Number(sm[2]), Number(sm[3])];
      for (let dx = 0; dx < w; dx++) pxBuilt.set(`${x0 + dx},${y0}`, fill);
    }
  }
  assert.equal(pxBuilt.size, pxRaw.size, `Pixel count mismatch: built=${pxBuilt.size}, raw=${pxRaw.size}`);
  for (const [k, fill] of pxRaw) {
    assert.equal(pxBuilt.get(k), fill, `Pixel color mismatch at (${k})`);
  }
});

