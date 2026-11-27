import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(__dirname, "..");

test("M12-1 (Wave 1): all skins define complete semantic/chart tokens, toast > drawer z-index, and full-viewport single lightbox", () => {
  const uiSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "build-ui.mjs"), "utf8");
  for (const skin of ['data-skin="dark"', 'data-skin="mist"', 'data-skin="paper"']) {
    const idx = uiSrc.indexOf(skin);
    assert.ok(idx > 0, `Missing ${skin}`);
    const block = uiSrc.slice(idx, uiSrc.indexOf("}", idx));
    assert.match(block, /--warn:/, `${skin} must define --warn`);
    assert.match(block, /--err:/, `${skin} must define --err`);
    assert.match(block, /--chart-a:/, `${skin} must define --chart-a`);
    assert.match(block, /--chart-b:/, `${skin} must define --chart-b`);
  }
  assert.match(uiSrc, /\.lb-box\.lb-single\s*\{[\s\S]*width:\s*98vw;\s*height:\s*95dvh;/, "Single lightbox must fill 98vw x 95dvh");
  assert.match(uiSrc, /\.lb-single \.lb-img-wrap img\s*\{[\s\S]*width:\s*100%;\s*height:\s*100%;/, "Single lightbox img must stretch 100% with contain");
  assert.match(uiSrc, /#toast\s*\{[\s\S]*z-index:\s*100;/, "#toast must sit above Links drawer (z-index 90)");
  const cvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "compare-viewer.ts"), "utf8");
  assert.match(cvSrc, /Math\.exp\(-clamped \* 0\.0028\)/, "Wheel zoom must scale proportionally to deltaY");
  assert.match(cvSrc, /viewer\.kind === "compare" && viewer\.mode === "blink"/, "Blink double-click must not conflict with A/B toggle");
});

test("M12-2 (Wave 2): plot-pin-btn moved out of thumbnail overlay (>=32px), roadmap 4:3 contain preserved, and gantt hit targets >=24px", () => {
  const uiSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "build-ui.mjs"), "utf8");
  assert.match(uiSrc, /\.plot-foot\s*\{/, "Plot footer bar must host pin button without occluding thumbnail");
  assert.match(uiSrc, /\.plot-pin-btn\s*\{[\s\S]*min-height:\s*32px;/, "plot-pin-btn must meet >=32px desktop touch target");
  assert.match(uiSrc, /\.roadmap-thumb-btn \.plot-thumb,\s*\.theory-thumb-btn \.plot-thumb\s*\{[\s\S]*aspect-ratio:\s*4 \/ 3;/, "Roadmap & theory thumbs must keep 4:3 aspect ratio");
  assert.match(uiSrc, /\.trace-bar\s*\{[\s\S]*height:\s*24px;/, "Gantt bar must be >=24px tall for reliable clicking");
  assert.match(uiSrc, /\.story-legend \.pill\s*\{[\s\S]*max-width:\s*none;/, "Downgrade badge in story-legend must not truncate");
  const casesSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "cases.ts"), "utf8");
  assert.match(casesSrc, /class="plot-foot"/, "cases.ts must place plot-pin-btn inside .plot-foot");
});

test("M12-3 (Wave 3): Links drawer guards 5s poll clobber + W3C APG focus/Tab trap + global shortcut guard", () => {
  const linksSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "links.ts"), "utf8");
  assert.match(linksSrc, /nextDrawerSig !== lastDrawerSig/, "Links drawer must skip DOM rewrite when 5s poll data unchanged");
  assert.match(linksSrc, /e\.key === "Tab"/, "Links drawer must trap Tab focus inside dialog");
  assert.match(linksSrc, /export function isLinksDrawerOpen\(\)/, "links.ts must export isLinksDrawerOpen()");
  const mainUi = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "ui.ts"), "utf8");
  assert.match(mainUi, /if \(isLinksDrawerOpen\(\)\) return;/, "Global shortcuts must yield when Links drawer is open");
});

test("M12-4 (Wave 3): FTS wraps pool item summaries without mid-word cut and Parity stratified table has responsive hide columns", () => {
  const ftsSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "fts.ts"), "utf8");
  assert.match(ftsSrc, /pool-item-summary/, "FTS pool items must wrap cleanly via pool-item-summary");
  assert.match(ftsSrc, /fts-starter-bar/, "FTS resting state must use compact starter bar so 7-pool rises into viewport");
  const paritySrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "parity.ts"), "utf8");
  assert.match(paritySrc, /<th class="col-hide-sm">档位<\/th>/, "Parity stratified table must hide secondary columns on narrow screens");
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  assert.ok(!srvSrc.includes('str(_jd.get("title") or _jd.get("study_preset") or _cid or _fp.stem)[:72]'), "Pool detail titles must not truncate at 72 chars");
  const cvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "shared", "compare-viewer.ts"), "utf8");
  assert.match(cvSrc, /hideToast\(\);/, "Lightbox must dismiss stale loading toast once images are loaded");
  assert.match(cvSrc, /showLoadingLightbox\(meta\.name\)/, "Uncached single plot clicks must open instant in-modal skeleton");
  const pulseSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "pulse.ts"), "utf8");
  assert.match(pulseSrc, /Math\.max\(4,\s*Math\.min\(96,\s*pctLeft\(ts\)\)\)/, "Gantt markers must clamp away from 0%/100% clip edges");
});
