import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { build, transform } from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

const collapseHtmlPlugin = {
  name: "collapse-html-tpl-ws",
  setup(b) {
    b.onLoad({ filter: /\/src\/.*\.ts$/ }, async (args) => {
      const raw = await fs.readFile(args.path, "utf-8");
      const contents = raw
        .replace(/>\r?\n[ \t]+</g, "><")
        .replace(/>\r?\n[ \t]+\$\{/g, ">${")
        .replace(/\}\r?\n[ \t]+</g, "}<");
      return { contents, loader: "ts" };
    });
  },
};

const treeShakeMcpClientPlugin = {
  name: "treeshake-mcp-client",
  setup(b) {
    b.onResolve({ filter: /^(@modelcontextprotocol\/client|jose|eventsource|eventsource-parser|pkce-challenge)$/ }, async (args) => {
      if (args.pluginData?.resolved) return null;
      const res = await b.resolve(args.path, { resolveDir: args.resolveDir, kind: args.kind, pluginData: { resolved: true } });
      return { ...res, sideEffects: false };
    });
    b.onResolve({ filter: /\/(cfWorkerProvider|shimsBrowser|public-)/ }, async (args) => {
      if (args.pluginData?.resolved) return null;
      const res = await b.resolve(args.path, { resolveDir: args.resolveDir, kind: args.kind, pluginData: { resolved: true } });
      return { ...res, sideEffects: false };
    });
  },
};

const bundled = await build({
  entryPoints: [path.join(root, "src", "ui.ts")],
  bundle: true,
  minify: true,
  legalComments: "none",
  format: "esm",
  target: ["es2022"],
  plugins: [collapseHtmlPlugin, treeShakeMcpClientPlugin],
  write: false,
});

const jsCode = bundled.outputFiles[0].text;
const rawLogoSvg = await fs.readFile(path.join(root, "assets", "logo.svg"), "utf-8");

function compactPixelSvg(svg) {
  const rectRe = /<rect\s+x="(\d+)"\s+y="(\d+)"\s+width="(\d+)"\s+height="(\d+)"\s+fill="([^"]+)"\s*\/>/g;
  const totalRects = (svg.match(/<rect\b/g) || []).length;
  const matches = Array.from(svg.matchAll(rectRe));
  if (!totalRects || matches.length !== totalRects) return svg;
  const px = new Map();
  for (const m of matches) {
    const x0 = Number(m[1]), y0 = Number(m[2]), w = Number(m[3]), h = Number(m[4]), fill = m[5];
    for (let dy = 0; dy < h; dy++) {
      for (let dx = 0; dx < w; dx++) px.set(`${x0 + dx},${y0 + dy}`, fill);
    }
  }
  const byFill = new Map();
  for (const [k, fill] of px) {
    const [x, y] = k.split(",").map(Number);
    if (!byFill.has(fill)) byFill.set(fill, new Map());
    const rows = byFill.get(fill);
    if (!rows.has(y)) rows.set(y, []);
    rows.get(y).push(x);
  }
  const paths = [];
  for (const [fill, rows] of byFill) {
    const segs = [];
    for (const y of Array.from(rows.keys()).sort((a, b) => a - b)) {
      const xs = rows.get(y).sort((a, b) => a - b);
      let s = xs[0], p = xs[0];
      for (let i = 1; i < xs.length; i++) {
        if (xs[i] === p + 1) p = xs[i];
        else { const w = p - s + 1; segs.push(`M${s} ${y}h${w}v1h-${w}z`); s = p = xs[i]; }
      }
      const w = p - s + 1;
      segs.push(`M${s} ${y}h${w}v1h-${w}z`);
    }
    paths.push(`<path fill="${fill}" d="${segs.join("")}"/>`);
  }
  return svg.replace(rectRe, "").replace("</svg>", `${paths.join("")}</svg>`).trim();
}

const inlineBrandLogo = compactPixelSvg(rawLogoSvg).replace('width="600" height="600"', 'class="brand-mascot" width="22" height="22"');

const css = `
:root {
  --bg: var(--color-background-primary, #020617);
  --bg2: var(--color-background-secondary, #0d1b33);
  --bg3: var(--color-background-tertiary, #16294a);
  --navy: #0F2143;
  --gold: #BDA566;
  --gold-small: #D4BE7F;
  --bg-grid: rgba(30, 41, 59, 0.36);
  --fg: var(--color-text-primary, #F8FAFC);
  --fg2: var(--color-text-secondary, #CBD5E1);
  --fg3: #94A3B8;
  --bd: var(--color-border-primary, rgba(226, 232, 240, 0.22));
  --bd-strong: rgba(212, 190, 127, 0.52);
  --glass-edge: rgba(255, 255, 255, 0.24);
  --specular: inset 0 1.5px 1px 0 rgba(255, 255, 255, 0.26), inset 0 -1px 1px 0 rgba(189, 165, 102, 0.22);
  --surface-canvas: var(--bg);
  --surface-card: linear-gradient(145deg, rgba(22, 42, 74, 0.78) 0%, rgba(11, 22, 42, 0.62) 100%);
  --surface-sub: linear-gradient(135deg, rgba(255, 255, 255, 0.11) 0%, rgba(255, 255, 255, 0.04) 100%);
  --card-elev: 0 14px 36px -8px rgba(0, 0, 0, 0.62), 0 3px 10px -2px rgba(0, 0, 0, 0.42);
  --blob-1: #102A4C;
  --blob-2: #5A4820;
  --blob-3: #1C4A66;
  --blob-4: #184436;
  --blob-5: #4A3B1E;
  --blob-op: 0.70;
  --glass-blur: blur(24px) saturate(180%);
  --ok: var(--color-text-success, #10B981);
  --warn: var(--color-text-warning, #f59e0b);
  --err: var(--color-text-danger, #f87171);
  --accent: var(--color-text-info, #D4BE7F);
  --accent-fg: #020617;
  --chart-a: #38bdf8;
  --chart-b: #fb923c;
  --chart-ref: #94a3b8;
  --chart-idle: #475569;
  --text-kpi: 18px;
  --text-heading: 14px;
  --text-body: 13px;
  --text-meta: 11.5px;
  --role-entry-bd: #10B981;
  --role-core-bd: #38bdf8;
  --role-know-bd: #a78bfa;
  --role-bridge-bd: #f59e0b;
  --role-guard-bd: #f87171;
  --font: var(--font-sans, -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", sans-serif);
  --mono: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  /* Single unified Apple motion language (GPU-only: transform + opacity + clip-path + stroke-dashoffset) */
  --ease-out: cubic-bezier(0.22, 1, 0.36, 1);
  --dur-fast: 120ms;
  --dur-base: 200ms;
  --dur-slow: 280ms;
}
:root[data-theme="light"] {
  --bg: var(--color-background-primary, #f5f7fb);
  --bg2: var(--color-background-secondary, #ffffff);
  --bg3: var(--color-background-tertiary, #e8f0ed);
  --navy: #0F2143;
  --gold: #8A6D29;
  --gold-small: #5C4B1E;
  --bg-grid: rgba(15, 33, 67, 0.055);
  --fg: var(--color-text-primary, #0A1B2D);
  --fg2: var(--color-text-secondary, #1E3A54);
  --fg3: #3E5469;
  --bd: var(--color-border-primary, rgba(15, 33, 67, 0.20));
  --bd-strong: rgba(138, 109, 41, 0.48);
  --glass-edge: rgba(255, 255, 255, 0.92);
  --specular: inset 0 1.5px 1.5px 0 rgba(255, 255, 255, 0.98), inset 0 -1px 1px 0 rgba(189, 165, 102, 0.24);
  --surface-canvas: color-mix(in srgb, var(--bg) 90%, #0F2143 6%);
  --surface-card: linear-gradient(145deg, rgba(255, 255, 255, 0.84) 0%, rgba(242, 248, 246, 0.62) 100%);
  --surface-sub: linear-gradient(135deg, rgba(232, 240, 238, 0.78) 0%, rgba(224, 234, 232, 0.58) 100%);
  --card-elev: 0 14px 36px -8px rgba(15, 33, 67, 0.16), 0 3px 10px -2px rgba(15, 33, 67, 0.07);
  --blob-1: #0F2143;
  --blob-2: #BDA566;
  --blob-3: #5A8FA8;
  --blob-4: #7E9F8E;
  --blob-5: #D6C49E;
  --blob-op: 0.44;
  --glass-blur: blur(26px) saturate(180%);
  --ok: var(--color-text-success, #047857);
  --warn: var(--color-text-warning, #92400e);
  --err: var(--color-text-danger, #b91c1c);
  --accent: var(--color-text-info, #0F2143);
  --accent-fg: #ffffff;
  --chart-a: #0072b2;
  --chart-b: #c2410c;
  --chart-ref: #64748b;
  --chart-idle: #94a3b8;
  --role-entry-bd: #065F46;
  --role-core-bd: #0369A1;
  --role-know-bd: #6D28D9;
  --role-bridge-bd: #B45309;
  --role-guard-bd: #BE123C;
}
:root[data-skin="dark"] {
  --bg: #020617;
  --bg2: #0d1b33;
  --bg3: #16294a;
  --bg-grid: rgba(30, 41, 59, 0.42);
  --fg: #F8FAFC;
  --fg2: #DAE4F0;
  --fg3: #9FB2C8;
  --bd: rgba(226, 232, 240, 0.24);
  --bd-strong: rgba(212, 190, 127, 0.56);
  --glass-edge: rgba(255, 255, 255, 0.26);
  --specular: inset 0 1.5px 1px 0 rgba(255, 255, 255, 0.28), inset 0 -1px 1px 0 rgba(189, 165, 102, 0.24);
  --surface-canvas: #020617;
  --surface-card: linear-gradient(145deg, rgba(22, 42, 74, 0.78) 0%, rgba(11, 22, 42, 0.62) 100%);
  --surface-sub: linear-gradient(135deg, rgba(255, 255, 255, 0.12) 0%, rgba(255, 255, 255, 0.045) 100%);
  --card-elev: 0 16px 40px -8px rgba(0, 0, 0, 0.65), 0 4px 12px -2px rgba(0, 0, 0, 0.45);
  --blob-1: #102A4C;
  --blob-2: #5E4B20;
  --blob-3: #1E4D6B;
  --blob-4: #194738;
  --blob-5: #4D3D1F;
  --blob-op: 0.72;
  --glass-blur: blur(24px) saturate(180%);
  --ok: #10B981;
  --warn: #f59e0b;
  --err: #f87171;
  --accent: #D4BE7F;
  --accent-fg: #020617;
  --chart-a: #38bdf8;
  --chart-b: #fb923c;
  --chart-ref: #94a3b8;
  --chart-idle: #475569;
  --role-entry-bd: #10B981;
  --role-core-bd: #38BDF8;
  --role-know-bd: #A78BFA;
  --role-bridge-bd: #F59E0B;
  --role-guard-bd: #FB7185;
}
:root[data-skin="mist"] {
  --bg: #DCE4E1;
  --bg2: #F6FAF9;
  --bg3: #E6EFEA;
  --bg-grid: rgba(15, 33, 67, 0.06);
  --fg: #0A1B2D;
  --fg2: #1A344D;
  --fg3: #3D5266;
  --bd: rgba(15, 33, 67, 0.20);
  --bd-strong: rgba(138, 109, 41, 0.52);
  --glass-edge: rgba(255, 255, 255, 0.92);
  --specular: inset 0 1.5px 1.5px 0 rgba(255, 255, 255, 0.98), inset 0 -1px 1px 0 rgba(189, 165, 102, 0.25);
  --surface-canvas: #D8E2DE;
  --surface-card: linear-gradient(145deg, rgba(255, 255, 255, 0.80) 0%, rgba(240, 246, 244, 0.54) 100%);
  --surface-sub: linear-gradient(135deg, rgba(240, 246, 244, 0.78) 0%, rgba(226, 236, 232, 0.56) 100%);
  --card-elev: 0 16px 40px -8px rgba(15, 33, 67, 0.16), 0 3px 10px -2px rgba(15, 33, 67, 0.07);
  --blob-1: #0F2143;
  --blob-2: #BDA566;
  --blob-3: #5A8FA8;
  --blob-4: #7E9F8E;
  --blob-5: #D6C49E;
  --blob-op: 0.56;
  --glass-blur: blur(28px) saturate(185%);
  --ok: #065F46;
  --warn: #92400E;
  --err: #B91C1C;
  --accent: #0F2143;
  --accent-fg: #FFFFFF;
  --chart-a: #0072b2;
  --chart-b: #c2410c;
  --chart-ref: #475569;
  --chart-idle: #94a3b8;
  --role-entry-bd: #065F46;
  --role-core-bd: #0369A1;
  --role-know-bd: #6D28D9;
  --role-bridge-bd: #B45309;
  --role-guard-bd: #BE123C;
}
:root[data-skin="paper"] {
  --bg: #EFE9DD;
  --bg2: #FBF8F1;
  --bg3: #E6DEC8;
  --bg-grid: rgba(68, 55, 34, 0.05);
  --fg: #1A201C;
  --fg2: #2E3832;
  --fg3: #4B5650;
  --bd: rgba(68, 55, 34, 0.22);
  --bd-strong: rgba(122, 92, 30, 0.52);
  --glass-edge: rgba(255, 253, 248, 0.94);
  --specular: inset 0 1.5px 1.5px 0 rgba(255, 254, 250, 0.98), inset 0 -1px 1px 0 rgba(160, 124, 52, 0.24);
  --surface-canvas: #E8E0D0;
  --surface-card: linear-gradient(145deg, rgba(255, 253, 248, 0.84) 0%, rgba(246, 239, 226, 0.60) 100%);
  --surface-sub: linear-gradient(135deg, rgba(242, 235, 220, 0.82) 0%, rgba(234, 225, 208, 0.62) 100%);
  --card-elev: 0 14px 36px -8px rgba(62, 48, 24, 0.16), 0 3px 10px -2px rgba(62, 48, 24, 0.07);
  --blob-1: #5A4B32;
  --blob-2: #C4A562;
  --blob-3: #7A948A;
  --blob-4: #9C8E74;
  --blob-5: #DFC99B;
  --blob-op: 0.48;
  --glass-blur: blur(26px) saturate(175%);
  --ok: #166534;
  --warn: #92400E;
  --err: #991B1B;
  --accent: #7A5C1E;
  --accent-fg: #FFFFFF;
  --chart-a: #0072b2;
  --chart-b: #b45309;
  --chart-ref: #57534e;
  --chart-idle: #a8a29e;
  --role-entry-bd: #166534;
  --role-core-bd: #0369A1;
  --role-know-bd: #6D28D9;
  --role-bridge-bd: #9A3412;
  --role-guard-bd: #9F1239;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
[hidden] { display: none !important; }
html, body { height: 100%; height: 100dvh; background: var(--bg); color: var(--fg); font: var(--text-body)/1.5 var(--font); font-variant-numeric: tabular-nums; -webkit-font-smoothing: antialiased; }
body { display: flex; flex-direction: column; overflow: hidden; }
.mono { font-family: var(--mono); font-variant-numeric: tabular-nums; }
.muted { color: var(--fg2); }
.small { font-size: var(--text-meta); }
.r { text-align: right; }
.truncate { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.c-ok { color: var(--ok); }
.c-warn { color: var(--warn); }
.c-err { color: var(--err); }

button { color: inherit; transition: background-color var(--dur-fast) var(--ease-out), color var(--dur-fast) var(--ease-out), border-color var(--dur-fast) var(--ease-out), transform var(--dur-fast) var(--ease-out), opacity var(--dur-fast) var(--ease-out); }
button:active:not(:disabled) { transform: scale(0.97); }
button:focus-visible, input:focus-visible, select:focus-visible, .sort-th:focus-visible, .click-row:focus-visible, .sw-card:focus-visible, [tabindex="0"]:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }

/* Sticky BLUF Top Bar (Liquid Glass) */
.bluf-bar {
  flex: 0 0 auto; height: 44px; padding: 0 12px;
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  background: var(--surface-card);
  backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  box-shadow: var(--specular);
  border-bottom: 1px solid var(--bd-strong);
}
.brand-pill {
  width: 26px; height: 26px; border-radius: 6px; flex-shrink: 0;
  display: inline-flex; align-items: center; justify-content: center;
  background: var(--bg3);
  border: 1px solid var(--bd-strong);
}
.brand-mascot { width: 20px; height: 20px; flex-shrink: 0; }
.bluf-left { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1; }
#bluf-text { font-weight: 500; font-size: var(--text-body); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; letter-spacing: -0.005em; }
.bluf-right { display: flex; align-items: center; gap: 5px; flex-shrink: 0; }
@media (max-width: 480px) {
  .bluf-bar { padding: 0 8px; gap: 4px; }
  .bluf-right { gap: 4px; }
  .bluf-right .icon-btn { min-width: 28px; padding: 0 6px; }
  #bluf-ts, #btn-skin .skin-txt, #btn-plain .plain-ic { display: none; }
}
@media (max-width: 420px) {
  #btn-help { display: none; }
}
.dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; background: var(--fg2); display: inline-block; transition: background-color var(--dur-base) var(--ease-out); }
.dot.sm { width: 6px; height: 6px; margin-right: 5px; }
.dot.ok, .dot.live { background: var(--ok); }
.dot.warn { background: var(--warn); }
.dot.err { background: var(--err); }

.icon-btn {
  border: 1px solid var(--bd); background: transparent; color: var(--fg2);
  min-width: 32px; min-height: 32px; padding: 0 9px; border-radius: 6px; font: 500 var(--text-meta) var(--font); cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center; gap: 4px;
}
.icon-btn:hover { color: var(--fg); background: var(--bg3); }
.icon-btn.active { color: var(--ok); border-color: color-mix(in srgb, var(--ok) 52%, transparent); background: color-mix(in srgb, var(--ok) 10%, transparent); }
.icon-btn.warn { color: var(--warn); border-color: color-mix(in srgb, var(--warn) 52%, transparent); background: color-mix(in srgb, var(--warn) 10%, transparent); }
.icon-btn.err { color: var(--err); border-color: color-mix(in srgb, var(--err) 55%, transparent); background: color-mix(in srgb, var(--err) 11%, transparent); }
.spin-glyph { display: inline-block; }
.icon-btn.spinning .spin-glyph { animation: spin360 550ms linear infinite; }
@keyframes spin360 { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }

/* Persistent Error & Retractable Context Bars (no height/padding layout transitions!) */
.status-strip {
  flex: 0 0 auto; padding: 6px 12px; display: flex; align-items: center; justify-content: space-between; gap: 8px;
  font-size: var(--text-meta); border-bottom: 1px solid var(--bd);
}
.status-strip[hidden] { display: none; }
#error-bar { background: color-mix(in srgb, var(--err) 11%, var(--bg2)); border-bottom-color: color-mix(in srgb, var(--err) 30%, transparent); }
#attached-bar { background: color-mix(in srgb, var(--ok) 9%, var(--bg2)); border-bottom-color: color-mix(in srgb, var(--ok) 28%, transparent); }
.att-left, .err-left { display: flex; align-items: center; min-width: 0; flex: 1; }
.stale-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 6px 10px; border-radius: 7px; font-size: var(--text-meta);
  background: color-mix(in srgb, var(--warn) 11%, var(--bg2));
  border: 1px solid color-mix(in srgb, var(--warn) 34%, transparent);
}
.fatal-err-card {
  background: color-mix(in srgb, var(--err) 9%, var(--bg2));
  border-color: color-mix(in srgb, var(--err) 32%, transparent);
}

/* GPU-only Sliding Segmented Control */
.tab-bar {
  flex: 0 0 auto; padding: 6px 12px; display: flex; align-items: center;
  border-bottom: 1px solid var(--bd); background: var(--bg);
}
.seg, .tab-seg {
  position: relative; display: inline-flex; align-items: center; padding: 2px; gap: 2px;
  background: var(--bg2); border: 1px solid var(--bd);
  border-radius: 7px; max-width: 100%; overflow-x: auto; scrollbar-width: none;
}
.tab-seg { display: flex; width: 100%; }
@media (min-width: 660px) {
  .tab-seg { display: inline-flex; width: auto; }
}
.seg::-webkit-scrollbar, .tab-seg::-webkit-scrollbar { display: none; }
.seg-thumb {
  position: absolute; inset: 0;
  background: var(--bg3);
  clip-path: inset(2px 100% 2px 2px round 5px);
  opacity: 0; pointer-events: none; will-change: clip-path;
  transition: clip-path var(--dur-base) var(--ease-out), opacity var(--dur-fast) var(--ease-out);
}
.tab-btn, .seg-btn {
  position: relative; z-index: 1; border: none; background: transparent; color: var(--fg2);
  padding: 5px 2px; border-radius: 7px; font: 500 var(--text-meta) var(--font); cursor: pointer; white-space: nowrap;
  display: inline-flex; align-items: center; justify-content: center; gap: 3px; flex-shrink: 0;
}
.tab-btn { flex: 1 1 0; min-width: 0; }
.tab-ic { width: 12px; height: 12px; flex-shrink: 0; opacity: 0.78; }
.tab-btn.active .tab-ic { opacity: 1; color: var(--accent); }
.tab-num { display: none; color: var(--fg3); font-family: var(--mono); font-size: var(--text-meta); }
@media (min-width: 440px) {
  .tab-btn { padding: 5px 8px; font-size: var(--text-body); gap: 4px; }
  .tab-ic { width: 13px; height: 13px; }
  .tab-num { display: inline; }
}
@media (min-width: 660px) {
  .tab-btn { flex: 0 0 auto; padding: 5px 11px; gap: 5px; }
}
.seg-btn { padding: 4px 10px; font-size: var(--text-meta); }
.tab-btn:hover, .seg-btn:hover { color: var(--fg); }
.tab-btn.active, .seg-btn.active { color: var(--fg); font-weight: 600; }

/* Compact Glanceable Top Metric Strip (2x2 on narrow, 4-col on >=660px) */
.hero-strip { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; }
@media (min-width: 660px) {
  .hero-strip { grid-template-columns: repeat(4, minmax(0, 1fr)); }
}
.hero-card {
  min-width: 0; position: relative; overflow: hidden; text-align: left;
  background: var(--surface-card);
  backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--bd); border-top: 1px solid var(--glass-edge); border-radius: 11px; padding: 8px 11px;
  box-shadow: var(--card-elev), var(--specular);
  display: flex; flex-direction: column; gap: 1px;
}
.hero-card.clickable { cursor: pointer; }
.hero-card.clickable:hover { border-color: var(--accent); }
.hero-lbl { display: inline-flex; align-items: center; gap: 4px; font-size: var(--text-meta); color: var(--fg2); font-weight: 500; }
.hero-val { font-size: var(--text-kpi); font-weight: 700; font-variant-numeric: tabular-nums; letter-spacing: -0.025em; line-height: 1.2; color: var(--fg); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hero-sub { font-size: var(--text-meta); color: var(--fg2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.zone-divider {
  display: flex; align-items: center; gap: 8px; margin: 4px 0 0;
  font-size: var(--text-meta); font-weight: 600; color: var(--fg3); letter-spacing: 0.02em;
}
.zone-divider::after { content: ""; flex: 1; height: 1px; background: var(--bd); }

/* Persistent Panes + 5-Blob Geotechnical Liquid Glass Mesh Aura */
.panes-stage { position: relative; flex: 1 1 auto; overflow: hidden; background-color: var(--surface-canvas); background-image: linear-gradient(var(--bg-grid) 1px, transparent 1px), linear-gradient(90deg, var(--bg-grid) 1px, transparent 1px); background-size: 28px 28px; isolation: isolate; }
.panes-stage::before {
  content: ""; position: absolute; inset: -10%; z-index: 0; pointer-events: none;
  background:
    radial-gradient(55% 45% at 8% 8%, var(--blob-1) 0%, transparent 66%),
    radial-gradient(50% 42% at 92% 10%, var(--blob-2) 0%, transparent 64%),
    radial-gradient(56% 48% at 78% 90%, var(--blob-3) 0%, transparent 66%),
    radial-gradient(48% 42% at 12% 92%, var(--blob-4) 0%, transparent 64%),
    radial-gradient(46% 40% at 50% 48%, var(--blob-5) 0%, transparent 68%);
  opacity: var(--blob-op); filter: blur(36px);
}
.tab-pane {
  position: absolute; inset: 0; z-index: 1; overflow-y: auto; overflow-x: hidden; padding: 9px 12px 18px;
  display: flex; flex-direction: column; gap: 8px;
  opacity: 0; transform: translate3d(0, 4px, 0); pointer-events: none; visibility: hidden;
  transition: opacity var(--dur-base) var(--ease-out), transform var(--dur-base) var(--ease-out), visibility 0s linear var(--dur-base);
}
.tab-pane.active {
  opacity: 1; transform: translate3d(0, 0, 0); pointer-events: auto; visibility: visible;
  transition: opacity var(--dur-base) var(--ease-out), transform var(--dur-base) var(--ease-out), visibility 0s linear 0s;
}
.tab-pane:not(.active) * { animation-play-state: paused !important; }

/* 12-Col Responsive Bento Grid */
.bento { display: grid; grid-template-columns: repeat(12, minmax(0, 1fr)); gap: 8px; }
.span-12, .span-7, .span-5, .span-4, .span-3 { grid-column: span 12; min-width: 0; }
@media (min-width: 660px) {
  .span-7 { grid-column: span 7; }
  .span-5 { grid-column: span 5; }
  .span-4 { grid-column: span 6; }
  .span-3 { grid-column: span 6; }
}
@media (min-width: 660px) and (max-width: 979px) {
  #pane-pulse .bento > .span-5 + .span-5 { grid-column: span 6; }
  #pane-pulse .bento > .span-3 + .span-4 { grid-column: span 12; }
}
@media (max-width: 440px) {
  .hero-card { padding: 7px 9px; gap: 2px; }
  .hero-val { font-size: var(--text-kpi); }
}
@media (min-width: 980px) {
  .span-4 { grid-column: span 4; }
  .span-3 { grid-column: span 3; }
}

.card {
  min-width: 0; max-width: 100%; overflow-x: clip; container-type: inline-size;
  background: var(--surface-card);
  backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--bd); border-top: 1px solid var(--glass-edge); border-radius: 12px; padding: 11px 13px;
  box-shadow: var(--card-elev), var(--specular);
}
.proc-name { overflow-wrap: anywhere; }
.proc-cell { display: inline-flex; align-items: baseline; gap: 6px; min-width: 0; max-width: 100%; }
.proc-cell .dot { margin-right: 0; align-self: center; }
.proc-label { min-width: 0; overflow-wrap: anywhere; }
@container (max-width: 420px) {
  .col-hide-sm { display: none; }
}
@container (max-width: 520px) {
  .col-hide-md { display: none; }
}
.parity-more-btn {
  width: 100%; margin-top: 6px; padding: 5px 8px; border-radius: 6px;
  border: 1px dashed var(--bd-strong); background: var(--surface-sub); color: var(--fg2);
  font: 500 var(--text-meta) var(--font); cursor: pointer; text-align: center;
}
.parity-more-btn:hover { border-color: var(--accent); color: var(--fg); background: var(--surface-card); }
.card.glass {
  background: var(--surface-card);
  border-color: var(--bd);
}
.sub-card {
  min-width: 0; background: var(--surface-sub);
  border: 1px solid color-mix(in srgb, var(--bd) 55%, transparent); border-radius: 8px; padding: 8px 12px;
}

.sec-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; min-width: 0; }
.sec-title {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: var(--text-heading); font-weight: 600; color: var(--fg); letter-spacing: -0.005em;
}
.sec-ic { width: 14px; height: 14px; flex-shrink: 0; color: var(--accent); opacity: 0.9; }
.inline-pills { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; min-width: 0; }
.pill {
  font: 500 var(--text-meta) var(--mono); padding: 2px 6px; border-radius: 4px; border: 1px solid var(--bd);
  max-width: 156px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.rsi-audit-strip .pill { max-width: none; }
.p-ok { color: var(--ok); border-color: color-mix(in srgb, var(--ok) 45%, transparent); background: color-mix(in srgb, var(--ok) 8%, transparent); }
.p-warn { color: var(--warn); border-color: color-mix(in srgb, var(--warn) 45%, transparent); background: color-mix(in srgb, var(--warn) 8%, transparent); }
.p-accent { color: var(--accent); border-color: color-mix(in srgb, var(--accent) 45%, transparent); background: color-mix(in srgb, var(--accent) 10%, transparent); }
.p-muted { color: var(--fg2); background: transparent; border-color: color-mix(in srgb, var(--bd) 48%, transparent); }

.st-pill { font: 500 var(--text-meta) var(--font); padding: 1px 6px; border-radius: 99px; border: 1px solid transparent; white-space: nowrap; }
.st-live { color: var(--ok); background: color-mix(in srgb, var(--ok) 14%, transparent); border-color: color-mix(in srgb, var(--ok) 40%, transparent); }
.st-ok { color: var(--ok); background: color-mix(in srgb, var(--ok) 8%, transparent); }
.st-info { color: var(--accent); background: color-mix(in srgb, var(--accent) 10%, transparent); }
.st-err { color: var(--err); background: color-mix(in srgb, var(--err) 14%, transparent); border-color: color-mix(in srgb, var(--err) 40%, transparent); }
.st-muted { color: var(--fg2); background: var(--bg3); }

/* SVG Charts, Budget Slot Matrix, GPU Bars & Donut */
.chart-wrap { display: flex; flex-direction: column; gap: 3px; width: 100%; }
.chart-grid-box { display: flex; align-items: stretch; gap: 6px; min-width: 0; }
.chart-ticks {
  display: flex; flex-direction: column; justify-content: space-between;
  padding: 2px 0; text-align: right; flex-shrink: 0; line-height: 1;
}
.chart-plot { position: relative; flex: 1; min-width: 0; height: 84px; }
.chart-svg { width: 100%; height: 84px; display: block; color: var(--fg); }
.chart-empty {
  position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
  pointer-events: none;
}
.chart-dot {
  position: absolute; width: 7px; height: 7px; border-radius: 50%;
  transform: translate(-50%, -50%); pointer-events: none;
}
.chart-dot-ram { width: 5px; height: 5px; }
.chart-footer { text-align: right; line-height: 1.2; }
.core-matrix { display: flex; flex-direction: column; gap: 7px; }
.core-group { display: flex; flex-direction: column; gap: 3px; }
.core-lbl { display: flex; justify-content: space-between; font-size: var(--text-meta); color: var(--fg2); }
.core-cells { display: grid; grid-template-columns: repeat(16, minmax(0, 1fr)); gap: 3px; }
.cell { height: 14px; border-radius: 3px; background: var(--bg3); border: 1px solid color-mix(in srgb, var(--bd) 65%, transparent); }
.cell.avail { background: color-mix(in srgb, var(--ok) 26%, var(--bg3)); border-color: color-mix(in srgb, var(--ok) 50%, transparent); }
.cell.yield { background: color-mix(in srgb, var(--warn) 36%, var(--bg3)); border-color: color-mix(in srgb, var(--warn) 60%, transparent); }
.core-legend { display: flex; gap: 10px; flex-wrap: wrap; padding-top: 2px; }
.lg-dot { display: inline-block; width: 7px; height: 7px; border-radius: 2px; margin-right: 4px; vertical-align: middle; background: var(--bg3); }
.lg-dot.avail { background: color-mix(in srgb, var(--ok) 55%, var(--bg3)); }
.lg-dot.yield { background: color-mix(in srgb, var(--warn) 65%, var(--bg3)); }

.stack-bar { height: 8px; background: var(--bg3); border-radius: 4px; overflow: hidden; display: flex; gap: 1px; }
.stack-bar-gpu { position: relative; height: 8px; background: var(--bg3); border-radius: 4px; overflow: hidden; }
.bar-gpu { position: absolute; inset: 0; transform-origin: left center; transition: transform var(--dur-slow) var(--ease-out); }
.bar-track { position: relative; height: 4px; background: var(--bg3); border-radius: 3px; overflow: hidden; }
.bar-fill-gpu { position: absolute; inset: 0; border-radius: 3px; transform-origin: left center; transition: transform var(--dur-slow) var(--ease-out); }
.bg-ok { background: var(--ok); }
.bg-warn { background: var(--warn); }

.legend-grid { display: flex; flex-wrap: wrap; gap: 7px 11px; margin-top: 7px; }
.disk-card { display: flex; align-items: center; gap: 10px; }
.donut-svg { width: 62px; height: 62px; flex-shrink: 0; color: var(--fg); }
.donut-arc { transition: stroke-dashoffset var(--dur-slow) var(--ease-out); }
.disk-meta { min-width: 0; flex: 1; }

/* Locally Scrollable Tables */
.tbl-scroll { overflow-x: auto; max-width: 100%; }
.tbl { width: 100%; border-collapse: collapse; font-size: var(--text-body); font-variant-numeric: tabular-nums; }
.tbl th { text-align: left; font-weight: 500; color: var(--fg2); font-size: var(--text-meta); padding: 4px 6px; border-bottom: 1px solid var(--bd); white-space: nowrap; }
.tbl th.r, .tbl td.r { text-align: right; white-space: nowrap; }
.tbl td { padding: 5px 6px; border-bottom: 1px solid color-mix(in srgb, var(--bd) 48%, transparent); vertical-align: middle; }
.tbl tr:last-child td { border-bottom: none; }
.tbl.kv td:first-child { width: 38%; overflow-wrap: anywhere; }
.tbl.kv td:last-child { overflow-wrap: anywhere; word-break: break-word; }
.parity-case-cell { font-family: var(--font); font-weight: 500; max-width: 150px; }
@container (min-width: 680px) {
  .parity-case-cell { max-width: 340px; }
}

/* Cases Master-Detail (strict minmax(0,1fr) prevents 360px/wide overflow!) */
.cases-layout { display: flex; flex-direction: column; gap: 9px; min-width: 0; }
@media (min-width: 820px) {
  .cases-layout { display: grid; grid-template-columns: 265px minmax(0, 1fr); align-items: start; }
  .cases-layout.list-collapsed { grid-template-columns: minmax(0, 1fr); }
  .case-list { position: sticky; top: 0; max-height: calc(100dvh - 112px); overflow-y: auto; }
  .cases-layout.list-collapsed .case-list { position: static; max-height: none; }
  .log-box { max-height: min(56dvh, 520px); }
}
.case-list {
  min-width: 0; background: var(--surface-card); border: 1px solid var(--bd); border-radius: 8px; overflow: hidden;
  box-shadow: var(--card-elev);
}
.list-head-btn {
  width: 100%; border: none; border-bottom: 1px solid var(--bd); background: var(--surface-sub); color: var(--fg2);
  display: flex; justify-content: space-between; align-items: center; min-height: 36px; padding: 8px 12px; font: 600 var(--text-meta) var(--font); cursor: pointer;
}
.list-head-btn strong { color: var(--fg); }
.case-rows { max-height: 160px; overflow-y: auto; }
@media (min-width: 820px) {
  .case-rows { max-height: 480px; }
}
.case-list.collapsed .case-rows, .case-list.collapsed .v2-jobs-box { display: none; }
.case-list.collapsed .list-head-btn { border-bottom: none; }
.case-row {
  position: relative; width: 100%; border: none; border-bottom: 1px solid color-mix(in srgb, var(--bd) 46%, transparent);
  background: transparent; color: var(--fg); padding: 7px 12px; height: 36px;
  display: flex; align-items: center; justify-content: space-between; gap: 6px; cursor: pointer; text-align: left; font: var(--text-body) var(--font);
}
.case-row:last-child { border-bottom: none; }
.case-row:hover { background: color-mix(in srgb, var(--bg3) 65%, transparent); }
.case-row.active { background: color-mix(in srgb, var(--accent) 13%, var(--bg3)); font-weight: 600; }
.case-row.active::before {
  content: ""; position: absolute; left: 0; top: 6px; bottom: 6px; width: 3px; border-radius: 0 3px 3px 0; background: var(--accent);
}
.case-name { display: block; flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.case-meta { display: inline-flex; align-items: center; gap: 5px; flex-shrink: 0; }

/* 5-Stage Compat & 7-Module Asset-Lineage Pipeline */
.pipeline { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 4px; }
@media (max-width: 440px) {
  .pipeline { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
.lineage-wrap { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.lineage-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 4px 8px; min-width: 0; }
.lineage-grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px; min-width: 0; }
@container (max-width: 680px) {
  .lineage-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
}
@container (max-width: 380px) {
  .lineage-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.pipe-step {
  display: flex; align-items: center; justify-content: center; gap: 4px; padding: 4px 5px; border-radius: 6px;
  border: 1px solid var(--bd); background: var(--surface-sub); color: var(--fg2); font-size: var(--text-meta);
  white-space: nowrap; overflow: hidden; min-width: 0; text-align: left; cursor: pointer;
}
.pipe-step.selected { border-color: var(--fg); }
.pipe-lbl-col { display: flex; flex-direction: column; min-width: 0; line-height: 1.15; }
.pipe-lbl { overflow: hidden; text-overflow: ellipsis; font-weight: 600; }
.pipe-sub { font-size: 10px; opacity: 0.82; overflow: hidden; text-overflow: ellipsis; }
.pipe-step.done { color: var(--ok); border-color: color-mix(in srgb, var(--ok) 42%, transparent); background: color-mix(in srgb, var(--ok) 8%, transparent); }
.pipe-step.active { color: var(--accent); border-color: color-mix(in srgb, var(--accent) 55%, transparent); background: color-mix(in srgb, var(--accent) 12%, transparent); }
.pipe-step.stale { color: var(--warn); border-style: dashed; border-color: color-mix(in srgb, var(--warn) 55%, transparent); background: color-mix(in srgb, var(--warn) 8%, transparent); }
.pipe-step.rework { color: var(--err); border-color: color-mix(in srgb, var(--err) 52%, transparent); background: color-mix(in srgb, var(--err) 10%, transparent); }
.pipe-step.idle { color: var(--fg3); }
.pipe-num { font: 700 var(--text-meta) var(--mono); width: 15px; height: 15px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; background: color-mix(in srgb, currentColor 16%, transparent); flex-shrink: 0; }
.lineage-rework-banner {
  display: flex; align-items: center; flex-wrap: wrap; gap: 6px; padding: 5px 8px; border-radius: 6px;
  background: color-mix(in srgb, var(--warn) 10%, var(--bg)); border: 1px solid color-mix(in srgb, var(--warn) 36%, transparent);
  color: var(--fg); overflow-wrap: anywhere;
}
.lineage-detail-box {
  display: flex; flex-direction: column; gap: 3px; padding: 6px 8px; border-radius: 6px;
  background: var(--bg2); border: 1px solid var(--bd); overflow-wrap: anywhere;
}
.lineage-loops {
  display: flex; align-items: center; flex-wrap: wrap; gap: 4px 6px; min-width: 0;
}
.promo-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; min-width: 0; }
.promo-row {
  display: flex; flex-direction: column; gap: 3px; padding: 6px 8px; border-radius: 7px;
  background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 70%, transparent); min-width: 0; max-width: 100%; overflow: hidden; overflow-wrap: anywhere;
}
.promo-row .pill { max-width: min(100%, 156px); }
.diff-split { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; min-width: 0; }
.diff-col {
  display: flex; flex-direction: column; gap: 3px; padding: 7px 9px; border-radius: 7px;
  background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 70%, transparent); min-width: 0; overflow-wrap: anywhere;
}
@container (max-width: 640px) {
  .promo-grid, .diff-split { grid-template-columns: 1fr; }
}
.roadmap-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; min-width: 0;
}
.roadmap-item { display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.roadmap-item-cap { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.roadmap-item-title { font-size: var(--text-meta); font-weight: 600; color: var(--fg); }
.roadmap-thumb-btn {
  display: block; width: 100%; padding: 0; border: 1px solid var(--bd); border-radius: 7px;
  overflow: hidden; background: var(--surface-sub); cursor: pointer;
  transition: border-color var(--dur-fast) var(--ease-out);
}
.roadmap-thumb-btn:hover { border-color: var(--accent); }
.roadmap-thumb-btn .plot-thumb { aspect-ratio: 4 / 3; width: 100%; }
@container (max-width: 340px) {
  .roadmap-grid { grid-template-columns: 1fr; }
}

.detail-card { display: flex; flex-direction: column; gap: 9px; min-width: 0; }
.sub-pane-body { display: flex; flex-direction: column; gap: 9px; min-width: 0; }
.sub-pane-body.fade-in { animation: paneFade var(--dur-base) var(--ease-out); }
@keyframes paneFade { from { opacity: 0; transform: translate3d(0, 3px, 0); } to { opacity: 1; transform: translate3d(0, 0, 0); } }
.case-title { font-size: var(--text-heading); font-weight: 600; line-height: 1.38; overflow-wrap: anywhere; }
.badge-err { color: var(--err); font-weight: 700; }

.phy-kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(118px, 1fr)); gap: 9px; }
.mini-kpi {
  background: var(--surface-sub);
  border: 1px solid color-mix(in srgb, var(--bd) 65%, transparent); border-radius: 6px; padding: 8px 10px; min-width: 0;
}
.mini-val { font-size: var(--text-kpi); font-weight: 700; font-variant-numeric: tabular-nums; letter-spacing: -0.025em; line-height: 1.22; margin-top: 3px; }
.unit { font-size: var(--text-meta); font-weight: 500; color: var(--fg2); }
.two-col { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 8px; }
.err-bar-wrap { display: inline-block; width: 40px; height: 5px; background: var(--bg3); border-radius: 3px; vertical-align: middle; margin-right: 5px; overflow: hidden; }
.err-bar { display: block; height: 100%; border-radius: 3px; }

.log-box {
  position: relative; contain: content;
  background: var(--surface-sub); border: 1px solid var(--bd); border-radius: 6px;
  padding: 7px 9px; font-size: var(--text-meta); line-height: 1.48; max-height: 340px; overflow: auto; white-space: pre-wrap; word-break: break-word;
}
.log-ln { display: flex; gap: 8px; }
.ln-no { color: var(--fg2); opacity: 0.72; min-width: 28px; text-align: right; user-select: none; flex-shrink: 0; }
.log-err { color: var(--err); background: color-mix(in srgb, var(--err) 11%, transparent); border-radius: 3px; }

/* Plots & GPU-only Opacity Skeleton + Compare Tile */
.plot-strip { display: grid; grid-template-columns: repeat(auto-fill, minmax(126px, 1fr)); gap: 7px; }
.plot-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 8px; }
.plot-tile { position: relative; min-width: 0; border-radius: 7px; border: 1px solid var(--bd); background: var(--bg2); overflow: hidden; display: flex; flex-direction: column; }
.plot-tile:hover { border-color: var(--accent); }
.plot-tile.plot-match { border-color: var(--accent); box-shadow: 0 0 0 1px color-mix(in srgb, var(--accent) 45%, transparent); }
.plot-tile.plot-pinned { border-color: var(--ok); }
.plot-card {
  width: 100%; text-align: left; padding: 0; color: var(--fg); font: inherit;
  border: none; border-radius: 0; overflow: hidden; background: transparent; cursor: pointer; display: block; flex: 1 1 auto;
}
.plot-thumb { height: 112px; position: relative; background: var(--bg3); overflow: hidden; display: flex; align-items: center; justify-content: center; }
.plot-thumb.sm { height: 88px; }
.roadmap-thumb-btn .plot-thumb, .theory-thumb-btn .plot-thumb { height: auto; aspect-ratio: 4 / 3; width: 100%; background: var(--bg2); }
.roadmap-thumb-btn .thumb-img, .theory-thumb-btn .thumb-img { object-fit: contain; }
.plot-role-tag {
  position: absolute; top: 4px; left: 4px; font: 600 var(--text-meta) var(--font); padding: 1px 5px; border-radius: 4px;
  background: var(--accent); color: var(--accent-fg); pointer-events: none;
}
.plot-foot {
  display: flex; align-items: center; justify-content: space-between; gap: 4px;
  padding: 2px 6px; border-top: 1px solid color-mix(in srgb, var(--bd) 55%, transparent); background: var(--surface-sub);
}
.plot-pin-btn {
  border: 1px solid var(--bd); background: var(--bg2);
  color: var(--fg); min-height: 32px; padding: 2px 8px; border-radius: 5px; font: 500 var(--text-meta) var(--font); cursor: pointer; flex-shrink: 0;
}
.plot-pin-btn:hover { border-color: var(--accent); color: var(--accent); }
.plot-pin-btn.cmp-ready { border-color: var(--ok); color: var(--ok); }
.pair-strip { display: flex; flex-direction: column; gap: 5px; }
.pair-btn {
  width: 100%; border: 1px solid var(--bd); background: var(--bg2); color: var(--fg); border-radius: 6px;
  min-height: 34px; padding: 6px 9px; display: flex; align-items: center; justify-content: space-between; gap: 6px; cursor: pointer; text-align: left; min-width: 0;
}
.pair-btn:hover { border-color: var(--accent); background: var(--bg3); }
.bullet-cell { display: inline-flex; align-items: center; gap: 6px; justify-content: flex-end; }
.bullet-svg { width: 78px; height: 14px; flex-shrink: 0; color: var(--fg); }
.spark-svg { width: 64px; height: 18px; flex-shrink: 0; }
.group-row.brushed { background: color-mix(in srgb, var(--accent) 14%, transparent); }
.tbl-link-btn { border: none; background: transparent; color: inherit; font: inherit; min-height: 28px; padding: 3px 2px; cursor: pointer; text-align: left; display: inline-flex; align-items: center; }
.tbl-link-btn:hover { color: var(--accent); }
.sm-cracks { display: flex; flex-direction: column; gap: 4px; margin-top: 7px; padding-top: 6px; border-top: 1px dashed var(--bd); }
.sm-row {
  width: 100%; border: 1px solid transparent; background: transparent; color: var(--fg);
  border-radius: 5px; min-height: 30px; padding: 4px 6px; display: grid; grid-template-columns: 64px minmax(0, 1fr) 44px; align-items: center; gap: 6px; cursor: pointer; text-align: left;
}
.sm-row:hover { background: var(--bg3); }
.sm-row.active { border-color: var(--accent); background: color-mix(in srgb, var(--accent) 12%, transparent); }
.sm-bar { height: 5px; }
.qs-pills { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 7px; padding-top: 6px; border-top: 1px dashed var(--bd); }
.thumb-img { width: 100%; height: 100%; object-fit: cover; display: block; opacity: 0; transform: scale(1.015); transition: opacity var(--dur-base) var(--ease-out), transform var(--dur-base) var(--ease-out); }
.thumb-img.loaded { opacity: 1; transform: scale(1); }
.thumb-err { font-size: var(--text-meta); color: var(--warn); padding: 6px; text-align: center; }
.plot-cap { padding: 5px 7px; display: flex; justify-content: space-between; gap: 4px; font-size: var(--text-meta); }
.plot-fn { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }

.skel { border-radius: 5px; background: var(--bg3); animation: skelPulse 1.3s ease-in-out infinite; will-change: opacity; }
.skel-h { height: 14px; width: 42%; margin-bottom: 8px; }
.skel-line { height: 12px; width: 85%; margin-bottom: 6px; }
.skel-chart { height: 84px; width: 100%; }
.skel-fill { width: 100%; height: 100%; border-radius: 0; }
@keyframes skelPulse { 0%, 100% { opacity: 0.48; } 50% { opacity: 0.88; } }

/* Parity Matrix & Evolution Radar */
.parity-kpis { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 9px; }
@media (max-width: 440px) {
  .parity-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .parity-kpis > :last-child { grid-column: 1 / -1; }
}
#pane-parity .bento { align-items: start; }
.sort-th { cursor: pointer; user-select: none; }
.sort-th:hover { color: var(--fg); }
.click-row { cursor: pointer; transition: background-color var(--dur-fast) var(--ease-out); }
.click-row:hover { background: color-mix(in srgb, var(--accent) 8%, var(--bg3)); }
.trig-bars { display: flex; flex-direction: column; gap: 6px; }
.trig-row { display: flex; align-items: center; gap: 8px; }
.trig-row > span:first-child { width: 125px; flex-shrink: 0; }
.inc-list { display: flex; flex-direction: column; gap: 6px; }
.inc-row { background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 48%, transparent); border-radius: 8px; padding: 8px 12px; display: flex; flex-direction: column; gap: 4px; }
.inc-meta-actions { justify-content: flex-end; }
@media (hover: hover) {
  .inc-row .inc-meta-actions button { opacity: 0.32; transition: opacity var(--dur-fast) var(--ease-out); }
  .inc-row:hover .inc-meta-actions button, .inc-row:focus-within .inc-meta-actions button { opacity: 1; }
}
.inc-trig-txt { max-width: 150px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cfc-row { border-left: 3px solid var(--ok); }

/* Apple Spotlight-style FTS5 Search + quick query chips */
.search-row { display: flex; gap: 7px; margin-bottom: 9px; min-width: 0; }
.input-wrap { position: relative; flex: 1; min-width: 0; display: flex; align-items: center; }
.search-ic { position: absolute; left: 10px; width: 14px; height: 14px; color: var(--fg2); pointer-events: none; }
#fts-input {
  width: 100%; min-width: 0; height: 38px; padding: 0 36px 0 32px; border-radius: 10px; border: 1px solid var(--bd);
  background: var(--surface-card); color: var(--fg); font: var(--text-body) var(--font);
  transition: border-color var(--dur-fast) var(--ease-out);
}
.input-clear {
  position: absolute; right: 5px; border: none; background: var(--bg3); color: var(--fg2);
  width: 28px; height: 28px; border-radius: 50%; font: 600 var(--text-meta)/1 var(--font); cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center;
}
.input-clear[hidden] { display: none; }
.input-clear:hover { color: var(--fg); }
#fts-input:focus { border-color: var(--accent); box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 16%, transparent); }
.fts-quick-row { display: flex; flex-wrap: wrap; justify-content: center; gap: 6px; margin-top: 10px; }
.fts-starter-bar {
  display: flex; align-items: center; flex-wrap: wrap; gap: 6px; padding: 6px 10px;
  border-radius: 8px; border: 1px solid var(--bd); background: var(--surface-card);
}
.fts-starter-bar .fts-quick-row { margin-top: 0; justify-content: flex-start; }
.pool-item-summary { line-height: 1.45; overflow-wrap: anywhere; white-space: normal; }
.filter-row { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.chip { border: 1px solid var(--bd); background: transparent; color: var(--fg2); min-height: 30px; padding: 4px 10px; border-radius: 7px; font: 500 var(--text-meta) var(--font); cursor: pointer; display: inline-flex; align-items: center; }
.chip.active { background: color-mix(in srgb, var(--accent) 16%, var(--bg3)); color: var(--fg); border-color: var(--accent); }
.fts-list { display: flex; flex-direction: column; gap: 7px; }
.fts-item { display: flex; flex-direction: column; gap: 4px; padding: 10px 12px; }
.fts-title { font-weight: 600; font-size: var(--text-body); overflow-wrap: anywhere; }

.btn-primary { border: 1px solid var(--accent); background: color-mix(in srgb, var(--accent) 20%, transparent); color: var(--fg); min-height: 36px; padding: 0 14px; border-radius: 10px; font: 600 var(--text-body) var(--font); cursor: pointer; flex-shrink: 0; }
#fts-submit.is-busy { opacity: 0.78; cursor: progress; }
.btn-action { border: 1px solid color-mix(in srgb, var(--accent) 55%, transparent); background: color-mix(in srgb, var(--accent) 14%, transparent); color: var(--fg); min-height: 30px; padding: 4px 10px; border-radius: 6px; font: 500 var(--text-meta) var(--font); cursor: pointer; white-space: nowrap; display: inline-flex; align-items: center; }
.btn-action:hover, .btn-primary:hover { filter: brightness(1.12); }
.btn-ghost-xs { border: 1px solid var(--bd); background: transparent; color: var(--fg2); min-height: 30px; padding: 4px 9px; border-radius: 6px; font: 500 var(--text-meta) var(--font); cursor: pointer; white-space: nowrap; display: inline-flex; align-items: center; }
.btn-ghost-xs:hover { color: var(--fg); background: var(--bg3); }
.btn-ghost-xs.active { border-color: var(--accent); color: var(--accent); background: color-mix(in srgb, var(--accent) 12%, transparent); }
#btn-zoom-reset.zoom-dirty { border-color: var(--warn); color: var(--warn); background: color-mix(in srgb, var(--warn) 12%, transparent); }

/* Native Modal <dialog> Lightbox (unified --ease-out + --dur-base) */
dialog#lightbox {
  margin: auto; border: none; padding: 0; background: transparent; color: var(--fg);
  max-width: 98vw; max-height: 96dvh; overflow: visible;
  opacity: 0; transform: scale(0.96) translate3d(0, 6px, 0);
  transition: opacity var(--dur-base) var(--ease-out), transform var(--dur-base) var(--ease-out);
}
dialog#lightbox::backdrop {
  background: rgba(0,0,0,0.72);
  opacity: 0; transition: opacity var(--dur-base) var(--ease-out);
}
dialog#lightbox.open { opacity: 1; transform: scale(1) translate3d(0, 0, 0); }
dialog#lightbox.open::backdrop { opacity: 1; }
.lb-box {
  background: var(--bg2); border: 1px solid var(--bd-strong); border-radius: 10px;
  padding: 10px 12px; width: min(1160px, 98vw); max-width: 98vw; max-height: 95dvh; overflow-y: auto; display: flex; flex-direction: column; min-width: 0;
  box-shadow: 0 18px 48px rgba(0,0,0,0.42); container-type: inline-size;
}
.lb-box.lb-single {
  width: 98vw; height: 95dvh; max-width: 98vw; max-height: 95dvh; padding: 8px 10px; overflow: hidden;
}
.lb-compare { width: min(1180px, 98vw); }
.lb-head { margin-bottom: 5px; flex: 0 0 auto; gap: 6px; }
.lb-actions { justify-content: flex-end; }
.cmp-toolbar { margin-bottom: 6px; padding-bottom: 6px; border-bottom: 1px solid var(--bd); gap: 6px; flex: 0 0 auto; }
.cmp-mode-group { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.cmp-util-group { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; max-width: 100%; }
.cmp-btn-group {
  display: inline-flex; align-items: center; gap: 2px; padding: 2px;
  border-radius: 6px; border: 1px solid var(--bd); background: var(--surface-sub);
}
.cmp-btn-group .btn-ghost-xs { border-color: transparent; }
.cmp-note {
  margin-bottom: 6px; padding: 5px 9px; border-radius: 7px; color: var(--warn);
  background: color-mix(in srgb, var(--warn) 10%, var(--bg)); border: 1px solid color-mix(in srgb, var(--warn) 32%, transparent);
}
.cmp-side { display: grid; grid-template-columns: minmax(0, 1fr); gap: 9px; width: 100%; }
@container (min-width: 560px) {
  .cmp-side { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@container (max-width: 559px) {
  .cmp-side .cmp-pane img { max-height: 36dvh; }
  .lb-img-wrap:has(.cmp-side) { align-items: flex-start; }
}
.cmp-pane { min-width: 0; display: flex; flex-direction: column; gap: 5px; background: var(--surface-sub); border: 1px solid var(--bd); border-radius: 10px; padding: 7px; overflow: hidden; }
.cmp-viewport { position: relative; width: 100%; padding: 6px 14px; overflow: hidden; border-radius: 6px; touch-action: none; overscroll-behavior: contain; display: flex; align-items: center; justify-content: center; cursor: zoom-in; }
.cmp-viewport.cmp-bg-light { background: #f8fafc; }
.cmp-viewport.cmp-bg-gray { background: #7c828c; }
.cmp-viewport.zoomed { cursor: grab; }
.cmp-viewport.zoomed:active { cursor: grabbing; }
.cmp-zoom-layer { transform-origin: center center; width: 100%; display: flex; justify-content: center; }
.cmp-pane img { width: 100%; max-height: 58dvh; object-fit: contain; border-radius: 5px; user-select: none; -webkit-user-drag: none; }
.cmp-blink { cursor: pointer; width: 100%; }
.cmp-blink .cmp-viewport { min-height: 200px; flex: 1; }
.cmp-badge {
  padding: 4px 9px; border-radius: 6px; width: 100%;
  background: var(--bg2);
  border: 1px solid var(--bd); color: var(--fg); overflow-wrap: anywhere;
}
.cmp-badge-a { border-left: 3px solid var(--accent); }
.cmp-badge-b { border-left: 3px solid var(--ok); }
.cmp-blink img { width: 100%; max-height: 54dvh; object-fit: contain; border-radius: 6px; user-select: none; -webkit-user-drag: none; }
.cmp-overlay { position: relative; display: inline-block; max-width: 100%; overflow: visible; border-radius: 8px; touch-action: none; user-select: none; }
.cmp-overlay .cmp-base { display: block; max-width: 100%; max-height: 60dvh; object-fit: contain; border-radius: 8px; user-select: none; -webkit-user-drag: none; }
.cmp-overlay .cmp-top { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; border-radius: 8px; pointer-events: none; user-select: none; }
.cmp-divider { position: absolute; inset: 0; pointer-events: none; border-right: 2px solid var(--accent); will-change: transform; z-index: 3; }
.cmp-swipe-knob {
  position: absolute; top: 50%; right: -12px; width: 24px; height: 42px; margin-top: -21px; transform-origin: center center;
  border-radius: 99px; background: var(--accent); color: var(--accent-fg); font: 700 var(--text-meta)/42px var(--mono); text-align: center;
  box-shadow: 0 2px 10px rgba(0,0,0,0.42); pointer-events: auto; cursor: ew-resize; touch-action: none;
}
.cmp-diff .cmp-diff-top { mix-blend-mode: difference; }
.cmp-slider-lbl { display: inline-flex; align-items: center; gap: 6px; color: var(--fg2); flex-wrap: wrap; min-width: 0; max-width: 100%; }
.cmp-slider-lbl input[type="range"] { min-width: 90px; max-width: 160px; flex: 1 1 100px; }
.cmp-filmstrip {
  display: flex; gap: 6px; overflow-x: auto; padding: 7px 2px 2px; margin-top: 7px;
  border-top: 1px solid var(--bd); flex: 0 0 auto; scrollbar-width: thin;
}
.film-item {
  flex: 0 0 auto; height: 44px; min-width: 68px; max-width: 120px; padding: 3px 6px;
  border-radius: 7px; border: 1px solid var(--bd); background: var(--bg); color: var(--fg2);
  display: inline-flex; align-items: center; gap: 5px; cursor: pointer; font: 500 var(--text-meta) var(--mono); overflow: hidden;
}
.film-item:hover { border-color: var(--accent); color: var(--fg); }
.film-item.active { border-color: var(--accent); background: color-mix(in srgb, var(--accent) 14%, var(--bg)); color: var(--fg); }
.film-item img { width: 38px; height: 34px; object-fit: cover; border-radius: 4px; flex-shrink: 0; }
@container (max-width: 480px) {
  .lb-head { margin-bottom: 4px; gap: 4px; }
  .lb-fn { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
  .cmp-toolbar { margin-bottom: 4px; padding-bottom: 4px; gap: 4px; }
  .cmp-mode-group { flex-wrap: nowrap; overflow-x: auto; max-width: 100%; scrollbar-width: none; padding-bottom: 1px; }
  .cmp-mode-group .chip { flex: 0 0 auto; white-space: nowrap; padding: 3px 8px; }
  .cmp-util-group { gap: 4px; }
  #btn-cmp-blink { height: 28px; padding: 0 9px; font-size: var(--text-meta); }
  .cmp-blink .cmp-viewport { min-height: 170px; }
  .lb-path { font-size: var(--text-meta); margin-top: 4px; }
  .film-item { height: 34px; min-width: 54px; padding: 2px 5px; }
  .film-item img { width: 26px; height: 24px; }
}
@media (max-width: 480px) {
  .lb-box { padding: 8px 9px; border-radius: 12px; }
}
.lb-fn { font-weight: 600; overflow-wrap: anywhere; min-width: 0; }
.lb-path { margin-top: 5px; overflow-wrap: anywhere; flex: 0 0 auto; }
.lb-single .lb-path { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 4px; }
.lb-img-wrap { overflow: auto; flex: 1; display: flex; justify-content: center; align-items: safe center; min-height: 160px; }
.lb-img-wrap img { max-width: 100%; max-height: 68dvh; object-fit: contain; border-radius: 7px; user-select: none; -webkit-user-drag: none; pointer-events: none; }
.lb-single .lb-img-wrap { flex: 1 1 auto; min-height: 0; overflow: hidden; width: 100%; align-items: stretch; justify-content: stretch; }
.lb-single .cmp-viewport { width: 100%; height: 100%; padding: 4px; container-type: size; }
.lb-single .cmp-zoom-layer { width: 100%; height: 100%; align-items: center; justify-content: center; }
.lb-single .lb-img-frame {
  position: relative;
  width: min(100cqw, calc(100cqh * var(--img-w, 16) / var(--img-h, 9)));
  height: min(100cqh, calc(100cqw * var(--img-h, 9) / var(--img-w, 16)));
  flex: 0 0 auto;
}
.lb-single .lb-img-wrap img { width: 100%; height: 100%; max-width: 100%; max-height: 100%; object-fit: contain; border-radius: 6px; user-select: none; -webkit-user-drag: none; pointer-events: none; }
.lb-single .lb-img-frame > .lb-base-img { display: block; width: 100%; height: 100%; object-fit: fill; border-radius: 6px; }
.lb-single .lb-img-frame > .lb-roi-tile { position: absolute; display: block; object-fit: fill; border-radius: 0; }
.lb-single .lb-img-frame > .lb-roi-tile[hidden] { display: none; }

.empty-soft { padding: 20px 12px; text-align: center; color: var(--fg2); font-size: var(--text-body); }

/* Pulse 1-line clickable MCP link strip */
.pulse-link-strip {
  width: 100%; min-height: 36px; margin-top: 0; padding: 6px 10px; border-radius: 8px;
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  background: var(--surface-card);
  border: 1px solid var(--bd); color: var(--fg); cursor: pointer; text-align: left;
  box-shadow: var(--card-elev);
  transition: border-color var(--dur-fast) var(--ease-out), background-color var(--dur-fast) var(--ease-out);
}
.pulse-link-strip:hover { border-color: var(--accent); background: color-mix(in srgb, var(--accent) 8%, var(--bg2)); }
.pulse-link-strip.tone-warn { border-color: color-mix(in srgb, var(--warn) 42%, var(--bd)); }
.pulse-link-strip.tone-fault { border-color: color-mix(in srgb, var(--err) 48%, var(--bd)); }
.pls-left { display: inline-flex; align-items: center; gap: 7px; min-width: 0; flex: 1; }
.pls-cta { color: var(--accent); font-weight: 600; flex-shrink: 0; }

/* Resting-state first-screen Asset Growth & Whitebox Summary Card */
.resting-summary-card {
  padding: 8px 10px; display: flex; flex-direction: column; gap: 6px; min-width: 0;
  border-left: 3px solid var(--ok);
}
.rsc-row {
  display: flex; align-items: center; justify-content: space-between; gap: 6px 8px;
  flex-wrap: wrap; min-width: 0;
}
.rsc-pills { flex-wrap: wrap; min-width: 0; }
.rsc-wb {
  display: inline-flex; align-items: center; gap: 5px; flex-wrap: wrap;
  min-width: 0; flex: 1 1 180px;
}
.rsc-actions { display: inline-flex; align-items: center; gap: 5px; flex-shrink: 0; margin-left: auto; }
@media (max-width: 420px) {
  .resting-summary-card { padding: 7px 8px; gap: 5px; }
  .resting-summary-card .pls-left { flex: 1 1 100%; }
  .rsc-wb-detail, .rsc-delta { display: none; }
}

/* Tab 5: Live MCP Link Topology (Container-Responsive Wide SVG / Narrow Vertical Pipeline) */
.topo-shell { display: flex; flex-direction: column; gap: 10px; container-type: inline-size; }
.topo-shell.topo-stale .topo-node.tone-ok { opacity: 0.72; }
.topo-summary {
  display: flex; align-items: center; justify-content: space-between; gap: 8px 12px; flex-wrap: wrap;
  border-left: 3px solid var(--ok);
}
.topo-summary.tone-warn { border-left-color: var(--warn); }
.topo-summary.tone-fault { border-left-color: var(--err); }
.topo-sum-left { display: flex; align-items: center; gap: 9px; min-width: 0; flex: 1 1 220px; }
.topo-sum-txt { min-width: 0; flex: 1; }
.topo-sum-title { font-weight: 600; font-size: var(--text-heading); color: var(--fg); }
.topo-sum-sub { color: var(--fg2); overflow-wrap: anywhere; }
.topo-sum-right { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; flex-shrink: 0; }

.topo-vpipe {
  display: flex; align-items: center; gap: 8px; padding: 1px 6px;
  transition: opacity var(--dur-fast) var(--ease-out);
}
.topo-vpipe-svg { width: 42px; height: 36px; flex-shrink: 0; overflow: visible; }
.topo-vpipe-txt { display: flex; flex-direction: column; gap: 1px; font-size: var(--text-meta); min-width: 0; }
.topo-vpipe-in { color: var(--accent); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.topo-vpipe-out { color: var(--ok); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.topo-vpipe-out.tone-warn { color: var(--warn); }
.topo-vpipe-out.tone-fault { color: var(--err); }
.topo-vpipe-out.tone-standby, .topo-vpipe-out.tone-unreachable { color: var(--fg3); }

@keyframes topoFlowFwd { from { stroke-dashoffset: 24; } to { stroke-dashoffset: 0; } }
@keyframes topoFlowRev { from { stroke-dashoffset: 0; } to { stroke-dashoffset: 24; } }
.topo-flow-fwd { animation: topoFlowFwd 1.35s linear infinite; }
.topo-flow-down { animation: topoFlowFwd 1.25s linear infinite; }
.topo-flow-up { animation: topoFlowRev 1.25s linear infinite; }
.topo-dim { opacity: 0.28; }

.topo-step {
  display: inline-flex; align-items: center; justify-content: center; min-width: 18px; padding: 0 4px;
  border-radius: 5px; font-size: var(--text-meta); font-weight: 700;
  background: var(--navy); color: #fff; flex-shrink: 0;
}
.topo-io {
  display: flex; flex-wrap: wrap; gap: 4px 7px; font-size: var(--text-meta); margin-top: 1px;
  padding: 2px 5px; border-radius: 6px; background: color-mix(in srgb, var(--bg2) 72%, transparent);
}
.topo-io-in { color: var(--accent); }
.topo-io-out { color: var(--ok); }
.topo-node.tone-fault .topo-io-out { color: var(--err); }
.topo-node.tone-unreachable .topo-io-in, .topo-node.tone-unreachable .topo-io-out { color: var(--fg3); }

/* Tab 2 v2_jobs WAL ledger strip, locked-log banner & Tab 3 RSI effectiveness strip */
/* Multi-group Human-Readable Live Progress Board */
.live-groups-board { border-left: 3px solid var(--ok); }
.lg-grid { display: flex; flex-direction: column; gap: 7px; }
.lg-card {
  padding: 8px 10px; border-radius: 8px; background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 70%, transparent);
  display: flex; flex-direction: column; gap: 5px; min-width: 0;
}
.lg-card.tone-ok { border-color: color-mix(in srgb, var(--ok) 36%, var(--bd)); }
.lg-card.tone-fault { border-color: color-mix(in srgb, var(--err) 48%, var(--bd)); }
.lg-steps { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 4px; }
@container (max-width: 340px) {
  .lg-steps { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
.lg-step {
  text-align: center; padding: 2px 3px; border-radius: 6px; font: 500 var(--text-meta) var(--font);
  background: var(--bg2); border: 1px solid var(--bd); color: var(--fg3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.lg-step.done { color: var(--ok); background: color-mix(in srgb, var(--ok) 12%, var(--bg2)); border-color: color-mix(in srgb, var(--ok) 35%, transparent); }
.lg-step.curr { color: var(--accent); font-weight: 600; background: color-mix(in srgb, var(--accent) 13%, var(--bg2)); border-color: color-mix(in srgb, var(--accent) 44%, transparent); }
.lg-action { font-size: var(--text-body); font-weight: 600; color: var(--fg); }

.locked-log-banner {
  display: flex; align-items: center; gap: 7px; padding: 6px 9px; margin-bottom: 6px; border-radius: 8px;
  background: color-mix(in srgb, var(--ok) 10%, var(--bg)); border: 1px solid color-mix(in srgb, var(--ok) 34%, transparent);
  color: var(--fg); overflow-wrap: anywhere;
}
.v2-jobs-box {
  padding: 8px 10px 10px; border-top: 1px solid var(--bd);
  display: flex; flex-direction: column; gap: 6px;
}
.v2-jobs-hd { display: flex; align-items: center; justify-content: space-between; padding: 0 2px; color: var(--fg); font-weight: 600; }
.v2-jobs-list { display: flex; flex-direction: column; gap: 5px; }
.v2-job-row {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: space-between; gap: 6px;
  padding: 5px 7px; border-radius: 6px; background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 65%, transparent); min-width: 0;
}
.v2-job-row.v2-job-match { border-color: color-mix(in srgb, var(--accent) 55%, var(--bd)); background: color-mix(in srgb, var(--accent) 7%, var(--bg)); }
.v2-filter-btn {
  border: 1px solid var(--bd); background: var(--bg); color: var(--fg2); border-radius: 99px;
  min-height: 32px; padding: 3px 10px; font: 500 var(--text-meta) var(--mono); cursor: pointer;
  display: inline-flex; align-items: center;
}
.v2-filter-btn.active { border-color: var(--accent); color: var(--accent); background: color-mix(in srgb, var(--accent) 12%, transparent); }
.pill.p-err { color: var(--err); background: color-mix(in srgb, var(--err) 14%, transparent); border-color: color-mix(in srgb, var(--err) 38%, transparent); }
.rsi-audit-strip { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 6px; }
.cluster-audit-list { display: flex; flex-direction: column; gap: 4px; margin-bottom: 7px; }
.cluster-audit-row {
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px 8px; color: var(--fg);
  padding: 6px 9px; border-radius: 6px; background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 65%, transparent); min-width: 0;
}
.rsi-audit-note { margin-bottom: 8px; line-height: 1.45; padding: 6px 8px; border-radius: 8px; background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 65%, transparent); }
.topo-node:hover { border-color: color-mix(in srgb, var(--accent) 55%, var(--bd)); transform: translate3d(0, -1px, 0); }
.topo-node.active {
  opacity: 1;
  border-color: var(--accent);
  background: color-mix(in srgb, var(--accent) 9%, var(--bg));
}
.topo-node.topo-live-stage {
  border-color: var(--ok);
  box-shadow: 0 0 0 1.5px color-mix(in srgb, var(--ok) 48%, transparent);
}
.topo-live-pill {
  font-size: var(--text-meta); font-weight: 700; padding: 1px 5px; border-radius: 99px; white-space: nowrap; flex-shrink: 0;
  color: var(--ok); background: color-mix(in srgb, var(--ok) 18%, transparent);
  border: 1px solid color-mix(in srgb, var(--ok) 45%, transparent);
}
.topo-node.tone-fault { border-color: color-mix(in srgb, var(--err) 55%, var(--bd)); background: color-mix(in srgb, var(--err) 8%, var(--bg)); }
.topo-node.tone-warn { border-color: color-mix(in srgb, var(--warn) 48%, var(--bd)); }
.topo-node.tone-unreachable { border-style: dashed; border-color: var(--bd-strong); background: var(--surface-sub); }
.topo-node-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; min-width: 0; }
.topo-node-title { display: inline-flex; align-items: center; gap: 5px; font-weight: 600; font-size: var(--text-body); min-width: 0; flex: 1; overflow: hidden; }
.topo-node-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.topo-node-sub { font-size: var(--text-meta); color: var(--fg2); }
.topo-node-metric { font-size: var(--text-meta); color: var(--fg3); font-variant-numeric: tabular-nums; }
.topo-badge {
  font-size: var(--text-meta); font-weight: 600; padding: 1px 6px; border-radius: 99px; white-space: nowrap; flex-shrink: 0;
  background: var(--bg3); color: var(--fg2); border: 1px solid var(--bd);
}
.topo-badge.tone-ok { color: var(--ok); background: color-mix(in srgb, var(--ok) 13%, transparent); border-color: color-mix(in srgb, var(--ok) 35%, transparent); }
.topo-badge.tone-warn { color: var(--warn); background: color-mix(in srgb, var(--warn) 13%, transparent); border-color: color-mix(in srgb, var(--warn) 38%, transparent); }
.topo-badge.tone-fault { color: var(--err); background: color-mix(in srgb, var(--err) 15%, transparent); border-color: color-mix(in srgb, var(--err) 42%, transparent); }
.topo-badge.tone-standby { color: var(--fg2); }
.topo-badge.tone-unreachable { color: var(--fg3); }

.topo-err-box {
  margin-bottom: 8px; padding: 6px 9px; border-radius: 8px; color: var(--err); overflow-wrap: anywhere;
  background: color-mix(in srgb, var(--err) 10%, var(--bg)); border: 1px solid color-mix(in srgb, var(--err) 35%, transparent);
}
.topo-kv-grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: 6px; }
@container (min-width: 540px) {
  .topo-kv-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.topo-kv {
  display: flex; flex-direction: column; gap: 2px; padding: 6px 8px; border-radius: 6px;
  background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 65%, transparent); min-width: 0;
}
.topo-kv-val { color: var(--fg); overflow-wrap: anywhere; }

/* Agent Orchestration Live Tree (1·脉搏) & Pre-run Verifier Fallback (2·算例) */
.agent-board { border-left: 3px solid var(--accent); }
.agent-select {
  max-width: 210px; padding: 2px 6px; border-radius: 6px; border: 1px solid var(--bd);
  background: var(--bg2); color: var(--fg); font-size: var(--text-meta);
}
.agent-main {
  display: flex; flex-direction: column; gap: 5px; padding: 7px 9px; border-radius: 8px;
  background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 70%, transparent); min-width: 0;
}
.agent-sub-head {
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 4px 8px; min-width: 0;
}
.agent-sub-name {
  display: inline-flex; align-items: center; flex-wrap: wrap; gap: 5px; min-width: 0; max-width: 100%; overflow-wrap: anywhere;
}
.agent-sub-meta { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 4px; flex-shrink: 0; max-width: 100%; }
.agent-focus { color: var(--fg2); line-height: 1.4; overflow-wrap: anywhere; }
.agent-steps { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 2px; min-width: 0; }
.agent-step {
  max-width: 100%; padding: 2px 7px; border-radius: 99px; font: 500 var(--text-meta) var(--font);
  background: var(--bg2); border: 1px solid var(--bd); color: var(--fg3);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.agent-step.done { color: var(--ok); background: color-mix(in srgb, var(--ok) 11%, var(--bg2)); border-color: color-mix(in srgb, var(--ok) 35%, transparent); }
.agent-step.curr { color: var(--accent); font-weight: 600; background: color-mix(in srgb, var(--accent) 13%, var(--bg2)); border-color: color-mix(in srgb, var(--accent) 44%, transparent); }
.agent-step.fail { color: var(--err); background: color-mix(in srgb, var(--err) 12%, var(--bg2)); border-color: color-mix(in srgb, var(--err) 40%, transparent); }
.agent-subs {
  display: flex; flex-direction: column; gap: 6px; margin-top: 7px; padding-left: 10px;
  border-left: 2px solid color-mix(in srgb, var(--accent) 32%, var(--bd)); min-width: 0;
}
.agent-sub-row {
  display: flex; flex-direction: column; gap: 3px; padding: 6px 8px; border-radius: 7px;
  background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 65%, transparent); min-width: 0;
}
.agent-sub-row.tone-running { border-color: color-mix(in srgb, var(--ok) 44%, var(--bd)); }
.agent-sub-row.tone-scheduled { border-color: color-mix(in srgb, var(--warn) 40%, var(--bd)); }
@container (max-width: 360px) {
  .agent-select { max-width: 140px; }
  .agent-subs { padding-left: 7px; }
}

.trace-panel {
  margin-top: 8px; padding-top: 8px; border-top: 1px dashed var(--bd);
  display: flex; flex-direction: column; gap: 7px; min-width: 0; max-width: 100%;
}
.trace-toolbar {
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px; min-width: 0;
}
.trace-zoom-group { display: inline-flex; align-items: center; gap: 3px; flex-wrap: wrap; }
.trace-zoom-btn {
  min-height: 28px; padding: 3px 9px; border-radius: 5px; border: 1px solid var(--bd); background: var(--bg2);
  color: var(--fg2); font: 600 var(--text-meta) var(--mono); cursor: pointer; display: inline-flex; align-items: center;
  transition: background-color var(--dur-fast) var(--ease-out), border-color var(--dur-fast) var(--ease-out), color var(--dur-fast) var(--ease-out);
}
.trace-zoom-btn.active {
  background: color-mix(in srgb, var(--accent) 16%, var(--bg2));
  border-color: var(--accent); color: var(--accent);
}
.trace-summary-pills { display: flex; flex-wrap: wrap; gap: 4px; min-width: 0; }
.trace-scroll {
  width: 100%; max-width: 100%; overflow-x: auto; overflow-y: hidden;
  border-radius: 8px; border: 1px solid var(--bd); background: var(--surface-sub); padding: 6px 8px;
}
.trace-canvas { display: flex; flex-direction: column; gap: 6px; min-width: 100%; }
.trace-lane {
  display: grid; grid-template-columns: minmax(128px, 190px) 1fr; gap: 8px; align-items: center;
  padding: 4px 0; border-bottom: 1px dashed color-mix(in srgb, var(--bd) 45%, transparent); min-width: 0;
}
.trace-lane:last-child { border-bottom: none; }
.trace-lane-lbl {
  display: flex; flex-direction: column; gap: 2px; min-width: 0; overflow-wrap: anywhere;
}
.trace-lane-title {
  display: flex; align-items: center; gap: 4px; flex-wrap: wrap; font-size: var(--text-meta); font-weight: 600; color: var(--fg);
}
.trace-track {
  position: relative; height: 32px; border-radius: 5px; background: var(--bg2);
  border: 1px solid color-mix(in srgb, var(--bd) 65%, transparent); overflow-x: clip; overflow-y: visible; min-width: 160px;
}
.trace-bar {
  position: absolute; top: 4px; height: 24px; min-width: 8px; border-radius: 4px; border: 1px solid transparent;
  cursor: pointer; padding: 0; display: block;
  transition: opacity var(--dur-fast) var(--ease-out), transform var(--dur-fast) var(--ease-out), border-color var(--dur-fast) var(--ease-out);
}
.trace-bar:hover, .trace-bar.selected { opacity: 1; border-color: var(--fg); transform: translateY(-1px); z-index: 3; }
.trace-bar.m-neon { background: color-mix(in srgb, var(--accent) 72%, var(--bg)); opacity: 0.88; }
.trace-bar.m-hydro { background: color-mix(in srgb, var(--ok) 72%, var(--bg)); opacity: 0.88; }
.trace-bar.m-flash { background: color-mix(in srgb, var(--warn) 76%, var(--bg)); opacity: 0.88; }
.trace-bar.m-other { background: color-mix(in srgb, var(--chart-a) 72%, var(--bg)); opacity: 0.88; }
.trace-bar.t-span { top: 18px; height: 12px; min-width: 6px; background: color-mix(in srgb, var(--fg2) 55%, transparent); opacity: 0.78; }
.trace-link-dot {
  position: absolute; top: 9px; width: 14px; height: 14px; margin-left: -7px; border-radius: 3px;
  transform: rotate(45deg); background: var(--warn); border: 1px solid var(--bg); cursor: pointer; z-index: 4; padding: 0;
}
.trace-axis {
  display: grid; grid-template-columns: minmax(128px, 190px) 1fr; gap: 8px; align-items: center;
  padding: 4px 6px; border-radius: 6px; background: var(--bg2); border: 1px solid var(--bd);
}
.trace-axis-ticks { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; min-width: 0; }
.trace-life {
  position: absolute; top: 2px; height: 26px; border-radius: 4px; pointer-events: none;
  background: color-mix(in srgb, var(--accent) 12%, transparent);
  border: 1px dashed color-mix(in srgb, var(--accent) 42%, transparent);
}
.trace-life.sub {
  background: color-mix(in srgb, var(--ok) 12%, transparent);
  border-color: color-mix(in srgb, var(--ok) 44%, transparent);
}
.trace-fork-dot, .trace-ret-dot {
  position: absolute; top: 3px; width: 16px; height: 16px; margin-left: -8px; border-radius: 99px;
  display: inline-flex; align-items: center; justify-content: center; font: 700 10px/1 var(--mono);
  cursor: pointer; z-index: 5; padding: 0; border: 1px solid var(--bg);
}
.trace-fork-dot { background: var(--accent); color: var(--accent-fg); }
.trace-ret-dot { background: var(--ok); color: #020617; }
:root[data-theme="light"] .trace-ret-dot, :root[data-skin="mist"] .trace-ret-dot, :root[data-skin="paper"] .trace-ret-dot { color: #ffffff; }
.trace-fork-dot.selected, .trace-ret-dot.selected { outline: 2px solid var(--fg); }
.trace-cycle-flow {
  padding: 7px 9px; border-radius: 7px; background: var(--surface-sub); border: 1px solid var(--bd);
  display: flex; flex-direction: column; gap: 5px; min-width: 0;
}
.cycle-round { display: flex; align-items: center; flex-wrap: wrap; gap: 5px; min-width: 0; }
.cycle-chips { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; min-width: 0; }
.cycle-chip { cursor: pointer; }
.cycle-chip.selected { outline: 1.5px solid var(--fg); }
.clickable-row {
  width: 100%; text-align: left; cursor: pointer; background: var(--surface-sub); color: var(--fg);
  border: 1px solid var(--bd); transition: border-color var(--dur-fast) var(--ease-out);
}
.clickable-row:hover, .clickable-row.open { border-color: var(--accent); }
.audit-inline-detail {
  padding: 6px 8px; border-radius: 6px; background: var(--bg2); border: 1px dashed var(--bd);
  color: var(--fg2); overflow-wrap: anywhere;
}
.trace-mode-group { display: inline-flex; align-items: center; gap: 3px; }
.story-timeline { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.story-legend {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px 10px;
  padding: 5px 9px; border-radius: 7px; background: var(--bg2); border: 1px solid var(--bd);
}
.story-legend .pill { max-width: none; white-space: nowrap; }
.story-leg-item { display: inline-flex; align-items: center; gap: 5px; }
.story-leg-item i { display: inline-block; width: 8px; height: 8px; border-radius: 50%; }
.story-round {
  border-radius: 8px; border: 1px solid var(--bd); background: var(--surface-sub);
  padding: 7px 8px; display: flex; flex-direction: column; gap: 4px; min-width: 0;
}
.story-round.has-loop { border-color: color-mix(in srgb, var(--err) 42%, var(--bd)); }
.story-round-hd { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding-bottom: 3px; border-bottom: 1px dashed var(--bd); }
.story-list { display: flex; flex-direction: column; min-width: 0; }
.story-row {
  display: flex; align-items: stretch; gap: 6px; width: 100%; padding: 0 4px 0 0; margin: 0;
  border: 0; border-radius: 6px; background: transparent; color: var(--fg); text-align: left; cursor: pointer; min-width: 0;
  transition: background-color var(--dur-fast) var(--ease-out);
}
.story-row:hover { background: color-mix(in srgb, var(--accent) 7%, transparent); }
.story-row.selected { background: color-mix(in srgb, var(--accent) 12%, transparent); outline: 1px solid color-mix(in srgb, var(--accent) 45%, transparent); }
.story-row.tone-err .story-title { color: var(--err); }
.story-row.tone-guardian { border-left: 2px solid color-mix(in srgb, var(--ok) 65%, transparent); background: color-mix(in srgb, var(--ok) 4%, transparent); }
.story-row.tone-branch .story-title { color: var(--fg); }
.story-row.kind-action .story-title { font-weight: 500; color: var(--fg2); }
.story-inline-detail {
  margin: 2px 4px 6px 68px; padding: 7px 9px; border-radius: 7px;
  background: var(--bg2); border: 1px solid color-mix(in srgb, var(--accent) 32%, var(--bd));
  font-size: var(--text-meta); line-height: 1.45; color: var(--fg2); overflow-wrap: anywhere; min-width: 0;
}
.story-raw-list {
  margin-top: 5px; max-height: 160px; overflow: auto; display: flex; flex-direction: column; gap: 3px;
  padding: 5px 7px; border-radius: 6px; background: var(--bg); border: 1px dashed var(--bd);
}
.story-raw-item { font-size: 11px; color: var(--fg2); line-height: 1.35; overflow-wrap: anywhere; }
.story-raw-pre {
  margin: 5px 0 0; max-height: 160px; overflow: auto; padding: 6px 8px; border-radius: 6px;
  background: var(--bg); border: 1px solid color-mix(in srgb, var(--err) 28%, var(--bd));
  font-family: var(--mono); font-size: 11px; line-height: 1.38; color: var(--err); white-space: pre-wrap; overflow-wrap: anywhere;
}
.story-rail-wrap { position: relative; flex-shrink: 0; width: 62px; display: flex; align-items: center; }
.story-rail-seg { position: absolute; width: 2.2px; pointer-events: none; z-index: 1; }
.story-rail { position: relative; z-index: 2; flex-shrink: 0; display: block; width: 62px; height: 44px; }
.story-body {
  flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; justify-content: center; gap: 2px;
  padding: 4px 2px;
}
.story-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; min-width: 0; }
.story-title { font-size: var(--text-meta); font-weight: 600; color: var(--fg); overflow-wrap: anywhere; }
.story-time { flex-shrink: 0; }
.story-sub { line-height: 1.35; overflow-wrap: anywhere; }
.story-loop-tag {
  margin-top: 2px; padding: 4px 8px; border-radius: 6px; font-weight: 600; color: var(--err);
  background: color-mix(in srgb, var(--err) 10%, var(--bg2)); border: 1px dashed color-mix(in srgb, var(--err) 40%, transparent);
}
.trace-inspector {
  padding: 7px 9px; border-radius: 7px; background: var(--bg2); border: 1px solid var(--bd);
  font-size: var(--text-meta); line-height: 1.45; color: var(--fg2); overflow-wrap: anywhere;
}
@container (max-width: 440px) {
  .trace-lane { grid-template-columns: 1fr; gap: 4px; }
}

.prerun-wrap { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.prerun-banner {
  display: flex; align-items: flex-start; gap: 7px; padding: 7px 9px; border-radius: 8px;
  background: color-mix(in srgb, var(--warn) 10%, var(--bg)); border: 1px solid color-mix(in srgb, var(--warn) 34%, transparent);
  color: var(--fg); line-height: 1.45; overflow-wrap: anywhere;
}
.prerun-files { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.prerun-file {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 5px 8px; border-radius: 6px;
  background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 65%, transparent); min-width: 0;
}
.prerun-box {
  max-height: 280px; overflow: auto; padding: 8px 10px; border-radius: 8px;
  background: var(--bg2); border: 1px solid var(--bd); font-size: var(--text-meta); line-height: 1.48;
  color: var(--fg2); overflow-wrap: anywhere;
}
.prerun-ln { padding: 1px 0; border-bottom: 1px dashed color-mix(in srgb, var(--bd) 45%, transparent); }

/* Wave 4: 7-Pool Asset Catalog, Causal Lineage Drawer, Baton 2/3 Transparent Cards & Backjump Anchors */
.trace-summary-strip {
  width: 100%; text-align: left; cursor: pointer; color: var(--fg);
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px;
  margin-top: 6px; padding: 6px 9px; border-radius: 7px;
  background: var(--surface-sub); border: 1px solid var(--bd); min-width: 0;
  transition: border-color var(--dur-fast) var(--ease-out), background-color var(--dur-fast) var(--ease-out);
}
.trace-summary-strip:hover { border-color: var(--accent); }
.trace-marker {
  position: absolute; top: 2px; z-index: 5; height: 20px; padding: 0 5px; border-radius: 4px;
  font-size: 11px; font-family: var(--mono); font-weight: 600; cursor: pointer;
  background: color-mix(in srgb, var(--accent) 82%, var(--bg)); color: var(--accent-fg);
  border: 1px solid color-mix(in srgb, var(--fg) 22%, transparent); white-space: nowrap;
  transform: translateX(-50%);
}
.trace-marker.backjump {
  background: #b91c1c; color: #ffffff;
}
.trace-marker.selected { border-color: var(--fg); }

.drawer-toggle-btn {
  margin-top: 6px; width: 100%; min-height: 34px; padding: 6px 10px; border-radius: 7px; text-align: left;
  border: 1px solid var(--bd); background: var(--surface-sub); color: var(--fg);
  font-size: var(--text-meta); cursor: pointer; overflow-wrap: anywhere;
}
.drawer-toggle-btn:hover { border-color: var(--bd-strong); }
.tri-causal-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr));
  gap: 8px; margin-top: 8px; min-width: 0;
}
.tri-causal-box {
  padding: 8px; border-radius: 8px; background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 55%, transparent);
  min-width: 0; overflow: hidden; overflow-wrap: anywhere;
}
.tri-causal-box .pill {
  max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; display: inline-block; vertical-align: middle;
}
.tri-causal-wide { grid-column: 1 / -1; }
.causal-ev-list { display: flex; flex-direction: column; gap: 3px; max-height: 150px; overflow: auto; }
.rcpt-list { display: flex; flex-direction: column; gap: 4px; }
.rcpt-row {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 5px;
  padding: 4px 6px; border-radius: 6px; background: var(--bg2); border: 1px solid var(--bd); min-width: 0;
}
.tc-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr));
  gap: 8px; min-width: 0;
}
.tc-box {
  padding: 8px; border-radius: 8px; background: var(--surface-sub); border: 1px solid color-mix(in srgb, var(--bd) 55%, transparent);
  min-width: 0; overflow-wrap: anywhere;
}
.tc-pre {
  margin-top: 6px; padding: 6px 8px; border-radius: 6px; background: var(--bg2); border: 1px solid var(--bd);
  white-space: pre-wrap; word-break: break-word; max-height: 140px; overflow: auto; font-family: var(--mono);
}
.tc-spans { display: flex; flex-direction: column; gap: 2px; margin-top: 4px; max-height: 120px; overflow: auto; }

.pool-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
  gap: 8px; min-width: 0;
}
.pool-card {
  display: flex; flex-direction: column; text-align: left; padding: 8px 9px; border-radius: 8px;
  background: var(--surface-sub); border: 1px solid var(--bd); border-left: 3px solid var(--bd-strong); color: var(--fg); cursor: pointer; min-width: 0;
}
.pool-card.pool-s-plan { border-left-color: #38bdf8; }
.pool-card.pool-s-exec { border-left-color: #f59e0b; }
.pool-card.pool-s-vis { border-left-color: var(--accent); background: color-mix(in srgb, var(--accent) 6%, var(--surface-sub)); }
.pool-card.pool-s-close { border-left-color: #34d399; }
.pool-card:hover, .pool-card.selected { border-color: var(--accent); background: color-mix(in srgb, var(--accent) 10%, var(--surface-sub)); }
.pool-stage-tag { font-size: 10px; font-weight: 700; padding: 1px 5px; border-radius: 4px; background: color-mix(in srgb, var(--fg3) 14%, transparent); color: var(--fg2); }
.pool-s-vis .pool-stage-tag { background: color-mix(in srgb, var(--accent) 22%, transparent); color: var(--accent); }
.pool-desc { font-size: 11px; color: var(--fg2); margin-top: 2px; }
.pool-top-list { display: flex; flex-direction: column; gap: 2px; min-width: 0; width: 100%; }
.pool-detail-box {
  grid-column: 1 / -1; margin-top: 2px; padding: 9px; border-radius: 8px; background: var(--surface-sub); border: 1px solid var(--accent); min-width: 0;
}
.pool-items-list { display: flex; flex-direction: column; gap: 5px; max-height: 280px; overflow: auto; min-width: 0; }
.pool-detail-box.is-gallery .pool-items-list { max-height: 440px; }
.pool-item-row {
  padding: 6px 8px; border-radius: 6px; background: var(--bg2); border: 1px solid var(--bd); min-width: 0;
}
.pool-item-row.has-thumb { display: flex; align-items: flex-start; gap: 8px; }
.pool-item-body { flex: 1 1 auto; min-width: 0; }
.gallery-thumb-btn {
  flex: 0 0 74px; width: 74px; padding: 0; border: 1px solid var(--bd); border-radius: 6px;
  background: var(--bg3); overflow: hidden; cursor: pointer;
  transition: border-color .15s ease, transform .15s ease;
}
.gallery-thumb-btn:hover { border-color: var(--accent); transform: scale(1.02); }
.gallery-thumb-btn .plot-thumb.gallery-thumb { width: 72px; height: 54px; background: var(--bg3); }
.gallery-thumb-btn .plot-thumb.gallery-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.theory-thumb-btn {
  display: block; width: 100%; padding: 0; border: 0; background: transparent; cursor: pointer; text-align: left;
}

/* Standard Template 2 (template-v2-architecture-living-diagram): Swimlanes + Terminals + Slide-over Drawer */
.sw-kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(128px, 1fr)); gap: 7px; }
.sw-kpi {
  background: var(--surface-card); border: 1px solid var(--bd); border-top: 1px solid var(--glass-edge);
  border-radius: 10px; padding: 6px 10px; display: flex; flex-direction: column; gap: 2px; min-width: 0;
  box-shadow: var(--specular);
}
.sw-kpi-k { font-size: 11px; color: var(--fg3); }
.sw-kpi-v { font-size: var(--text-heading); font-weight: 700; color: var(--fg); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sw-toolbar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px 12px; }
.sw-legend { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 10px; font-size: 11px; color: var(--fg2); }
.sw-legend span { display: inline-flex; align-items: center; gap: 4px; }
.leg-sw { display: inline-block; width: 9px; height: 9px; border-radius: 3px; }
.leg-sw.role-entry { background: var(--role-entry-bd); }
.leg-sw.role-core { background: var(--role-core-bd); }
.leg-sw.role-guard { background: var(--role-guard-bd); }
.leg-sw.role-bridge { background: var(--role-bridge-bd); }
.leg-sw.role-know { background: var(--role-know-bd); }

.chain-bar { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.chain-btn {
  min-height: 32px; padding: 4px 11px; border-radius: 999px; border: 1px solid var(--bd);
  background: var(--surface-sub); color: var(--fg2); font: 600 var(--text-meta) var(--font); cursor: pointer;
  display: inline-flex; align-items: center; gap: 4px;
}
.chain-btn:hover { color: var(--fg); border-color: var(--bd-strong); }
.chain-btn.active { background: var(--accent); color: var(--accent-fg); border-color: var(--accent); }
.sw-lane {
  background: var(--surface-card); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  border: 1px solid var(--bd); border-top: 1px solid var(--glass-edge); border-radius: 13px;
  padding: 10px 12px; box-shadow: var(--card-elev), var(--specular); display: flex; flex-direction: column; gap: 8px; min-width: 0;
}
.sw-lane-hd {
  display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: 4px 8px;
  padding-bottom: 6px; border-bottom: 1px dashed color-mix(in srgb, var(--bd-strong) 72%, transparent);
}
.sw-lane-title { font-size: var(--text-heading); font-weight: 700; color: var(--fg); margin: 0; }
.sw-lane-sub { font-size: var(--text-meta); font-weight: 500; color: var(--fg2); }
.sw-pair-flow { display: grid; grid-template-columns: minmax(0, 1fr); gap: 4px; align-items: center; }
.sw-inline-arrow {
  display: flex; flex-direction: row; align-items: center; justify-content: center; gap: 6px; padding: 1px 4px;
  transition: opacity var(--dur-fast) var(--ease-out);
}
.sw-arrow-h { display: none; width: 64px; height: 20px; overflow: visible; }
.sw-arrow-v { display: block; width: 20px; height: 28px; overflow: visible; }
.sw-arrow-pill {
  font-size: 11px; padding: 1px 7px; border-radius: 999px; border: 1px solid var(--bd);
  background: var(--surface-sub); color: var(--fg2); white-space: nowrap;
}
.sw-arrow-pill.tone-ok { border-color: color-mix(in srgb, var(--ok) 45%, transparent); color: var(--ok); }
.sw-arrow-pill.tone-warn { border-color: color-mix(in srgb, var(--warn) 48%, transparent); color: var(--warn); }
.sw-arrow-pill.tone-fault { border-color: color-mix(in srgb, var(--err) 55%, transparent); color: var(--err); }
@container (min-width: 560px) {
  .sw-pair-flow { grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); gap: 8px; }
  .sw-inline-arrow { flex-direction: column; gap: 2px; }
  .sw-arrow-h { display: block; }
  .sw-arrow-v { display: none; }
}
.sw-fork-bar {
  display: flex; align-items: center; justify-content: space-around; flex-wrap: wrap; gap: 4px 12px;
  padding: 2px 6px; font: 600 11px var(--mono); color: var(--fg2);
}
.sw-fork-leg {
  padding: 1px 8px; border-radius: 999px; background: color-mix(in srgb, var(--accent) 10%, var(--surface-sub));
  border: 1px dashed color-mix(in srgb, var(--accent) 36%, var(--bd));
  transition: opacity var(--dur-fast) var(--ease-out);
}
.sw-dual-grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; min-width: 0; }
@container (min-width: 520px) {
  .sw-dual-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.sw-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); gap: 8px; min-width: 0; }
.sw-card {
  width: 100%; min-width: 0; text-align: left; cursor: pointer;
  background: color-mix(in srgb, var(--surface-card) 86%, var(--surface-sub));
  border: 1px solid var(--bd); border-left: 4px solid var(--role-core-bd);
  border-radius: 10px; padding: 8px 10px; color: var(--fg);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.16), 0 4px 12px -4px rgba(0, 0, 0, 0.22);
  display: flex; flex-direction: column; gap: 4px;
  transition: border-color var(--dur-fast) var(--ease-out), background-color var(--dur-fast) var(--ease-out), transform var(--dur-fast) var(--ease-out), opacity var(--dur-fast) var(--ease-out);
}
.sw-card.sw-terminal {
  border-top: 2px solid color-mix(in srgb, var(--gold) 65%, var(--accent));
  background: color-mix(in srgb, var(--accent) 7%, var(--surface-card));
}
.sw-card.role-entry { border-left-color: var(--role-entry-bd); }
.sw-card.role-core { border-left-color: var(--role-core-bd); }
.sw-card.role-know { border-left-color: var(--role-know-bd); }
.sw-card.role-bridge { border-left-color: var(--role-bridge-bd); }
.sw-card.role-guard { border-left-color: var(--role-guard-bd); }
.sw-card.tone-fault { border-color: color-mix(in srgb, var(--err) 55%, var(--bd)); border-left-color: var(--err); }
.sw-card.tone-warn { border-left-color: var(--warn); }
.sw-card.topo-dim { opacity: 0.28; }
.sw-card:hover { border-color: var(--accent); transform: translate3d(0, -1px, 0); }
.sw-card.active { outline: 2px solid var(--accent); background: color-mix(in srgb, var(--accent) 11%, var(--surface-card)); }
.sw-card-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; min-width: 0; }
.sw-code {
  display: inline-flex; align-items: center; justify-content: center; min-width: 22px; padding: 1px 6px;
  border-radius: 6px; background: var(--navy); color: #fff; font: 700 11px var(--mono); flex-shrink: 0;
}
.sw-meta-r { display: inline-flex; align-items: center; gap: 5px; min-width: 0; overflow: hidden; }
.sw-stats { font: 500 var(--text-meta) var(--mono); color: var(--fg2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sw-title { font-size: var(--text-heading); font-weight: 700; color: var(--fg); margin: 0; overflow-wrap: anywhere; }
.sw-desc { font-size: var(--text-meta); color: var(--fg2); margin: 0; line-height: 1.42; overflow-wrap: anywhere; }
.sw-flow { display: flex; flex-wrap: wrap; gap: 4px 10px; font-size: var(--text-meta); margin-top: 2px; padding-top: 4px; border-top: 1px dashed color-mix(in srgb, var(--bd) 65%, transparent); }
.sw-flow-in { color: var(--accent); }
.sw-flow-out { color: var(--ok); }
.sw-interlane {
  display: flex; align-items: center; justify-content: center; flex-wrap: wrap; gap: 8px 14px;
  padding: 2px 8px;
}
.drawer-backdrop {
  position: fixed; inset: 0; background: rgba(2, 6, 23, 0.48); z-index: 80;
}
.drawer {
  position: fixed; top: 0; right: 0; bottom: 0; width: min(440px, 92vw); max-width: 92vw; z-index: 90;
  background: var(--bg2);
  border-left: 1px solid var(--bd-strong); padding: 14px 16px;
  overflow-y: auto; display: flex; flex-direction: column; gap: 10px;
  box-shadow: -16px 0 42px rgba(0, 0, 0, 0.42), var(--specular);
  transform: translate3d(100%, 0, 0); opacity: 0; visibility: hidden; pointer-events: none;
  transition: transform var(--dur-base) var(--ease-out), opacity var(--dur-base) var(--ease-out), visibility var(--dur-base) var(--ease-out);
}
.drawer.open { transform: translate3d(0, 0, 0); opacity: 1; visibility: visible; pointer-events: auto; }
.drawer-jumps { display: flex; flex-wrap: wrap; gap: 6px; padding: 6px 0 2px; border-bottom: 1px dashed var(--bd); }
.drawer-jump-btn {
  min-height: 28px; padding: 2px 9px; border-radius: 999px; border: 1px solid var(--bd);
  background: var(--surface-sub); font: 600 11px var(--font); cursor: pointer;
}
.drawer-jump-btn.jump-up { color: var(--accent); border-color: color-mix(in srgb, var(--accent) 40%, var(--bd)); }
.drawer-jump-btn.jump-dn { color: var(--ok); border-color: color-mix(in srgb, var(--ok) 40%, var(--bd)); }
.drawer-jump-btn:hover { border-color: var(--accent); }
.drawer-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding-bottom: 8px; border-bottom: 1px solid var(--bd); }
.drawer-close {
  min-height: 36px; padding: 4px 12px; border-radius: 8px; border: 1px solid var(--bd);
  background: var(--bg3); color: var(--fg); font: 600 var(--text-meta) var(--font); cursor: pointer; flex-shrink: 0;
}
.drawer-close:hover { border-color: var(--accent); }
.meta-inline { display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: var(--text-meta); color: var(--fg2); }
.meta-inline strong { color: var(--fg); }
.sub-drawer-hd {
  width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 8px;
  border: none; background: transparent; color: var(--fg); padding: 2px 0; cursor: pointer; text-align: left;
  min-height: 32px;
}

@media (max-width: 640px) {
  .tab-btn, .seg-btn, .chain-btn, .drawer-close, .btn-primary, .list-head-btn { min-height: 40px; }
  .icon-btn, .btn-ghost-xs, .btn-action, .trace-zoom-btn, .chip, .agent-select { min-height: 36px; }
}

#toast {
  position: fixed; bottom: 12px; right: 12px; background: var(--bg3);
  color: var(--fg); border: 1px solid var(--bd-strong);
  padding: 6px 12px; border-radius: 6px; font-size: var(--text-meta); box-shadow: 0 4px 14px rgba(0,0,0,0.22);
  opacity: 0; transform: translate3d(0, 8px, 0); pointer-events: none; z-index: 100;
  transition: opacity var(--dur-base) var(--ease-out), transform var(--dur-base) var(--ease-out);
}
dialog#lightbox #toast { bottom: 64px; }
#toast.show { opacity: 1; transform: translate3d(0, 0, 0); }

/* Stage 1: Compact M1-M7 legend, Lightbox gesture footer & Pull-on-demand ? / Cmd+K modals */
.lineage-legend { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; font-size: var(--text-meta); line-height: 1.3; }
.lineage-legend span { display: inline-flex; align-items: center; gap: 4px; }
.lg-dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
.lg-dot.done { background: var(--ok); }
.lg-dot.active { background: var(--accent); }
.lg-dot.stale { background: transparent; border: 1.5px dashed var(--warn); }
.lg-dot.rework { background: var(--err); }
.lb-foot { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-top: 4px; flex: 0 0 auto; min-width: 0; }
.lb-foot .lb-path { margin-top: 0; flex: 1 1 auto; min-width: 0; }
.lb-hint { flex: 0 0 auto; font-size: var(--text-meta); color: var(--fg3); white-space: nowrap; }
@media (max-width: 560px) { .lb-hint { display: none; } }

dialog.cockpit-modal {
  padding: 0; border: 1px solid var(--bd-strong); border-radius: 14px;
  background: var(--bg2); color: var(--fg); box-shadow: var(--card-elev);
  width: min(560px, 94vw); max-height: 84dvh; overflow: hidden; margin: auto;
}
dialog.cockpit-modal::backdrop { background: rgba(2, 6, 23, 0.62); backdrop-filter: blur(4px); }
.cm-shell { display: flex; flex-direction: column; max-height: 84dvh; }
.cm-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 11px 14px; border-bottom: 1px solid var(--bd); }
.cm-title { font-size: var(--text-heading); font-weight: 600; }
.cm-body { padding: 12px 14px; overflow-y: auto; display: flex; flex-direction: column; gap: 11px; font-size: var(--text-body); }
.cm-sec { display: flex; flex-direction: column; gap: 5px; }
.cm-sec-h { font-size: var(--text-meta); font-weight: 600; color: var(--accent); letter-spacing: 0.02em; }
.cm-cur { padding: 9px 11px; border-radius: 10px; background: var(--bg3); border: 1px solid var(--bd-strong); }
.cm-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 10px; }
@media (max-width: 500px) { .cm-grid { grid-template-columns: 1fr; } }
.cm-item { font-size: var(--text-meta); line-height: 1.45; color: var(--fg2); }
.cm-item strong { color: var(--fg); font-weight: 600; }
.cm-kbd { display: inline-block; padding: 1px 5px; border-radius: 5px; border: 1px solid var(--bd); background: var(--bg3); font-family: var(--mono); font-size: 11px; color: var(--fg); }
#btn-cmd, #btn-help { min-width: 28px; padding: 0 7px; }
.cmd-input-wrap { display: flex; align-items: center; gap: 8px; padding: 10px 12px; border-bottom: 1px solid var(--bd); }
.cmd-input { flex: 1 1 auto; min-width: 0; border: 0; outline: none; background: transparent; color: var(--fg); font: 500 var(--text-body) var(--font); }
.cmd-input::placeholder { color: var(--fg3); }
.cmd-list { overflow-y: auto; max-height: 54dvh; padding: 6px; display: flex; flex-direction: column; gap: 2px; }
.cmd-item { display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; border: 1px solid transparent; background: transparent; color: var(--fg2); border-radius: 8px; padding: 7px 9px; text-align: left; cursor: pointer; font: 400 var(--text-body) var(--font); }
.cmd-item:hover, .cmd-item.active { background: var(--bg3); color: var(--fg); border-color: var(--bd-strong); }
.cmd-item-main { display: flex; flex-direction: column; min-width: 0; gap: 1px; }
.cmd-item-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 500; }
.cmd-item-sub { font-size: 11px; color: var(--fg3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cmd-tag { flex: 0 0 auto; font-size: 11px; padding: 1px 6px; border-radius: 5px; background: var(--bg); border: 1px solid var(--bd); color: var(--fg3); font-family: var(--mono); }
.cmd-foot { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 7px 12px; border-top: 1px solid var(--bd); font-size: 11px; color: var(--fg3); }
.brush-banner { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 6px 9px; margin-bottom: 6px; border-radius: 8px; background: color-mix(in srgb, var(--accent) 12%, var(--bg2)); border: 1px solid var(--bd-strong); font-size: var(--text-meta); }

@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { animation: none !important; transition: none !important; }
}
`;

const compactCss = (await transform(css, { loader: "css", minify: true })).code.trim();

const buildId = crypto.createHash("sha256").update(compactCss).update(jsCode).digest("hex").slice(0, 8);

const html = `<!DOCTYPE html>
<html lang="zh-CN" data-build-id="${buildId}">
<head><meta charset="UTF-8" /><meta name="viewport" content="width=device-width,initial-scale=1" /><link rel="icon" href="data:," /><title>Itasca 驾驶舱</title><style>${compactCss}</style></head>
<body><header class="bluf-bar"><div class="bluf-left"><span class="brand-pill" title="Itasca 驾驶舱 · 岩芯宝">${inlineBrandLogo}</span><span id="bluf-dot" class="dot"></span><span id="bluf-text">正在连接模拟机…</span></div><div class="bluf-right"><button type="button" id="btn-plain" class="icon-btn" aria-pressed="false" title="切换白话模式：把全站专业术语变成易懂的大白话"><span class="plain-ic" aria-hidden="true">🌱</span>白话</button><button type="button" id="btn-cmd" class="icon-btn mono" title="全局命令与算例/图件直达 (⌘K / Ctrl+K)" aria-label="全局命令面板">⌘K</button><button type="button" id="btn-help" class="icon-btn" title="操作速览与术语表 (快捷键 ?)" aria-label="操作速览与术语表">?</button><button type="button" id="btn-skin" class="icon-btn" title="切换版A主题皮肤 (自动 / 海蓝金 / 雾绿 / 暖纸)"><span aria-hidden="true">◐</span><span class="skin-txt">皮肤</span></button><button type="button" id="btn-refresh" class="icon-btn" title="手动刷新 (快捷键 R)"><span class="spin-glyph">↻</span></button><button type="button" id="btn-poll" class="icon-btn" aria-pressed="false" title="求解运行中自动开启，点击可随时手动切换">实时</button><span id="bluf-ts" class="mono muted small">--:--:--</span></div></header><div id="error-bar" class="status-strip" hidden></div><div id="attached-bar" class="status-strip" hidden></div><nav class="tab-bar"><div class="tab-seg" id="top-tabs"><span class="seg-thumb"></span><button type="button" class="tab-btn active" data-tab="pulse" title="实时算力脉搏 (快捷键 1)"><svg class="tab-ic" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="1.5 8.5 4.5 8.5 6.5 3.5 9.5 12.5 11.5 8.5 14.5 8.5"/></svg><span class="tab-num">1·</span>脉搏</button><button type="button" class="tab-btn" data-tab="cases" title="算例物性与审图 (快捷键 2)"><svg class="tab-ic" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="2.5" width="12" height="11" rx="1.8"/><line x1="2" y1="6.3" x2="14" y2="6.3"/><line x1="6.5" y1="6.3" x2="6.5" y2="13.5"/></svg><span class="tab-num">2·</span>算例</button><button type="button" class="tab-btn" data-tab="parity" title="跨算例对标雷达 (快捷键 3)"><svg class="tab-ic" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="5.8"/><circle cx="8" cy="8" r="2.6"/><line x1="8" y1="8" x2="12.2" y2="4.2"/></svg><span class="tab-num">3·</span>对标</button><button type="button" class="tab-btn" data-tab="fts" title="全量 FTS5 知识库检索 (快捷键 4 或 /)"><svg class="tab-ic" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="7.2" cy="7.2" r="4.6"/><line x1="10.8" y1="10.8" x2="14.2" y2="14.2"/></svg><span class="tab-num">4·</span>知识库</button><button type="button" class="tab-btn" data-tab="links" title="MCP 实时链路架构图 (快捷键 5)"><svg class="tab-ic" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="3.2" cy="8" r="1.9"/><circle cx="12.8" cy="3.8" r="1.9"/><circle cx="12.8" cy="12.2" r="1.9"/><line x1="5" y1="7.2" x2="11" y2="4.6"/><line x1="5" y1="8.8" x2="11" y2="11.4"/></svg><span class="tab-num">5·</span>链路</button></div></nav><div class="panes-stage"><section id="pane-pulse" class="tab-pane active"></section><section id="pane-cases" class="tab-pane"></section><section id="pane-parity" class="tab-pane"></section><section id="pane-fts" class="tab-pane"></section><section id="pane-links" class="tab-pane"></section></div><div id="links-drawer-backdrop" class="drawer-backdrop" hidden></div><aside id="topo-inspector" class="drawer topo-inspector" role="dialog" aria-modal="true" aria-hidden="true" hidden></aside><dialog id="lightbox"></dialog><dialog id="help-modal" class="cockpit-modal" aria-labelledby="help-modal-title"></dialog><dialog id="cmd-modal" class="cockpit-modal" aria-label="全局命令与实体直达"></dialog><div id="toast"></div><script type="module">${jsCode}</script></body></html>`;

const outPath = path.join(root, "dist", "app.html");
await fs.writeFile(outPath, html, "utf-8");
console.log(`Built v5.5.0 ${outPath} (${Buffer.byteLength(html, "utf-8")} bytes)`);
