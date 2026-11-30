import { buildFatalErrorCardHtml, esc, setScaleBar, showToast } from "../shared/dom";
import { IC } from "../shared/icons";
import type { PollController } from "../shared/poll";
import { callCockpitTool } from "../shared/rpc";
import { store } from "../shared/store";
import {
  formatClock,
  getResourceData,
  getResourceError,
  getResourceTsLabel,
  toError,
  toLoading,
  toReady,
} from "../shared/types";

let pollCtrl: PollController | null = null;
let onOpenCaseCb: ((caseId: string) => void) | null = null;
let onOpenLinksCb: (() => void) | null = null;
let onLinkUpdatedCb: (() => void) | null = null;
let onOpenCatalogCb: (() => void) | null = null;
let onEnsureCatalogCb: (() => void) | null = null;
let onOpenCasesTabCb: ((caseId?: string) => void) | null = null;
let traceReqSeq = 0;
let lastTraceRenderSig = "";
let lastAgentsBodySig = "";
let lastRestingSig = "";

export function bindPulsePollController(ctrl: PollController) {
  pollCtrl = ctrl;
}

export function bindPulseCaseJump(onOpenCase: (caseId: string) => void) {
  onOpenCaseCb = onOpenCase;
}

export function bindPulseLinkCallbacks(cbs: { onOpenLinks: () => void; onLinkUpdated: () => void }) {
  onOpenLinksCb = cbs.onOpenLinks;
  onLinkUpdatedCb = cbs.onLinkUpdated;
}

export function bindPulseCatalogCallbacks(cbs: {
  onOpenCatalog: () => void;
  onEnsureCatalog: () => void;
  onOpenCases?: (caseId?: string) => void;
}) {
  onOpenCatalogCb = cbs.onOpenCatalog;
  onEnsureCatalogCb = cbs.onEnsureCatalog;
  onOpenCasesTabCb = cbs.onOpenCases || null;
}

export function renderPulseRestingCatalogBar() {
  const bar = document.getElementById("pulse-resting-catalog");
  if (!bar) return;
  const h = getResourceData(store.host);
  const solvers: any[] = Array.isArray(h?.solvers) ? h.solvers : [];
  if (!h || solvers.length > 0) {
    bar.hidden = true;
    if (bar.innerHTML) bar.innerHTML = "";
    lastRestingSig = "";
    return;
  }
  const parityData = getResourceData(store.parity);
  const cat = parityData?.asset_catalog;
  const casesData = getResourceData(store.cases);
  const wbFromParity = parityData?.latest_case_whitebox || null;
  const detailFallback = casesData?.detail;
  const tcFallback = detailFallback?.transparent_cards;
  const wb = wbFromParity || (detailFallback?.case_id
    ? {
        case_id: detailFallback.case_id,
        cards: {
          theory: Boolean(tcFallback?.theory?.available),
          assembly: Boolean(tcFallback?.assembly?.available),
          probes: Boolean(tcFallback?.probes?.available),
          plot_plan: Boolean(tcFallback?.plot_plan?.available),
        },
        lit_count: [tcFallback?.theory?.available, tcFallback?.assembly?.available, tcFallback?.probes?.available, tcFallback?.plot_plan?.available].filter(Boolean).length,
        roadmap_available: Boolean(detailFallback?.roadmap?.available),
      }
    : null);

  bar.hidden = false;
  const restSig = JSON.stringify({
    hasCat: Boolean(cat),
    tot: cat?.total_assets ?? 0,
    pc: cat?.promo_counts || null,
    delta: cat?.latest_delta?.case_id || "",
    added: cat?.latest_delta?.added_count || 0,
    wbCid: wb?.case_id || "",
    wbLit: wb?.lit_count || 0,
    wbRm: Boolean(wb?.roadmap_available),
  });
  if (restSig === lastRestingSig && bar.innerHTML) return;
  lastRestingSig = restSig;
  if (!cat) {
    bar.innerHTML = `
      <div class="rsc-row">
        <span class="pls-left">
          <span class="dot sm ok"></span>
          <span class="small truncate">静息态 · 正在聚合 7 池资产与白盒水位…</span>
        </span>
        <div class="rsc-actions">
          <button type="button" class="btn-ghost-xs" id="btn-resting-cases">2·算例 →</button>
          <button type="button" class="btn-ghost-xs" id="btn-resting-catalog">4·知识库 →</button>
        </div>
      </div>
    `;
  } else {
    const pc = cat.promo_counts || {};
    const delta = cat.latest_delta || {};
    const deltaStr = delta.case_id ? `近增 ${delta.case_id.split("_")[0]}+${delta.added_count || 0}` : "无近期增量";
    const wbCid = wb?.case_id ? String(wb.case_id) : "";
    const wbShort = wbCid ? wbCid.split("_")[0] : "";
    const wbLit = Number(wb?.lit_count || 0);
    const wbSummary = wbCid
      ? `<span class="rsc-wb small truncate" title="${esc(wbCid)}">近案 <strong>${esc(wbShort)}</strong> · 白盒 <strong class="${wbLit > 0 ? "c-ok" : ""}">${wbLit}/4</strong> · 路线图${wb.roadmap_available ? "已就绪" : "待生成"}</span>`
      : `<span class="rsc-wb small muted truncate">静息白盒待首个算例落盘</span>`;

    bar.innerHTML = `
      <div class="rsc-row">
        <span class="pls-left">
          <span class="dot sm ok"></span>
          <span class="small truncate"><strong>资产成长</strong> · 7 池 <strong>${cat.total_assets ?? 0}</strong></span>
        </span>
        <div class="meta-inline">
          <span><strong class="c-ok">${pc.PROMOTED ?? 0}</strong> 晋升</span>
          <span><strong class="c-warn">${pc.WATCH ?? 0}</strong> 观察</span>
          <span><strong>${pc.HELD ?? 0}</strong> 暂留</span>
          ${(pc.DEMOTED ?? 0) > 0 ? `<span><strong class="c-err">${pc.DEMOTED}</strong> 降级</span>` : ""}
          <span class="rsc-delta muted">· ${esc(deltaStr)}</span>
        </div>
      </div>
      <div class="rsc-row">
        ${wbSummary}
        <div class="rsc-actions">
          <button type="button" class="btn-ghost-xs" id="btn-resting-cases">2·算例 →</button>
          <button type="button" class="btn-ghost-xs" id="btn-resting-catalog">4·知识库 →</button>
        </div>
      </div>
    `;
  }
  document.getElementById("btn-resting-cases")?.addEventListener("click", () => {
    if (onOpenCasesTabCb) onOpenCasesTabCb(wb?.case_id || undefined);
    else if (wb?.case_id) onOpenCaseCb?.(wb.case_id);
  });
  document.getElementById("btn-resting-catalog")?.addEventListener("click", () => onOpenCatalogCb?.());
}

/* ==================== SVG DATA VISUALIZATIONS (100% HONEST) ==================== */

function smoothPath(pts: Array<[number, number]>): string {
  if (!pts.length) return "";
  if (pts.length === 1) return `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}`;
  let d = `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}`;
  for (let i = 1; i < pts.length; i++) {
    const [x0, y0] = pts[i - 1];
    const [x1, y1] = pts[i];
    const cx = ((x0 + x1) / 2).toFixed(1);
    d += ` C${cx},${y0.toFixed(1)} ${cx},${y1.toFixed(1)} ${x1.toFixed(1)},${y1.toFixed(1)}`;
  }
  return d;
}

function cpuToneVar(pct: number | null): string {
  if (pct === null || !Number.isFinite(pct)) return "var(--ok)";
  if (pct >= 95) return "var(--err)";
  if (pct >= 85) return "var(--warn)";
  return "var(--ok)";
}

function ramToneVar(pct: number | null): string {
  if (pct === null || !Number.isFinite(pct)) return "var(--chart-a)";
  if (pct >= 95) return "var(--err)";
  if (pct >= 88) return "var(--warn)";
  return "var(--chart-a)";
}

function buildDualChartSvg(cpuPts: number[], ramPts: number[]): string {
  const cleanC = cpuPts.filter((v) => Number.isFinite(v));
  const cleanR = ramPts.filter((v) => Number.isFinite(v));
  const n = cleanC.length;
  const nR = cleanR.length;
  const W = 360, H = 84, padL = 2, padR = 2, padT = 6, padB = 6;
  const cw = W - padL - padR, ch = H - padT - padB;
  const xAtC = (i: number) => (n <= 1 ? padL + cw : padL + (i / (n - 1)) * cw);
  const xAtR = (i: number) => (nR <= 1 ? padL + cw : padL + (i / (nR - 1)) * cw);
  const yAt = (v: number) => padT + ch - (Math.max(0, Math.min(100, Number.isFinite(v) ? v : 0)) / 100) * ch;

  const lastC = n > 0 ? cleanC[n - 1] : null;
  const lastR = nR > 0 ? cleanR[nR - 1] : null;
  const cpuColor = cpuToneVar(lastC);
  const ramColor = ramToneVar(lastR);

  const gridHtml = [0, 50, 100]
    .map((g) => {
      const y = yAt(g).toFixed(1);
      return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="currentColor" stroke-opacity="0.12" stroke-dasharray="2 3" vector-effect="non-scaling-stroke"/>`;
    })
    .join("");

  const defsHtml = `<defs>
      <linearGradient id="cpuGradV4" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="${cpuColor}" stop-opacity="0.28"/>
        <stop offset="100%" stop-color="${cpuColor}" stop-opacity="0.01"/>
      </linearGradient>
      <linearGradient id="ramGradV4" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="${ramColor}" stop-opacity="0.10"/>
        <stop offset="100%" stop-color="${ramColor}" stop-opacity="0.0"/>
      </linearGradient>
    </defs>`;

  if (n === 0 && nR === 0) {
    return `<div class="chart-wrap">
      <div class="chart-grid-box">
        <div class="chart-ticks mono small muted"><span>100%</span><span>50%</span><span>0%</span></div>
        <div class="chart-plot">
          <svg class="chart-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${defsHtml}${gridHtml}</svg>
          <div class="chart-empty small muted">暂无历史采样（等待遥测）</div>
        </div>
      </div>
      <div class="chart-footer mono small muted">0 次采样</div>
    </div>`;
  }

  const baseY = (padT + ch).toFixed(1);
  let ramSvg = "";
  let ramDotHtml = "";
  if (nR >= 2) {
    const rCoords: Array<[number, number]> = cleanR.map((v, i) => [xAtR(i), yAt(v)]);
    const rPath = smoothPath(rCoords);
    const rArea = `${rPath} L${xAtR(nR - 1).toFixed(1)},${baseY} L${padL},${baseY} Z`;
    ramSvg = `<path d="${rArea}" fill="url(#ramGradV4)"/>
    <path d="${rPath}" fill="none" stroke="${ramColor}" stroke-width="1.5" stroke-dasharray="3 2.5" opacity="0.88" vector-effect="non-scaling-stroke"/>`;
  }
  if (nR >= 1) {
    const rx = (xAtR(nR - 1) / W) * 100;
    const ry = (yAt(cleanR[nR - 1]) / H) * 100;
    ramDotHtml = `<span class="chart-dot chart-dot-ram" style="left:${rx.toFixed(2)}%;top:${ry.toFixed(2)}%;background:${ramColor}" title="内存 ${cleanR[nR - 1].toFixed(0)}%"></span>`;
  }

  let cpuSvg = "";
  let cpuDotHtml = "";
  if (n >= 2) {
    const cCoords: Array<[number, number]> = cleanC.map((v, i) => [xAtC(i), yAt(v)]);
    const cPath = smoothPath(cCoords);
    const cArea = `${cPath} L${xAtC(n - 1).toFixed(1)},${baseY} L${padL},${baseY} Z`;
    cpuSvg = `<path d="${cArea}" fill="url(#cpuGradV4)"/>
    <path d="${cPath}" fill="none" stroke="${cpuColor}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>`;
  }
  if (n >= 1) {
    const cx = (xAtC(n - 1) / W) * 100;
    const cy = (yAt(cleanC[n - 1]) / H) * 100;
    cpuDotHtml = `<span class="chart-dot chart-dot-cpu" style="left:${cx.toFixed(2)}%;top:${cy.toFixed(2)}%;background:${cpuColor};box-shadow:0 0 0 4px color-mix(in srgb, ${cpuColor} 22%, transparent)" title="CPU ${cleanC[n - 1].toFixed(1)}%"></span>`;
  }

  const footerTxt = n > 0 ? `峰值 CPU ${Math.max(...cleanC).toFixed(0)}% · ${n} 次采样` : `CPU 暂无 · 内存 ${nR} 次采样`;

  return `<div class="chart-wrap">
    <div class="chart-grid-box">
      <div class="chart-ticks mono small muted"><span>100%</span><span>50%</span><span>0%</span></div>
      <div class="chart-plot">
        <svg class="chart-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
          ${defsHtml}
          ${gridHtml}
          ${ramSvg}
          ${cpuSvg}
        </svg>
        ${ramDotHtml}
        ${cpuDotHtml}
      </div>
    </div>
    <div class="chart-footer mono small muted">${footerTxt}</div>
  </div>`;
}

/** Honest dynamic-budget thread slot diagram (never fabricates per-core telemetry!). */
function buildBudgetSlotMatrix(budgetTotal: number, heavyConc: number, tpw: number, activeSolvers: number): string {
  const yielded = Math.min(32, Math.max(0, activeSolvers * 8));
  const usable = Math.min(32 - yielded, Math.max(0, budgetTotal));
  const renderBlock = (start: number, count: number, label: string) => {
    const cells = [];
    for (let i = 0; i < count; i++) {
      const idx = start + i;
      let cls = "cell";
      let tip = `槽位 ${idx + 1} · 系统预留`;
      if (idx < yielded) {
        cls = "cell yield";
        tip = `槽位 ${idx + 1} · 已被在跑求解器占用/礼让`;
      } else if (idx < yielded + usable) {
        cls = "cell avail";
        tip = `槽位 ${idx + 1} · 动态调度可派发 (${heavyConc}×${tpw})`;
      }
      cells.push(`<span class="${cls}" title="${tip}"></span>`);
    }
    return `<div class="core-group">
      <div class="core-lbl"><span>${label}</span><span class="mono muted">${count} 线程</span></div>
      <div class="core-cells">${cells.join("")}</div>
    </div>`;
  };
  return `<div class="core-matrix">
    ${renderBlock(0, 16, "P-Core ×8 拓扑槽位")}
    ${renderBlock(16, 16, "E-Core ×16 拓扑槽位")}
    <div class="core-legend mono small muted">
      <span><i class="lg-dot yield"></i>礼让占用 ${yielded}t</span>
      <span><i class="lg-dot avail"></i>可派预算 ${usable}t</span>
      <span><i class="lg-dot"></i>系统预留</span>
    </div>
  </div>`;
}

function buildDonutSvg(usedPct: number, centerTop: string, centerSub: string): string {
  const r = 24, c = 2 * Math.PI * r;
  const clamped = Math.max(0, Math.min(100, usedPct));
  const offset = c * (1 - clamped / 100);
  const stroke = clamped > 88 ? "var(--warn)" : "var(--chart-a)";
  return `<svg class="donut-svg" viewBox="0 0 64 64">
    <circle cx="32" cy="32" r="${r}" fill="none" stroke="currentColor" stroke-opacity="0.10" stroke-width="5.5"/>
    <circle class="donut-arc" cx="32" cy="32" r="${r}" fill="none" stroke="${stroke}" stroke-width="5.5"
      stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}" stroke-linecap="round" transform="rotate(-90 32 32)"/>
    <text x="32" y="30" text-anchor="middle" fill="currentColor" font-size="11.5" font-weight="700" font-family="ui-monospace,monospace">${esc(centerTop)}</text>
    <text x="32" y="41" text-anchor="middle" fill="currentColor" opacity="0.72" font-size="9">${esc(centerSub)}</text>
  </svg>`;
}

/* ==================== PERSISTENT BANNER + BLUF ==================== */

export function renderStatusBanner() {
  const el = document.getElementById("error-bar");
  if (!el) return;
  const h = getResourceData(store.host);
  const err = getResourceError(store.host);
  const msg = err || (h && h.sys_probe_ok === false ? `系统探针降级：${h.sys_probe_err || "无法读取实时 CPU/进程"}` : "");
  const clientBuild = document.documentElement.dataset.buildId || "";
  const serverBuild = typeof h?.app_build_id === "string" ? h.app_build_id : "";
  const buildStale = Boolean(clientBuild && serverBuild && clientBuild !== serverBuild);
  if (!msg && !buildStale) {
    el.hidden = true;
    el.innerHTML = "";
    return;
  }
  el.hidden = false;
  if (!msg && buildStale) {
    el.innerHTML = `
      <span class="err-left"><span class="dot warn sm"></span><span class="truncate">检测到驾驶舱新版 (${esc(serverBuild)})，当前为旧缓存 (${esc(clientBuild)})</span></span>
      <button type="button" class="btn-ghost-xs" id="btn-reload-cockpit">一键刷新新版</button>
    `;
    document.getElementById("btn-reload-cockpit")?.addEventListener("click", () => {
      try {
        window.location.reload();
      } catch {
        showToast("请关闭并重新打开侧栏「Itasca 驾驶舱」以加载新版");
      }
    });
    return;
  }
  const lastTs = getResourceTsLabel(store.host);
  const stale = lastTs ? `（上次成功 ${lastTs}）` : "";
  el.innerHTML = `
    <span class="err-left"><span class="dot err sm"></span><span class="truncate" title="${esc(msg)}">${esc(msg)}${esc(stale)}</span></span>
    <button type="button" class="btn-ghost-xs" id="btn-retry-host">重试</button>
  `;
  document.getElementById("btn-retry-host")?.addEventListener("click", () => {
    pollCtrl?.resetCircuitForManualRetry();
    void fetchHostStatus(true);
  });
}

export function renderBluf() {
  const bar = document.getElementById("bluf-text");
  const dot = document.getElementById("bluf-dot");
  const ts = document.getElementById("bluf-ts");
  if (!bar || !dot || !ts) return;
  const h = getResourceData(store.host);
  const err = getResourceError(store.host);
  if (err && !h) {
    dot.className = "dot err";
    bar.textContent = "模拟机连接异常 · 请点击重试";
    return;
  }
  if (!h) {
    dot.className = "dot";
    bar.textContent = "正在连接模拟机 i9-13900K…";
    return;
  }
  if (err || h.sys_probe_ok === false) {
    const lastTs = getResourceTsLabel(store.host);
    dot.className = "dot warn";
    bar.textContent = `数据可能过期 (${lastTs || "未同步"}) · ${h.lock?.locked ? "L1 持锁" : "请重试"}`;
    ts.textContent = h.ts || "--:--:--";
    return;
  }
  const solversN = (h.solvers || []).length;
  const locked = Boolean(h.lock?.locked);
  const localAgentsActive = Number(h.agents?.active_count || 0);
  const scopeShort = h.lock?.scope ? String(h.lock.scope).split("/").pop()?.split("_")[0] : "";
  const cpuStr = h.cpu_pct !== null ? `${h.cpu_pct}%` : "N/A";
  if (solversN > 0) {
    dot.className = "dot live";
    bar.textContent = `${solversN} 个求解器满算 · ${locked ? `${scopeShort} 持锁 ${Math.round(h.lock.rem_min)}m` : "锁空闲"} · CPU ${cpuStr} · 可用 ${h.free_mem_gb}G`;
  } else if (locked) {
    dot.className = localAgentsActive > 0 ? "dot live" : "dot warn";
    const agTag = localAgentsActive > 0 ? ` · ${localAgentsActive} 代理活跃` : "";
    bar.textContent = `${scopeShort} 持锁待机 (剩 ${Math.round(h.lock.rem_min)}m)${agTag} · CPU ${cpuStr} · 可用 ${h.free_mem_gb}G`;
  } else if (localAgentsActive > 0) {
    dot.className = "dot live";
    bar.textContent = `${localAgentsActive} 个本地代理运行中 · CPU ${cpuStr} · 可用 ${h.free_mem_gb}G`;
  } else {
    dot.className = "dot ok";
    bar.textContent = `空闲就绪 (${h.budget?.max_heavy_conc}×${h.budget?.max_threads_per_worker}) · CPU ${cpuStr} · 可用 ${h.free_mem_gb}G`;
  }
  ts.textContent = h.ts || "--:--:--";
}

/* ==================== PERSISTENT PULSE VIEW (IN-PLACE PATCHING) ==================== */

function ensurePulseShell(): boolean {
  const pane = document.getElementById("pane-pulse");
  if (!pane) return false;
  const h = getResourceData(store.host);
  if (!h) {
    pane.dataset.mounted = "0";
    if (store.host.status === "fatal_error") {
      pane.innerHTML = `${buildFatalErrorCardHtml(store.host.error, "btn-retry-pulse")}
        <div class="card glass sec-row" style="margin-top:8px">
          <span class="small muted">${IC.link}可在「5·链路」查看 Mac 本地与 SSH 断链定界图</span>
          <button type="button" class="btn-action" id="btn-fatal-open-links">打开 5·链路 定位断点 →</button>
        </div>`;
      document.getElementById("btn-retry-pulse")?.addEventListener("click", () => {
        pollCtrl?.resetCircuitForManualRetry();
        void fetchHostStatus(true);
      });
      document.getElementById("btn-fatal-open-links")?.addEventListener("click", () => onOpenLinksCb?.());
    } else {
      pane.innerHTML = `<div class="bento">
        <div class="card span-7"><div class="skel skel-h"></div><div class="skel skel-chart"></div></div>
        <div class="card span-5"><div class="skel skel-h"></div><div class="skel skel-chart"></div></div>
        <div class="card span-5"><div class="skel skel-h"></div><div class="skel skel-line"></div></div>
        <div class="card span-3"><div class="skel skel-h"></div><div class="skel skel-line"></div></div>
        <div class="card span-4"><div class="skel skel-h"></div><div class="skel skel-line"></div></div>
      </div>`;
    }
    return false;
  }
  if (pane.dataset.mounted === "1") return true;
  pane.dataset.mounted = "1";
  pane.innerHTML = `
    <div class="hero-strip">
      <div class="hero-card" id="hero-cpu-card">
        <span class="hero-lbl">${IC.pulse}CPU 负载</span>
        <span class="hero-val" id="h-cpu-val">--</span>
        <span class="hero-sub" id="h-cpu-sub">32 逻辑核心</span>
      </div>
      <div class="hero-card" id="hero-mem-card">
        <span class="hero-lbl">${IC.mem}可用内存</span>
        <span class="hero-val" id="h-mem-val">--</span>
        <span class="hero-sub" id="h-mem-sub">--</span>
      </div>
      <div class="hero-card" id="hero-budget-card">
        <span class="hero-lbl">${IC.threads}调度预算</span>
        <span class="hero-val" id="h-budget-val">--</span>
        <span class="hero-sub" id="h-budget-sub">--</span>
      </div>
      <button type="button" class="hero-card" id="hero-lock-card" disabled>
        <span class="hero-lbl">${IC.lock}L1 锁与求解器</span>
        <span class="hero-val" id="h-lock-val">--</span>
        <span class="hero-sub" id="h-lock-sub">--</span>
      </button>
    </div>

    <div class="bento">
      <div class="card span-12 agent-board" id="p-agents-card" hidden>
        <div class="sec-row" style="margin-bottom:6px">
          <span class="sec-title"><span class="dot sm" id="p-agents-dot"></span>Agent 编排实况</span>
          <div class="inline-pills">
            <span class="pill" id="p-agents-badge">--</span>
            <select class="agent-select small" id="p-agents-select" aria-label="选择主代理会话" hidden></select>
            <button type="button" class="btn-ghost-xs" id="btn-toggle-trace" aria-expanded="false">展开全量时间线</button>
          </div>
        </div>
        <div id="p-agents-body"></div>
        <button type="button" id="p-trace-summary" class="trace-summary-strip" aria-expanded="false" hidden></button>
        <div id="p-trace-timeline" class="trace-panel" hidden></div>
      </div>

      <div class="card span-12" id="p-proc-card">
        <div class="sec-row">
          <span class="sec-title">${IC.server}<span id="p-proc-title">引擎端口状态</span></span>
          <div class="inline-pills">
            <span class="pill" id="p-9011">9011 FLAC3D</span>
            <span class="pill" id="p-9012">9012 PFC3D</span>
          </div>
        </div>
        <div id="p-proc-table" class="tbl-scroll"></div>
      </div>
    </div>

    <div class="zone-divider">资源与算力监控</div>
    <div class="bento">
      <div class="card span-7">
        <div class="sec-row" style="margin-bottom:6px">
          <span class="sec-title">${IC.pulse}算力走势</span>
          <div class="inline-pills small">
            <span id="p-cpu-legend" style="color:var(--ok)">● CPU <span id="p-cpu">--</span></span>
            <span id="p-ram-legend" style="color:var(--chart-a)">┈ 内存 <span id="p-ram">--</span></span>
          </div>
        </div>
        <div id="p-chart"></div>
      </div>

      <div class="card span-5">
        <div class="sec-row" style="margin-bottom:6px">
          <span class="sec-title">${IC.threads}线程预算矩阵</span>
          <span class="pill p-ok" id="p-budget-pill" title="基于实时可用内存与在跑求解器动态计算的重算例并发上限">--</span>
        </div>
        <div id="p-matrix"></div>
      </div>

      <div class="card span-5">
        <div class="sec-row" style="margin-bottom:6px">
          <span class="sec-title">${IC.mem}内存分配构成</span>
          <span class="small" id="p-mem-head">--</span>
        </div>
        <div class="stack-bar-gpu">
          <div id="mb-solver" class="bar-gpu" style="background:var(--ok)"></div>
          <div id="mb-mcp" class="bar-gpu" style="background:var(--chart-a)"></div>
          <div id="mb-sys" class="bar-gpu" style="background:var(--chart-ref)"></div>
        </div>
        <div class="legend-grid small" id="p-mem-legend"></div>
      </div>

      <div class="card span-3 disk-card">
        <div id="p-donut">${buildDonutSvg(0, "--", "GiB 余")}</div>
        <div class="disk-meta">
          <div class="sec-title">${IC.disk}模拟机存储</div>
          <div class="small muted" id="p-disk-sub">--</div>
          <div class="inline-pills" style="margin-top:4px" id="p-disk-pills"></div>
        </div>
      </div>

      <div class="card span-4">
        <div class="sec-row">
          <span class="sec-title">${IC.lock}锁状态与基座</span>
          <span class="pill" id="p-git-pill">--</span>
        </div>
        <div class="sec-row" style="margin-top:6px">
          <span class="small" id="p-lock-owner" style="font-weight:600">--</span>
          <span class="small muted" id="p-lock-rem">--</span>
        </div>
        <div class="bar-track" style="margin-top:5px"><div id="p-lock-fill" class="bar-fill-gpu"></div></div>
        <div class="mono small muted truncate" style="margin-top:5px" id="p-git-subj"></div>
      </div>
    </div>

    <div class="zone-divider">链路与资产概览</div>
    <button type="button" class="pulse-link-strip" id="pulse-link-strip" title="查看 5·链路 实时架构拓扑">
      <span class="pls-left">
        <span class="dot sm ok" id="pls-dot"></span>
        ${IC.link}
        <span class="small truncate" id="pls-text">正在检测 MCP 链路…</span>
      </span>
      <span class="pls-cta small">5·链路 →</span>
    </button>
    <div class="card resting-summary-card" id="pulse-resting-catalog" hidden></div>
  `;
  return true;
}

export function patchPulseView() {
  if (!ensurePulseShell()) return;
  const h = getResourceData(store.host);
  if (!h) return;

  const solvers: any[] = Array.isArray(h.solvers) ? h.solvers : [];
  if (solvers.length === 0 && store.parity.status === "idle" && !store.parityInFlight) {
    onEnsureCatalogCb?.();
  }
  renderPulseRestingCatalogBar();

  const mp = h.mem_parts || { solver_gb: 0, mcp_gb: 0, sys_gb: 0, free_gb: h.free_mem_gb };
  const totMem = Math.max(1, Number(h.total_mem_gb || 64));
  const memUsedPct = Math.round(((totMem - h.free_mem_gb) / totMem) * 100);
  const b9011 = h.bridges?.["9011"]?.up;
  const b9012 = h.bridges?.["9012"]?.up;
  const lock = h.lock || { locked: false };
  const git = h.git || {};
  const b = h.budget || {};
  const dd = h.disk_d || { total_gb: 0, used_gb: 0, free_gb: 0, used_pct: 0 };
  const lockPct = lock.locked && lock.ttl_min > 0 ? Math.min(100, Math.round((lock.rem_min / lock.ttl_min) * 100)) : 100;

  const setText = (id: string, txt: string) => {
    const e = document.getElementById(id);
    if (e && e.textContent !== txt) e.textContent = txt;
  };
  // Patch 4-up Hero Telemetry Strip
  setText("h-cpu-val", h.cpu_pct !== null ? `${h.cpu_pct}%` : "N/A");
  setText("h-cpu-sub", solvers.length ? `${solvers.length} 个求解器运行中` : `${h.logical_cores || 32}t · 空闲`);
  const cpuValEl = document.getElementById("h-cpu-val");
  if (cpuValEl) {
    const cCls = h.cpu_pct !== null && h.cpu_pct >= 95 ? " c-err" : h.cpu_pct !== null && h.cpu_pct >= 85 ? " c-warn" : "";
    cpuValEl.className = `hero-val mono${cCls}`;
  }
  const hcCard = document.getElementById("hero-cpu-card");
  if (hcCard) hcCard.className = "hero-card";

  setText("h-mem-val", `${h.free_mem_gb} GB`);
  setText("h-mem-sub", `已用 ${memUsedPct}% · 总计 ${totMem}G`);
  const memValEl = document.getElementById("h-mem-val");
  if (memValEl) {
    const mCls = memUsedPct >= 95 ? " c-err" : memUsedPct >= 88 ? " c-warn" : "";
    memValEl.className = `hero-val mono${mCls}`;
  }
  const hmCard = document.getElementById("hero-mem-card");
  if (hmCard) hmCard.className = "hero-card";

  setText("h-budget-val", `${b.max_heavy_conc ?? 4}×${b.max_threads_per_worker ?? 8}`);
  setText("h-budget-sub", `可派 ${b.max_total_threads ?? 32}t · 模式 ${b.mode || "auto"}`);

  const lockScopeCase = lock.locked && lock.scope ? String(lock.scope).split("/").pop() || "" : "";
  setText("h-lock-val", lock.locked ? (lockScopeCase.split("_")[0] || "已持锁") : "空闲可写");
  setText("h-lock-sub", lock.locked ? `剩 ${Math.round(lock.rem_min)}m · 查看算例 →` : `${(h.fts_rows / 1000).toFixed(1)}K 条知识就绪`);
  const hlCard = document.getElementById("hero-lock-card") as HTMLButtonElement | null;
  if (hlCard) {
    hlCard.className = `hero-card${lock.locked ? " clickable" : ""}`;
    hlCard.disabled = !lockScopeCase;
    hlCard.dataset.jumpCase = lockScopeCase;
    hlCard.onclick = lockScopeCase ? () => onOpenCaseCb?.(lockScopeCase) : null;
  }

  // Patch 1-line clickable MCP link strip (jumps directly to 5·链路)
  const pls = document.getElementById("pulse-link-strip") as HTMLButtonElement | null;
  if (pls) {
    const lnk = store.link;
    const ov = String(lnk?.overall || "ok");
    const plsDot = document.getElementById("pls-dot");
    if (plsDot) plsDot.className = `dot sm ${ov === "fault" ? "err" : ov === "degraded" ? "warn" : "ok"}`;
    const tsLbl = lnk?.local?.tailscale?.label || "Tailscale";
    const v2 = lnk?.local?.v2_supervisor;
    const v2Tag = v2?.status === "online" ? ` · 19080 ${v2.ms}ms` : v2?.status === "offline" ? " · 19080 离线" : "";
    const sshRtt = lnk?.local?.ssh?.rtt_ms ?? h._meta?.probe_ms ?? "--";
    const sshMux = lnk?.local?.ssh?.mux_effective === "fallback_direct" ? "降级直连" : lnk?.local?.ssh?.mux_effective === "direct" ? "直连" : "Mux";
    const geoSha = lnk?.remote?.repos?.geolab?.head || h.repos?.geolab?.head || "";
    const statusHead = ov === "fault" ? "链路中断" : ov === "degraded" ? "链路降级" : "全链通路";
    setText(
      "pls-text",
      `${statusHead} · ${tsLbl}${v2Tag} · SSH ${sshMux} ${sshRtt}ms${geoSha ? ` · 主仓 ${geoSha}` : ""}`,
    );
    pls.className = `pulse-link-strip tone-${ov === "fault" ? "fault" : ov === "degraded" ? "warn" : "ok"}`;
    pls.onclick = () => onOpenLinksCb?.();
  }

  setText("p-cpu", h.cpu_pct !== null ? `${h.cpu_pct}%` : "不可用");
  setText("p-ram", `${memUsedPct}%`);
  const cpuLeg = document.getElementById("p-cpu-legend");
  if (cpuLeg) cpuLeg.style.color = cpuToneVar(h.cpu_pct);
  const ramLeg = document.getElementById("p-ram-legend");
  if (ramLeg) ramLeg.style.color = ramToneVar(memUsedPct);
  const ch = document.getElementById("p-chart");
  if (ch) ch.innerHTML = buildDualChartSvg(store.cpuHistory, store.ramHistory);

  setText("p-budget-pill", `建议 ${b.max_heavy_conc ?? 4}×${b.max_threads_per_worker ?? 8}`);
  const mx = document.getElementById("p-matrix");
  if (mx) {
    mx.innerHTML = buildBudgetSlotMatrix(
      Number(b.max_total_threads ?? 32),
      Number(b.max_heavy_conc ?? 4),
      Number(b.max_threads_per_worker ?? 8),
      Number(b.active_solvers ?? 0),
    );
  }

  setText("p-mem-head", `${h.free_mem_gb}G 可用 / ${totMem}G`);
  const pSol = (mp.solver_gb / totMem) * 100;
  const pMcp = (mp.mcp_gb / totMem) * 100;
  const pSys = (mp.sys_gb / totMem) * 100;
  const elSol = document.getElementById("mb-solver");
  const elMcp = document.getElementById("mb-mcp");
  const elSys = document.getElementById("mb-sys");
  if (elSol) elSol.style.transform = `translate3d(0,0,0) scaleX(${(pSol / 100).toFixed(4)})`;
  if (elMcp) elMcp.style.transform = `translate3d(${pSol.toFixed(2)}%,0,0) scaleX(${(pMcp / 100).toFixed(4)})`;
  if (elSys) elSys.style.transform = `translate3d(${(pSol + pMcp).toFixed(2)}%,0,0) scaleX(${(pSys / 100).toFixed(4)})`;
  const ml = document.getElementById("p-mem-legend");
  if (ml) {
    ml.innerHTML = `
      <span><i class="lg-dot" style="background:var(--ok)"></i>求解 ${mp.solver_gb}G</span>
      <span><i class="lg-dot" style="background:var(--chart-a)"></i>MCP ${mp.mcp_gb}G</span>
      <span><i class="lg-dot" style="background:var(--chart-ref)"></i>系统 ${mp.sys_gb}G</span>
      <span class="muted"><i class="lg-dot" style="background:var(--chart-idle)"></i>空闲 ${mp.free_gb}G</span>`;
  }

  const dn = document.getElementById("p-donut");
  if (dn) {
    const arc = dn.querySelector<SVGCircleElement>(".donut-arc");
    const texts = dn.querySelectorAll<SVGTextElement>("text");
    if (arc && texts.length >= 2) {
      const r = 24, c = 2 * Math.PI * r;
      const clamped = Math.max(0, Math.min(100, Number(dd.used_pct || 0)));
      arc.setAttribute("stroke", clamped > 88 ? "var(--warn)" : "var(--chart-a)");
      arc.style.strokeDashoffset = (c * (1 - clamped / 100)).toFixed(1);
      texts[0].textContent = `${Math.round(dd.free_gb)}`;
      texts[1].textContent = "GiB 余";
    }
  }
  setText("p-disk-sub", `${dd.used_gb} / ${dd.total_gb} GiB`);
  const dp = document.getElementById("p-disk-pills");
  if (dp) dp.innerHTML = `<span class="pill p-muted">知识库 ${h.fts_gb} GiB</span><span class="pill p-muted">${h.templates_count} 母版</span>`;

  const gp = document.getElementById("p-git-pill");
  if (gp) {
    gp.className = `pill ${git.ahead === 0 ? "p-ok" : "p-warn"}`;
    gp.textContent = `${git.head || "-"} ${git.ahead === 0 ? "已同步" : `待推 +${git.ahead}`}`;
  }
  const lo = document.getElementById("p-lock-owner");
  if (lo) {
    lo.className = `small ${lock.locked ? "c-warn" : "c-ok"}`;
    lo.textContent = lock.locked ? `持锁：${String(lock.scope || "").split("/").pop()}` : "空闲可写";
  }
  setText("p-lock-rem", lock.locked ? `剩 ${lock.rem_min}m` : `${(h.fts_rows / 1000).toFixed(1)}K 条知识`);
  const lf = document.getElementById("p-lock-fill");
  if (lf) {
    lf.className = `bar-fill-gpu ${lock.locked ? "bg-warn" : "bg-ok"}`;
    setScaleBar(lf, lockPct);
  }
  const gs = document.getElementById("p-git-subj");
  if (gs) {
    gs.textContent = git.subject || "lu/main 就绪";
    gs.title = git.subject || "";
  }

  const p11 = document.getElementById("p-9011");
  const p12 = document.getElementById("p-9012");
  if (p11) {
    p11.className = `pill ${b9011 ? "p-ok" : "p-muted"}`;
    p11.textContent = `● 9011 FLAC3D ${b9011 ? "在线" : "待机"}`;
  }
  if (p12) {
    p12.className = `pill ${b9012 ? "p-ok" : "p-muted"}`;
    p12.textContent = `● 9012 PFC3D ${b9012 ? "在线" : "待机"}`;
  }

  setText("p-proc-title", h.sys_probe_ok === false ? "进程探针不可用" : (solvers.length ? `正在运行的求解进程 (${solvers.length})` : "引擎端口状态"));
  const pt = document.getElementById("p-proc-table");
  if (pt) {
    pt.innerHTML = solvers.length
      ? `<table class="tbl mono" style="margin-top:6px"><thead><tr><th>求解进程</th><th class="r col-hide-sm">PID</th><th class="r">内存</th><th class="r">状态</th></tr></thead><tbody>` +
        solvers
          .map(
            (s) =>
              `<tr><td class="proc-name" title="${esc(s.name)} (PID ${s.pid})"><span class="proc-cell"><span class="dot live sm"></span><span class="proc-label">${esc(s.name)}</span></span></td><td class="r col-hide-sm">${s.pid}</td><td class="r">${Number(s.mem_mb).toFixed(1)} MB</td><td class="r c-ok">运行中</td></tr>`,
          )
          .join("") +
        `</tbody></table>`
      : "";
  }

  renderAgentsSection(h.agents);
}

function agentDotClass(st: string): string {
  if (st === "running") return "dot live sm";
  if (st === "scheduled") return "dot warn sm";
  return "dot sm";
}

function modelPillTone(modelName: string): string {
  const s = String(modelName || "").toLowerCase();
  if (s.includes("flash")) return "p-warn";
  if (s.includes("hydrogen")) return "p-ok";
  if (s.includes("neon") || s.includes("gpt") || s.includes("codex") || s.includes("astra") || s.includes("sol")) return "p-accent";
  return "p-muted";
}

function modelBarClass(modelName: string): string {
  const s = String(modelName || "").toLowerCase();
  if (s.includes("flash")) return "m-flash";
  if (s.includes("hydrogen")) return "m-hydro";
  if (s.includes("neon") || s.includes("gpt") || s.includes("codex") || s.includes("astra") || s.includes("sol")) return "m-neon";
  return "m-other";
}

function renderTraceTimeline(force = false) {
  const host = document.getElementById("p-trace-timeline");
  if (!host) return;
  if (!store.traceExpanded) {
    host.hidden = true;
    if (host.innerHTML) host.innerHTML = "";
    lastTraceRenderSig = "";
    return;
  }
  host.hidden = false;

  const st = store.traceTimeline;
  const tlRaw = getResourceData(st);
  const renderSig = JSON.stringify({
    s: st.status,
    e: st.status === "fatal_error" ? st.error : "",
    rid: tlRaw?.root_id || "",
    turns: tlRaw?.total_turns || 0,
    lanes: Array.isArray(tlRaw?.lanes) ? tlRaw.lanes.length : 0,
    spans: Array.isArray(tlRaw?.remote_spans) ? tlRaw.remote_spans.length : 0,
    mks: Array.isArray(tlRaw?.lineage_markers) ? tlRaw.lineage_markers.length : 0,
    wall: tlRaw?.total_wall_s || 0,
    tMax: tlRaw?.t_max_ms || 0,
    mode: store.traceViewMode,
    det: store.traceStoryDetail,
    zoom: store.traceZoom,
    sel: store.traceSelectedKey,
  });
  if (!force && renderSig === lastTraceRenderSig && host.innerHTML) return;
  lastTraceRenderSig = renderSig;
  const prevScrollLeft = host.querySelector<HTMLElement>(".trace-scroll")?.scrollLeft || 0;

  if (st.status === "loading" && !tlRaw) {
    host.innerHTML = `<div class="small muted">正在解析本地 conversations SQLite 与时钟校准…</div>`;
    return;
  }
  if (st.status === "fatal_error") {
    host.innerHTML = `<div class="small c-err">时间线加载失败：${esc(st.error)}</div>`;
    return;
  }
  const tl = tlRaw;
  if (!tl || tl.ok === false) {
    host.innerHTML = `<div class="small muted">${esc(tl?.error || "暂无时间线数据")}</div>`;
    return;
  }

  const lanes: any[] = Array.isArray(tl.lanes) ? tl.lanes : [];
  const links: any[] = Array.isArray(tl.span_links) ? tl.span_links : [];
  const remoteSpans: any[] = Array.isArray(tl.remote_spans) ? tl.remote_spans : [];
  const lineageMarkers: any[] = Array.isArray(tl.lineage_markers) ? tl.lineage_markers : [];
  const tMin = Number(tl.t_min_ms || 0);
  const tMax = Number(tl.t_max_ms || tMin + 1000);
  const spanWindow = Math.max(1000, tMax - tMin);
  const cal = tl.clock_calibration || {};
  const offMs = typeof cal.clock_offset_ms === "number" && Number.isFinite(cal.clock_offset_ms) ? cal.clock_offset_ms : null;
  const calBadge = offMs !== null
    ? `<span class="pill p-ok" title="Mac↔Win 时钟偏移已校准">Δt ${offMs >= 0 ? "+" : ""}${offMs}ms</span>`
    : `<span class="pill p-muted" title="19080 /health 暂未提供 server_epoch_ms">时钟未校准</span>`;

  const zoomBtns = store.traceViewMode === "gantt"
    ? ([1, 2, 4] as const)
        .map((z) => `<button type="button" class="trace-zoom-btn${store.traceZoom === z ? " active" : ""}" data-trace-zoom="${z}">${z}×</button>`)
        .join("")
    : `
      <div class="trace-mode-group">
        <button type="button" class="trace-zoom-btn${!store.traceStoryDetail ? " active" : ""}" data-story-detail="compact">精简</button>
        <button type="button" class="trace-zoom-btn${store.traceStoryDetail ? " active" : ""}" data-story-detail="detail">含动作</button>
      </div>
    `;
  const modeBtns = `
    <div class="trace-mode-group">
      <button type="button" class="trace-zoom-btn${store.traceViewMode === "story" ? " active" : ""}" data-trace-mode="story">叙事图</button>
      <button type="button" class="trace-zoom-btn${store.traceViewMode === "gantt" ? " active" : ""}" data-trace-mode="gantt">甘特图</button>
    </div>
  `;

  const canvasMinPct = store.traceZoom * 100;
  const pctLeft = (tsMs: number) => Math.max(0, Math.min(99, ((tsMs - tMin) / spanWindow) * 100));
  const pctWidth = (sMs: number, eMs: number) => Math.max(0.8, Math.min(100, ((Math.max(sMs, eMs) - sMs) / spanWindow) * 100));
  const tMid = tMin > 0 && tMax > tMin ? Math.round((tMin + tMax) / 2) : tMin;
  const cycleFlow: any[] = Array.isArray(tl.cycle_flow) ? tl.cycle_flow : [];
  const loopRounds = Math.max(1, Number(tl.loop_rounds || 1));

  const itemByKey = new Map<string, { kind: "turn" | "span" | "narrative_group" | "link" | "fork" | "return" | "cycle" | "remote" | "marker"; lane: any; item: any }>();

  const lanesHtml = lanes.length
    ? lanes
        .map((lane) => {
          const depth = Number(lane.depth || 0);
          const indentPx = Math.min(36, depth * 12);
          const mLabel = lane.current_model
            ? `${lane.current_model}${lane.current_effort ? ` (${lane.current_effort})` : ""}`
            : (lane.model_opt || "inherit");
          const mCls = modelPillTone(mLabel);
          const turns: any[] = Array.isArray(lane.turns) ? lane.turns : [];
          const spans: any[] = Array.isArray(lane.spans) ? lane.spans : [];
          const laneLinks = links.filter((lnk) => lnk.from_lane_id === lane.id && lnk.kind === "schedule");
          const laneForks = links.filter((lnk) => lnk.kind === "subagent" && (lnk.from_lane_id === lane.id || lnk.to_lane_id === lane.id));
          const laneReturns = links.filter((lnk) => lnk.kind === "subagent_return" && (lnk.from_lane_id === lane.id || lnk.to_lane_id === lane.id));

          const bars: string[] = [];
          const lifeStart = Number(lane.start_ts_ms || 0);
          const lifeEnd = Number(lane.end_ts_ms || lifeStart);
          if (lifeStart > 0 && tMax > tMin) {
            const ll = pctLeft(lifeStart);
            const lw = Math.max(1.5, pctWidth(lifeStart, lifeEnd));
            bars.push(`<div class="trace-life${depth > 0 ? " sub" : ""}" style="left:${ll.toFixed(2)}%;width:${lw.toFixed(2)}%" title="生命周期 ${formatClock(lifeStart)}→${formatClock(lifeEnd)} (${lane.duration_s || 0}s)"></div>`);
          }
          turns.forEach((t, idx) => {
            const key = `turn:${lane.id}:${t.turn_idx ?? idx}`;
            itemByKey.set(key, { kind: "turn", lane, item: t });
            const l = pctLeft(Number(t.start_ts_ms || tMin));
            const w = pctWidth(Number(t.start_ts_ms || tMin), Number(t.end_ts_ms || tMin));
            const sel = store.traceSelectedKey === key ? " selected" : "";
            const title = `Turn #${t.turn_idx} · ${t.model_label || t.model} · TTFT ${t.ttft_s}s + Stream ${t.stream_s}s = ${t.llm_total_s}s`;
            bars.push(
              `<button type="button" class="trace-bar ${modelBarClass(t.model_label || t.model)}${sel}" data-trace-key="${esc(key)}" style="left:${l.toFixed(2)}%;width:${w.toFixed(2)}%" title="${esc(title)}" aria-label="${esc(title)}"></button>`,
            );
          });
          spans.forEach((sp, idx) => {
            const key = `span:${lane.id}:${sp.call_id || idx}`;
            itemByKey.set(key, { kind: "span", lane, item: sp });
            const l = pctLeft(Number(sp.start_ts_ms || tMin));
            const w = pctWidth(Number(sp.start_ts_ms || tMin), Number(sp.end_ts_ms || tMin));
            const sel = store.traceSelectedKey === key ? " selected" : "";
            const title = `${sp.tool_name}: ${sp.summary || ""} (${sp.duration_ms || 0}ms)`;
            bars.push(
              `<button type="button" class="trace-bar t-span${sel}" data-trace-key="${esc(key)}" style="left:${l.toFixed(2)}%;width:${w.toFixed(2)}%" title="${esc(title)}" aria-label="${esc(title)}"></button>`,
            );
          });
          laneLinks.forEach((lnk, idx) => {
            const key = `link:${lane.id}:${lnk.call_id || idx}`;
            itemByKey.set(key, { kind: "link", lane, item: lnk });
            const l = pctLeft(Number(lnk.ts_ms || tMin));
            bars.push(
              `<button type="button" class="trace-link-dot" data-trace-key="${esc(key)}" style="left:${l.toFixed(2)}%" title="定时巡检 Span Link: ${esc(lnk.summary || "schedule")}" aria-label="定时巡检 Span Link"></button>`,
            );
          });
          laneForks.forEach((lnk, idx) => {
            if (!lnk.ts_ms) return;
            const key = `fork:${lane.id}:${lnk.to_lane_id || idx}`;
            itemByKey.set(key, { kind: "fork", lane, item: lnk });
            const l = pctLeft(Number(lnk.ts_ms));
            const sel = store.traceSelectedKey === key ? " selected" : "";
            const title = `子代理叉出 ↘ ${lnk.summary || ""} · ${formatClock(lnk.ts_ms)}`;
            bars.push(
              `<button type="button" class="trace-fork-dot${sel}" data-trace-key="${esc(key)}" style="left:${l.toFixed(2)}%" title="${esc(title)}" aria-label="${esc(title)}">↘</button>`,
            );
          });
          laneReturns.forEach((lnk, idx) => {
            if (!lnk.ts_ms) return;
            const key = `ret:${lane.id}:${lnk.from_lane_id || idx}`;
            itemByKey.set(key, { kind: "return", lane, item: lnk });
            const l = pctLeft(Number(lnk.ts_ms));
            const sel = store.traceSelectedKey === key ? " selected" : "";
            const title = `子代理归来 ↗ ${lnk.summary || ""} · ${formatClock(lnk.ts_ms)}`;
            bars.push(
              `<button type="button" class="trace-ret-dot${sel}" data-trace-key="${esc(key)}" style="left:${l.toFixed(2)}%" title="${esc(title)}" aria-label="${esc(title)}">↗</button>`,
            );
          });

          const depthTag = depth > 0 ? `<span class="pill p-muted">L${depth}</span>` : `<span class="pill p-muted">主线</span>`;
          const laneEngTag = depth === 0 && lane.engine === "codex" ? `<span class="pill p-accent">Codex</span>` : "";
          const swTag = Number(lane.model_switches || 0) > 0 ? `<span class="pill p-warn">切模型×${lane.model_switches}</span>` : "";
          const lifeTag = lifeStart > 0
            ? `<span class="pill p-muted mono">${formatClock(lifeStart)}→${formatClock(lifeEnd)}${lane.duration_s ? ` (${lane.duration_s}s)` : ""}</span>`
            : "";
          return `<div class="trace-lane">
            <div class="trace-lane-lbl" style="padding-left:${indentPx}px">
              <div class="trace-lane-title">${depth > 0 ? `<span class="muted">↳</span>` : ""}${depthTag}${laneEngTag}<span>${esc(lane.title || lane.short_id)}</span></div>
              <div class="inline-pills">
                <span class="pill ${mCls}">${esc(mLabel)}</span>
                <span class="mono small muted">${turns.length}轮 · ${spans.length}步</span>
                ${lifeTag}
                ${swTag}
              </div>
            </div>
            <div class="trace-track" style="min-width:${canvasMinPct}%">${bars.join("")}</div>
          </div>`;
        })
        .join("")
    : `<div class="small muted">当前会话暂无可展示的泳道记录</div>`;

  const remoteLaneHtml = remoteSpans.length
    ? (() => {
        const rBars = remoteSpans
          .map((rsp, idx) => {
            const stMs = Number(rsp.calibrated_start_ms || rsp.start_epoch_ms || tMin);
            const enMs = Number(rsp.calibrated_end_ms || rsp.end_epoch_ms || stMs + Number(rsp.duration_ms || 1000));
            const modTag = String(rsp.geolab_module || "").trim();
            const key = `remote:${rsp.span_id || idx}`;
            itemByKey.set(key, {
              kind: "remote",
              lane: { title: "Windows 远端求解 (19080)" },
              item: { ...rsp, calibrated_start_ms: stMs, calibrated_end_ms: enMs },
            });
            const l = pctLeft(stMs);
            const w = pctWidth(stMs, enMs);
            const sel = store.traceSelectedKey === key ? " selected" : "";
            const title = `Win${modTag ? ` [${modTag}]` : ""} ${rsp.phase || "solve"} · ${Math.round((rsp.duration_ms || 0) / 1000)}s · ${rsp.status || ""}`;
            return `<button type="button" class="trace-bar m-hydro${sel}" data-trace-key="${esc(key)}" style="left:${l.toFixed(2)}%;width:${w.toFixed(2)}%" title="${esc(title)}" aria-label="${esc(title)}"></button>`;
          })
          .join("");
        const mods = Array.from(new Set(remoteSpans.map((r) => String(r.geolab_module || "").trim()).filter(Boolean)));
        return `<div class="trace-lane">
          <div class="trace-lane-lbl">
            <div class="trace-lane-title"><span class="pill p-ok">Win</span><span>模拟机求解 (${remoteSpans.length})</span></div>
            <div class="inline-pills">
              ${mods.map((m) => `<span class="pill p-muted">${esc(m)}</span>`).join("")}
              <span class="pill ${offMs !== null ? "p-ok" : "p-muted"}">${offMs !== null ? "时钟已校准" : "未校准"}</span>
            </div>
          </div>
          <div class="trace-track" style="min-width:${canvasMinPct}%">${rBars}</div>
        </div>`;
      })()
    : "";

  const markersLaneHtml = lineageMarkers.length
    ? (() => {
        const mBars = lineageMarkers
          .map((mk, idx) => {
            const ts = Number(mk.calibrated_ts_ms || mk.ts_ms || tMin);
            const key = `marker:${mk.event_id || idx}`;
            itemByKey.set(key, { kind: "marker", lane: { title: "后端小循环事件流 (lineage-events)" }, item: mk });
            const l = Math.max(4, Math.min(96, pctLeft(ts)));
            const sel = store.traceSelectedKey === key ? " selected" : "";
            const cls = mk.is_backjump ? "trace-marker backjump" : "trace-marker";
            const title = `${mk.badge} (${mk.event_type}) · ${mk.summary || ""}`;
            return `<button type="button" class="${cls}${sel}" data-trace-key="${esc(key)}" style="left:${l.toFixed(2)}%" title="${esc(title)}">${esc(mk.badge)}</button>`;
          })
          .join("");
        const backCnt = lineageMarkers.filter((m) => m.is_backjump).length;
        return `<div class="trace-lane">
          <div class="trace-lane-lbl">
            <div class="trace-lane-title"><span class="pill ${backCnt > 0 ? "p-err" : "p-ok"}">Loop</span><span>小循环事件 (${lineageMarkers.length})</span></div>
            <div class="inline-pills">
              ${backCnt > 0 ? `<span class="pill p-err">回跳 ×${backCnt}</span>` : `<span class="pill p-ok">0 回跳</span>`}
            </div>
          </div>
          <div class="trace-track" style="min-width:${canvasMinPct}%">${mBars}</div>
        </div>`;
      })()
    : "";

  const axisHtml = tMin > 0
    ? `<div class="trace-axis mono small">
        <span class="trace-axis-lbl muted">起止时间轴 · ↘ 分叉 · ↗ 归来 · ↺ 返工</span>
        <div class="trace-axis-ticks">
          <span>开始 ${formatClock(tMin)}</span>
          <span class="muted">中点 ${formatClock(tMid)}</span>
          <span>结束 ${formatClock(tMax)} (${tl.total_wall_s || 0}s)</span>
        </div>
      </div>`
    : "";
  const canvasBodyHtml = lanesHtml || remoteLaneHtml || markersLaneHtml ? `${axisHtml}${lanesHtml}${remoteLaneHtml}${markersLaneHtml}` : `<div class="small muted">当前会话暂无可展示的泳道记录</div>`;

  const isGuardianBranch = (lane: any): boolean => {
    if (!lane) return false;
    const txt = `${lane.type_name || ""} ${lane.role || ""} ${lane.title || ""}`;
    if ((String(lane.type_name || "").toLowerCase() === "browser" || /\bbrowser\b/i.test(txt)) && !/(?:sim[_-]?verifier|督察)/i.test(txt)) {
      return false;
    }
    if (lane.is_guardian === true || lane.track_role === "guardian") return true;
    if (String(lane.type_name || "").toLowerCase() === "main" || lane.is_sub === false) {
      return /(?:sim[_-]?verifier|guardian|verifier|patrol|督察|巡检|审查)/i.test(String(lane.role || ""));
    }
    return /(?:sim[_-]?verifier|guardian|verifier|patrol|督察|巡检|审查)/i.test(txt);
  };

  const humanAgentRole = (lane: any, fallback = ""): string => {
    const rawRole = String(lane?.role || lane?.title || fallback || "").trim();
    if (isGuardianBranch(lane)) return "常驻督察（sim_verifier）";
    if (/paper[_-]?extractor|zero-spoiler/i.test(`${lane?.type_name || ""} ${rawRole}`)) return "文献精拆专员";
    const mW = rawRole.match(/worker[-_ ]?([a-z0-9]+)/i);
    if (mW) {
      const tag = mW[1].toUpperCase();
      if (/flac3d/i.test(rawRole)) return `执行员-${tag}（FLAC3D 求解）`;
      if (/pfc3d/i.test(rawRole)) return `执行员-${tag}（PFC3D 求解）`;
      return `求解执行员-${tag}`;
    }
    return rawRole || "子代理";
  };

  const translateFailReasonZh = (obj: any): string => {
    const msg = String(obj?.error_message || obj?.summary || "");
    const ec = obj?.exit_code;
    const ecode = String(obj?.error_code || "");
    if (/has no attribute/i.test(msg)) return "Python 接口属性缺失（调用了不存在的 API）";
    if (/unterminated string|SyntaxError/i.test(msg)) return "脚本引号或 Python 语法转义错误";
    if (/Bad conversion of parameter/i.test(msg)) return "Itasca 命令参数类型或写法错误";
    if (/points are not properly ordered/i.test(msg)) return "建网圆柱点序非右手系报错";
    if (ec === 66) return "触发 <2s 语法/脚本秒杀拦截（fail-fast）";
    if (ec === 130) return "作业控制台卡死或被中断取消（EXIT 130）";
    if (ecode === "SOLVE_TIMEOUT") return "求解超出预设超时上限";
    if (ecode === "CORRUPT_SAV_MODAL") return "损坏 SAV 弹窗被秒杀拦截";
    return "模拟机执行失败";
  };

  const renderDetailInnerHtml = (picked: { kind: string; lane: any; item: any } | null | undefined): string => {
    if (!picked) return "";
    if (picked.kind === "turn") {
      const t = picked.item as TraceTurnMetric;
      const tok = t.tokens || { input_uncached: 0, input_cached: 0, output: 0, thinking: 0, total_out: 0 };
      return `<div class="mono">
        <strong>${esc(picked.lane.title)} · Turn #${t.turn_idx}</strong> (step ${t.last_step_index ?? "-"}) ·
        <span class="pill ${modelPillTone(t.model_label)}">${esc(t.model_label || t.model)}</span> ·
        TTFT <strong>${t.ttft_s}s</strong> + Stream <strong>${t.stream_s}s</strong> = <strong>${t.llm_total_s}s</strong> ·
        Tokens: unc=${tok.input_uncached} / cached=${tok.input_cached} / out=${tok.output} / think=${tok.thinking} (Σout=${tok.total_out}) ·
        ${formatClock(t.start_ts_ms)}–${formatClock(t.end_ts_ms)}
      </div>`;
    }
    if (picked.kind === "span") {
      const sp = picked.item as TraceStepSpan;
      return `<div class="mono">
        <strong>${esc(picked.lane.title)} · ${esc(sp.tool_name)}</strong> [${esc(sp.call_id)}] ·
        ${sp.model_label ? `<span class="pill ${modelPillTone(sp.model_label)}">${esc(sp.model_label)}</span> · ` : ""}
        耗时 <strong>${sp.duration_ms}ms</strong> · 原始动作：${esc(sp.summary || "")} · ${formatClock(sp.start_ts_ms)}–${formatClock(sp.end_ts_ms)}
      </div>`;
    }
    if (picked.kind === "narrative_group") {
      const grp = picked.item;
      const rawSteps: any[] = Array.isArray(grp.raw_steps) ? grp.raw_steps : [];
      const rows = rawSteps
        .map((rs) => `<div class="story-raw-item mono"><span>#${esc(String(rs.step_idx ?? "-"))}</span> · <span>${esc(rs.tool_name || "-")}</span> · <span>${Math.round(Number(rs.duration_ms || 0))}ms</span> · <span>${esc(rs.summary || "")}</span></div>`)
        .join("");
      return `<div>
        <div class="small"><strong>${esc(picked.lane.title || "")} · ${esc(grp.title_zh || "")}</strong>（共 ${grp.step_count || rawSteps.length} 步 · 累计 ${(Number(grp.duration_ms || 0) / 1000).toFixed(1)}s）</div>
        <div class="story-raw-list">${rows || `<div class="small muted">无原始命令明细</div>`}</div>
      </div>`;
    }
    if (picked.kind === "fork") {
      const lnk = picked.item;
      const child = picked.lane;
      return `<div class="mono">
        <strong>子代理叉出 ↘</strong> · 角色：${esc(child?.role || lnk.summary || "")} (${esc(child?.type_name || "-")}) ·
        模型：${esc(child?.current_model_label || child?.current_model || child?.model_opt || "inherit")} ·
        派发时间 ${formatClock(lnk.ts_ms || tMin)}
      </div>`;
    }
    if (picked.kind === "return") {
      const lnk = picked.item;
      const child = picked.lane;
      return `<div class="mono">
        <strong>${lnk.in_progress ? "伴随执行/巡检状态" : "子代理归来 ↗"}</strong> · ${esc(child?.role || lnk.summary || "")} ·
        耗时 <strong>${lnk.duration_s ?? 0}s</strong> · 最新原始动作：${esc(child?.latest_action || child?.focus || "-")}
      </div>`;
    }
    if (picked.kind === "cycle") {
      const cf = picked.item;
      return `<div class="mono">
        <strong>第 ${cf.round || 1} 轮 · ${esc(cf.label || "")}</strong> · ${esc(cf.detail || "")}${cf.ts_ms ? ` · ${formatClock(cf.ts_ms)}` : ""}
      </div>`;
    }
    if (picked.kind === "remote") {
      const rsp = picked.item as any;
      const calStart = Number(rsp.calibrated_start_ms || rsp.start_epoch_ms || tMin);
      const calEnd = Number(rsp.calibrated_end_ms || rsp.end_epoch_ms || calStart);
      const rawStr = rsp.start_epoch_ms && rsp.end_epoch_ms ? ` (Win ${formatClock(Number(rsp.start_epoch_ms))}–${formatClock(Number(rsp.end_epoch_ms))})` : "";
      const isErr = String(rsp.status || "").toUpperCase().match(/FAIL|CANCEL|TIMEOUT|ERR/);
      return `<div>
        <div class="mono">
          <strong>Win · ${rsp.geolab_module ? `[${esc(rsp.geolab_module)}] ` : ""}${esc(rsp.phase || "solve")}</strong>
          ${rsp.job_id ? ` · job=${esc(rsp.job_id)}` : ""}
          ${rsp.case_id ? ` · case=${esc(rsp.case_id)}` : ""} ·
          耗时 <strong>${Math.round(Number(rsp.duration_ms || 0))}ms</strong> ·
          状态 <strong>${esc(rsp.status || "")}</strong>${rsp.exit_code !== undefined && rsp.exit_code !== null ? ` (rc=${esc(String(rsp.exit_code))})` : ""} ·
          ${formatClock(calStart)}–${formatClock(calEnd)}${esc(rawStr)}
        </div>
        ${isErr || rsp.error_message ? `<div class="small" style="margin-top:4px;color:var(--err)"><strong>诊断原因：</strong>${esc(translateFailReasonZh(rsp))}${rsp.error_message ? ` — ${esc(rsp.error_message)}` : ""}${rsp.fail_fast_elapsed_s != null ? `（${esc(String(rsp.fail_fast_elapsed_s))}s 熔断）` : ""}</div>` : ""}
        ${rsp.log_tail ? `<pre class="story-raw-pre">${esc(rsp.log_tail)}</pre>` : ""}
      </div>`;
    }
    if (picked.kind === "link") {
      const lnk = picked.item;
      return `<div class="mono">
        <strong>定时巡检 Span Link</strong> · ${esc(picked.lane.title)} · ${esc(lnk.call_id || "")} · ${esc(lnk.summary || "")} · ${formatClock(lnk.ts_ms || tMin)}
      </div>`;
    }
    if (picked.kind === "marker") {
      const mk = picked.item;
      return `<div>
        <div class="mono">
          <strong>${esc(mk.event_type)}</strong> [${esc(mk.from_stage || "-")}→${esc(mk.to_stage || "-")}] ·
          ${mk.is_backjump ? `<span class="pill p-err">小循环回跳</span> · ` : ""}
          ${mk.job_id ? `job=${esc(mk.job_id)} · ` : ""}
          ${mk.error_code ? `code=${esc(mk.error_code)} · ` : ""}
          ${mk.exit_code !== undefined && mk.exit_code !== null ? `rc=${esc(String(mk.exit_code))} · ` : ""}
          ${mk.ts_ms ? formatClock(Number(mk.calibrated_ts_ms || mk.ts_ms)) : ""}
        </div>
        ${(mk.is_backjump || mk.error_message) ? `<div class="small" style="margin-top:4px;color:${mk.is_backjump ? "var(--err)" : "var(--fg2)"}"><strong>具体原因：</strong>${esc(translateFailReasonZh(mk))}${mk.error_message ? ` — ${esc(mk.error_message)}` : esc(mk.summary || "")}${mk.fail_fast_elapsed_s != null ? `（耗时 ${esc(String(mk.fail_fast_elapsed_s))}s）` : ""}</div>` : `<div class="small muted" style="margin-top:3px">${esc(mk.summary || "")}</div>`}
        ${mk.log_tail ? `<pre class="story-raw-pre">${esc(mk.log_tail)}</pre>` : ""}
      </div>`;
    }
    return "";
  };

  const storyHtml = (() => {
    const laneById = new Map<string, any>(lanes.map((l) => [l.id, l]));
    const rootLane = lanes[0] || null;
    const rootHadNeon = lanes.some((l) =>
      /(?:neon)/i.test(String(l.current_model || "")) ||
      (Array.isArray(l.turns) && l.turns.some((t: any) => /neon/i.test(String(t.model_label || t.model || ""))))
    );
    const hasModelDowngrade = lanes.some((l) => {
      const mLow = String(l.current_model || "").toLowerCase();
      if (mLow.includes("flash")) return true;
      const turns: any[] = Array.isArray(l.turns) ? l.turns : [];
      return turns.some((t) => /flash/i.test(String(t.model_label || t.model || "")));
    });
    const stageHuman: Record<string, string> = {
      INTAKE: "吸收旧砖与经验",
      "PIPE:THEORY": "流水线 · 理论推导",
      "PIPE:ASSEMBLE": "流水线 · 脚本装配",
      "PIPE:PLOT": "流水线 · 出图计划",
      "PIPE:ROADMAP": "流水线 · 路线图",
      SUBMIT: "提交模拟机求解",
      SILVER: "试算晋升 SILVER",
      RENDER_OK: "原生渲染完成",
      CLOSEOUT: "M7 结案整合",
      VERIFY_OK: "预检门禁通过",
    };

    type StoryEv = {
      ts: number;
      order: number;
      kind: "start" | "turn" | "fork" | "return" | "action" | "remote" | "stage" | "loop_back" | "end";
      col: number;
      fromCol?: number;
      toCol?: number;
      laneId?: string;
      isGuardian?: boolean;
      title: string;
      sub: string;
      badge?: string;
      badgeCls?: string;
      key: string;
      inspectKind: "turn" | "span" | "narrative_group" | "link" | "fork" | "return" | "cycle" | "remote" | "marker";
      inspectLane: any;
      inspectItem: any;
    };

    const rawEvs: StoryEv[] = [];
    let seqOrd = 0;

    // Pre-allocate 4 semantic track columns: 0=main, 1=guardian (permanently reserved), 2..3=ordinary workers
    const laneAllocatedCol = new Map<string, number>();
    if (rootLane?.id) laneAllocatedCol.set(rootLane.id, 0);
    const busyCols = new Set<number>([0, 1]);
    const sortedLinks = [...links].sort((a, b) => {
      const ta = Number(a.in_progress ? tMax || Number.MAX_SAFE_INTEGER : a.ts_ms || 0);
      const tb = Number(b.in_progress ? tMax || Number.MAX_SAFE_INTEGER : b.ts_ms || 0);
      return ta - tb;
    });
    for (const lnk of sortedLinks) {
      if (lnk.kind === "subagent" && lnk.to_lane_id) {
        const child = laneById.get(lnk.to_lane_id);
        if (isGuardianBranch(child)) {
          laneAllocatedCol.set(lnk.to_lane_id, 1);
        } else {
          let picked = [2, 3].find((c) => !busyCols.has(c));
          if (picked === undefined) {
            picked = Number(child?.depth || 1) % 2 === 0 ? 3 : 2;
          }
          laneAllocatedCol.set(lnk.to_lane_id, picked);
          busyCols.add(picked);
        }
      } else if (lnk.kind === "subagent_return" && lnk.from_lane_id && !lnk.in_progress) {
        const prevCol = laneAllocatedCol.get(lnk.from_lane_id);
        if (prevCol && prevCol >= 2) busyCols.delete(prevCol);
      }
    }
    const firstRealAction = (lane: any): string => {
      const sp = (Array.isArray(lane?.spans) ? lane.spans : []).find((s: any) => s.kind !== "steps" && s.summary);
      return String(sp?.summary || "");
    };
    const nearestActionAt = (lane: any, tsMs: number): string => {
      const grps: any[] = Array.isArray(lane?.narrative_groups) ? lane.narrative_groups : [];
      let bestZh = "";
      let bestDist = Infinity;
      for (const g of grps) {
        const d = Math.abs(Number(g.start_ts_ms || 0) - tsMs);
        if (d < bestDist) {
          bestDist = d;
          bestZh = String(g.title_zh || "");
        }
      }
      if (bestDist <= 180_000 && bestZh) return bestZh;
      const sps: any[] = Array.isArray(lane?.spans) ? lane.spans : [];
      let best = "";
      bestDist = Infinity;
      for (const s of sps) {
        if (!s?.summary || s.kind === "steps") continue;
        const d = Math.abs(Number(s.start_ts_ms || 0) - tsMs);
        if (d < bestDist) {
          bestDist = d;
          best = String(s.summary);
        }
      }
      return bestDist <= 180_000 ? best : "";
    };

    if (rootLane) {
      const rStart = Number(rootLane.start_ts_ms || tMin || 0);
      const rModel = rootLane.current_model
        ? `${rootLane.current_model}${rootLane.current_effort ? ` (${rootLane.current_effort})` : ""}`
        : "模型待定";
      const firstTurn = Array.isArray(rootLane.turns) && rootLane.turns.length > 0 ? rootLane.turns[0] : null;
      const startKey = firstTurn ? `turn:${rootLane.id}:${firstTurn.turn_idx ?? 0}` : "story:start";
      if (firstTurn) itemByKey.set(startKey, { kind: "turn", lane: rootLane, item: firstTurn });
      else itemByKey.set(startKey, { kind: "cycle", lane: rootLane, item: { round: 1, label: "开始", detail: rootLane.title, ts_ms: rStart } });
      const initActZh = String(rootLane.init_action_zh || firstRealAction(rootLane) || "");
      rawEvs.push({
        ts: rStart,
        order: seqOrd++,
        kind: "start",
        col: 0,
        laneId: rootLane.id,
        title: `主控总脑启动 · ${rootLane.title || rootLane.short_id}`,
        sub: `${rModel} · ${initActZh ? `起手：${initActZh} · ` : ""}共 ${rootLane.turns?.length || 0} 轮对话 / ${rootLane.spans?.length || 0} 步操作`,
        badge: rootLane.state === "running" ? "进行中" : "主线",
        badgeCls: rootLane.state === "running" ? "p-ok" : "p-accent",
        key: startKey,
        inspectKind: firstTurn ? "turn" : "cycle",
        inspectLane: rootLane,
        inspectItem: firstTurn || { round: 1, label: "开始", detail: rootLane.title, ts_ms: rStart },
      });

      const rootTurns: any[] = Array.isArray(rootLane.turns) ? rootLane.turns : [];
      let prevModel = rootTurns[0]?.model_label || rootTurns[0]?.model || "";
      for (let ti = 1; ti < rootTurns.length; ti++) {
        const t = rootTurns[ti];
        const mLbl = t.model_label || t.model || "";
        if (mLbl && prevModel && mLbl !== prevModel) {
          const tKey = `turn:${rootLane.id}:${t.turn_idx ?? ti}`;
          itemByKey.set(tKey, { kind: "turn", lane: rootLane, item: t });
          const nearAct = nearestActionAt(rootLane, Number(t.start_ts_ms || rStart));
          const isDowngrade = !/flash/i.test(prevModel) && /flash/i.test(mLbl);
          rawEvs.push({
            ts: Number(t.start_ts_ms || rStart),
            order: seqOrd++,
            kind: "turn",
            col: 0,
            laneId: rootLane.id,
            title: `主代理切换模型 · ${prevModel} → ${mLbl}`,
            sub: `${isDowngrade ? "⚠ 违规降模 Flash（inherit 子代理将同步继承此模型）· " : ""}${nearAct ? `当时进度：${nearAct} · ` : ""}Turn #${t.turn_idx} · 耗时 ${t.llm_total_s || 0}s`,
            badge: isDowngrade ? "⚠ 降模" : "切模型",
            badgeCls: isDowngrade ? "p-err" : "p-warn",
            key: tKey,
            inspectKind: "turn",
            inspectLane: rootLane,
            inspectItem: t,
          });
        }
        if (mLbl) prevModel = mLbl;
      }
    }

    for (let li = 0; li < links.length; li++) {
      const lnk = links[li];
      if (lnk.kind === "subagent") {
        const child = laneById.get(lnk.to_lane_id);
        const parent = laneById.get(lnk.from_lane_id);
        const isGuard = isGuardianBranch(child);
        const fromCol = laneAllocatedCol.get(lnk.from_lane_id) ?? Math.min(2, Math.max(0, Number(parent?.depth || 0)));
        const toCol = isGuard ? 1 : (laneAllocatedCol.get(lnk.to_lane_id) ?? 2);
        const cTitle = humanAgentRole(child, lnk.summary || "子代理");
        const cModel = child?.current_model
          ? `${child.current_model}${child.current_effort ? ` (${child.current_effort})` : ""}`
          : (child?.model_opt || "inherit");
        const isChildDowngraded = /flash/i.test(String(child?.current_model || ""));
        const childInit = String(child?.init_action_zh || child?.focus || firstRealAction(child) || "");
        const key = `fork:${lnk.from_lane_id}:${lnk.to_lane_id}`;
        itemByKey.set(key, { kind: "fork", lane: child || parent || rootLane || { title: "主线" }, item: lnk });
        rawEvs.push({
          ts: Number(lnk.ts_ms || child?.start_ts_ms || tMin || 0),
          order: seqOrd++,
          kind: "fork",
          col: toCol,
          fromCol,
          toCol,
          laneId: lnk.to_lane_id,
          isGuardian: isGuard,
          title: `派发子代理 ↘ ${cTitle}`,
          sub: `${cModel}${isChildDowngraded ? "（⚠ 降模）" : ""} · ${childInit || `执行 ${child?.turns?.length || 0} 轮 / ${child?.spans?.length || 0} 步`}`,
          badge: isChildDowngraded ? `⚠ 降模 · L${child?.depth || 1} 轨${toCol}` : isGuard ? `常驻督察 · L${child?.depth || 1} 轨1` : `L${child?.depth || 1} 轨${toCol}`,
          badgeCls: isChildDowngraded ? "p-err" : isGuard ? "p-ok" : (toCol === 2 ? "p-warn" : "p-accent"),
          key,
          inspectKind: "fork",
          inspectLane: child || parent || rootLane,
          inspectItem: lnk,
        });
      } else if (lnk.kind === "subagent_return") {
        const child = laneById.get(lnk.from_lane_id);
        const parent = laneById.get(lnk.to_lane_id);
        const isGuard = isGuardianBranch(child);
        const fromCol = isGuard ? 1 : (laneAllocatedCol.get(lnk.from_lane_id) ?? 2);
        const toCol = laneAllocatedCol.get(lnk.to_lane_id) ?? 0;
        const cTitle = humanAgentRole(child, lnk.summary || "子代理");
        const key = `ret:${lnk.from_lane_id}:${lnk.to_lane_id}`;
        itemByKey.set(key, { kind: "return", lane: child || rootLane || { title: "子代理" }, item: lnk });
        const durTxt = lnk.duration_s ? `${lnk.duration_s}s` : `${child?.duration_s || 0}s`;
        const childAct = String(child?.latest_action_zh || child?.latest_action || child?.focus || "");
        rawEvs.push({
          ts: Number(lnk.ts_ms || child?.end_ts_ms || tMax || 0),
          order: seqOrd++,
          kind: "return",
          col: lnk.in_progress ? fromCol : toCol,
          fromCol,
          toCol,
          laneId: lnk.from_lane_id,
          isGuardian: isGuard,
          title: lnk.in_progress
            ? (isGuard ? `${cTitle} 常驻伴随巡检中…` : `${cTitle} 仍在执行中…`)
            : `子代理归来 ↗ ${cTitle} 回到${toCol === 0 ? "主控" : `轨${toCol}`}`,
          sub: lnk.in_progress
            ? (childAct ? `当前正在：${childAct}（${child?.turns?.length || 0} 轮 / ${child?.spans?.length || 0} 步）` : "正在并行伴随执行")
            : `${childAct ? `最新进展：${childAct} · ` : ""}耗时 ${durTxt}（${child?.turns?.length || 0} 轮 / ${child?.spans?.length || 0} 步）`,
          badge: lnk.in_progress ? (isGuard ? "常驻巡检" : "运行中") : `耗时 ${durTxt}`,
          badgeCls: lnk.in_progress ? (isGuard ? "p-ok" : "p-accent") : "p-ok",
          key,
          inspectKind: "return",
          inspectLane: child || rootLane,
          inspectItem: lnk,
        });
      }
    }

    if (store.traceStoryDetail) {
      let totalActionNodes = 0;
      for (const lane of lanes) {
        const isGuard = isGuardianBranch(lane);
        const laneCol = lane.id === rootLane?.id ? 0 : (isGuard ? 1 : (laneAllocatedCol.get(lane.id) ?? 2));
        const laneTag = lane.id === rootLane?.id ? "主控" : humanAgentRole(lane, lane.short_id).slice(0, 14);
        const groups: any[] = Array.isArray(lane.narrative_groups) ? lane.narrative_groups : [];
        if (groups.length > 0) {
          const maxPerLane = lane.id === rootLane?.id ? 10 : 8;
          const sampled = groups.length <= maxPerLane
            ? groups
            : Array.from({ length: maxPerLane }, (_, idx) => groups[Math.min(groups.length - 1, Math.round((idx * (groups.length - 1)) / (maxPerLane - 1)))]);
          const seenGids = new Set<string>();
          for (const grp of sampled) {
            if (totalActionNodes >= 24) break;
            const gid = String(grp.group_id || `${lane.id}:${grp.start_ts_ms}`);
            if (seenGids.has(gid)) continue;
            seenGids.add(gid);
            totalActionNodes += 1;
            const gKey = `ng:${lane.id}:${gid}`;
            itemByKey.set(gKey, { kind: "narrative_group", lane, item: grp });
            const durSec = Math.round((Number(grp.duration_ms || 0) / 1000) * 10) / 10;
            const rawCount = Number(grp.step_count || grp.raw_steps?.length || 1);
            const firstRawTool = grp.raw_steps?.[0]?.tool_name || "tool";
            rawEvs.push({
              ts: Number(grp.start_ts_ms || tMin || 0),
              order: seqOrd++,
              kind: "action",
              col: laneCol,
              laneId: lane.id,
              isGuardian: isGuard,
              title: `[${laneTag}] ${String(grp.title_zh || "")}`,
              sub: `${rawCount > 1 ? `已合并 ${rawCount} 个同类碎步` : `工具 ${firstRawTool}`}${durSec > 0 ? ` · 耗时 ${durSec}s` : ""} · 点击展开原始命令`,
              badge: rawCount > 1 ? `合并×${rawCount}` : (grp.badge_zh || "动作"),
              badgeCls: isGuard ? "p-ok" : (rawCount > 1 ? "p-accent" : "p-muted"),
              key: gKey,
              inspectKind: "narrative_group",
              inspectLane: lane,
              inspectItem: grp,
            });
          }
        } else {
          // Fallback for minimal test mocks lacking narrative_groups
          const sps: any[] = Array.isArray(lane.spans) ? lane.spans : [];
          for (const sp of sps.slice(0, 6)) {
            if (totalActionNodes >= 24 || !sp?.summary || sp.kind === "steps" || sp.kind === "subagent_spawn") continue;
            totalActionNodes += 1;
            const sid = String(sp.span_id || `${lane.id}:${sp.step_idx}`);
            const aKey = `act:${lane.id}:${sid}`;
            itemByKey.set(aKey, { kind: "span", lane, item: sp });
            rawEvs.push({
              ts: Number(sp.start_ts_ms || tMin || 0),
              order: seqOrd++,
              kind: "action",
              col: laneCol,
              laneId: lane.id,
              isGuardian: isGuard,
              title: `[${laneTag}] ${String(sp.summary)}`,
              sub: `${sp.tool_name || sp.kind} · Step #${sp.step_idx ?? "-"}`,
              badge: "动作",
              badgeCls: "p-muted",
              key: aKey,
              inspectKind: "span",
              inspectLane: lane,
              inspectItem: sp,
            });
          }
        }
      }
    }

    for (let ri = 0; ri < remoteSpans.length; ri++) {
      const rsp = remoteSpans[ri];
      const stMs = Number(rsp.calibrated_start_ms || rsp.start_epoch_ms || tMin);
      const durS = Math.round(Number(rsp.duration_ms || 0) / 1000);
      const key = `remote:${rsp.span_id || ri}`;
      const modTag = String(rsp.geolab_module || "").trim();
      const isFailed = /(?:FAIL|CANCEL|TIMEOUT|ERR)/i.test(String(rsp.status || ""));
      const failDesc = isFailed
        ? `${translateFailReasonZh(rsp)}${rsp.error_message ? `：${String(rsp.error_message).slice(0, 72)}` : ""} · 点击展开日志`
        : `${rsp.case_id ? `算例 ${rsp.case_id.split("_")[0]} · ` : ""}耗时 ${durS}s · 状态 ${rsp.status || "OK"}`;
      itemByKey.set(key, { kind: "remote", lane: { title: "Windows 模拟机 (19080)" }, item: rsp });
      rawEvs.push({
        ts: stMs,
        order: seqOrd++,
        kind: "remote",
        col: 0,
        title: `⚡ 模拟机${modTag ? ` [${modTag}]` : ""} ${rsp.phase || "solve"}${isFailed ? " 失败" : ""}`,
        sub: failDesc,
        badge: rsp.status || "Win",
        badgeCls: isFailed ? "p-err" : "p-ok",
        key,
        inspectKind: "remote",
        inspectLane: { title: "Windows 模拟机" },
        inspectItem: rsp,
      });
    }

    for (let mi = 0; mi < lineageMarkers.length; mi++) {
      const mk = lineageMarkers[mi];
      const ts = Number(mk.calibrated_ts_ms || mk.ts_ms || tMin || 0);
      const key = `marker:${mk.event_id || mi}`;
      itemByKey.set(key, { kind: "marker", lane: { title: "内环事件" }, item: mk });
      if (mk.is_backjump) {
        const reasonTxt = mk.error_message
          ? `${translateFailReasonZh(mk)}：${String(mk.error_message).slice(0, 72)}`
          : (mk.summary || "门禁拦截");
        rawEvs.push({
          ts,
          order: seqOrd++,
          kind: "loop_back",
          col: 0,
          title: `触发返工循环 ↺ ${mk.badge || mk.event_type}`,
          sub: `${reasonTxt} · 从 ${mk.from_stage || "-"} 打回 ${mk.to_stage || "M3"} 重做（点击展开详情）`,
          badge: "返工 ↺",
          badgeCls: "p-err",
          key,
          inspectKind: "marker",
          inspectLane: { title: "内环事件" },
          inspectItem: mk,
        });
      } else {
        const hTitle = stageHuman[mk.badge] || mk.badge || mk.event_type;
        rawEvs.push({
          ts,
          order: seqOrd++,
          kind: "stage",
          col: 0,
          title: `${hTitle}`,
          sub: `${mk.summary || mk.event_type}${mk.to_stage ? ` · 到达 ${mk.to_stage}` : ""}`,
          badge: mk.badge || "STAGE",
          badgeCls: "p-muted",
          key,
          inspectKind: "marker",
          inspectLane: { title: "内环事件" },
          inspectItem: mk,
        });
      }
    }

    rawEvs.sort((a, b) => (a.ts - b.ts) || (a.order - b.order));

    // Group into Rounds (merge contiguous same-batch loop_back events <= 5s apart so we never spawn an empty 1-row round)
    const rounds: Array<{ roundNo: number; rows: StoryEv[]; hasLoopBack: boolean }> = [];
    let curRoundNo = 1;
    let curRows: StoryEv[] = [];
    for (let i = 0; i < rawEvs.length; i++) {
      const ev = rawEvs[i];
      curRows.push(ev);
      if (ev.kind === "loop_back") {
        let sameBatchBackjump = false;
        for (let j = i + 1; j < rawEvs.length; j++) {
          const probe = rawEvs[j];
          if (Math.abs(probe.ts - ev.ts) > 5_000) break;
          if (probe.kind === "stage") break;
          if (probe.kind === "loop_back") {
            sameBatchBackjump = true;
            break;
          }
        }
        if (!sameBatchBackjump) {
          rounds.push({ roundNo: curRoundNo, rows: curRows, hasLoopBack: true });
          curRoundNo += 1;
          curRows = [];
        }
      }
    }
    const roundTotal = Math.max(1, curRoundNo);

    if (rootLane) {
      const endTs = Number(tMax || rootLane.end_ts_ms || 0);
      const endKey = "story:end";
      const isRun = rootLane.state === "running" || lanes.some((l) => l.state === "running" || l.state === "scheduled");
      const endLbl = isRun ? "进行中" : "结束收口";
      itemByKey.set(endKey, {
        kind: "cycle",
        lane: rootLane,
        item: { round: roundTotal, label: endLbl, detail: `总耗时 ${tl.total_wall_s || 0}s`, ts_ms: endTs },
      });
      const endEv: StoryEv = {
        ts: endTs,
        order: seqOrd++,
        kind: "end",
        col: 0,
        title: isRun
          ? `● 正在执行中 · 已用时 ${tl.total_wall_s || 0}s`
          : `✓ 结束收口 · 总耗时 ${tl.total_wall_s || 0}s`,
        sub: `${lanes.length} 条线程 · ${roundTotal > 1 ? `经历 ${roundTotal - 1} 次返工循环` : "一次顺畅完成（0 返工）"}`,
        badge: isRun ? "运行中" : "已完成",
        badgeCls: isRun ? "p-accent" : "p-ok",
        key: endKey,
        inspectKind: "cycle",
        inspectLane: rootLane,
        inspectItem: { round: roundTotal, label: endLbl, detail: `总耗时 ${tl.total_wall_s || 0}s`, ts_ms: endTs },
      };
      curRows.push(endEv);
    }
    if (curRows.length > 0) {
      rounds.push({ roundNo: curRoundNo, rows: curRows, hasLoopBack: false });
    }

    if (!rounds.length) {
      return `<div class="small muted">当前会话暂无可展示的叙事时间线</div>`;
    }

    const colX = (c: number) => 10 + Math.max(0, Math.min(3, c)) * 14;
    const colColor = (c: number) => (c <= 0 ? "var(--accent)" : c === 1 ? "var(--ok)" : c === 2 ? "var(--warn)" : "#8b5cf6");
    const openByLane = new Map<string, number>();

    const renderRailSvg = (ev: StoryEv, isLastOverall: boolean): string => {
      const segs: string[] = [];
      const parts: string[] = [];
      const activeCols = new Set<number>([0]);
      for (const c of openByLane.values()) activeCols.add(c);
      const addSeg = (c: number, top: string, bottom: string) => {
        segs.push(`<span class="story-rail-seg" style="left:${colX(c) - 1}px;top:${top};bottom:${bottom};background:${colColor(c)}"></span>`);
      };

      if (ev.kind === "start") {
        addSeg(0, "50%", "0");
        parts.push(`<circle cx="10" cy="22" r="5" fill="var(--accent)" stroke="var(--bg)" stroke-width="1.5" />`);
      } else if (ev.kind === "end") {
        for (const c of activeCols) addSeg(c, "0", "50%");
        parts.push(`<circle cx="10" cy="22" r="5.5" fill="var(--ok)" stroke="var(--bg)" stroke-width="1.5" />`);
      } else if (ev.kind === "fork") {
        const xF = colX(ev.fromCol ?? 0);
        const xT = colX(ev.toCol ?? 2);
        for (const c of activeCols) addSeg(c, "0", "0");
        addSeg(ev.toCol ?? 2, "50%", "0");
        parts.push(`<path d="M ${xF} 22 C ${xF} 34, ${xT} 22, ${xT} 44" fill="none" stroke="${colColor(ev.toCol ?? 2)}" stroke-width="2.2" />`);
        parts.push(`<circle cx="${xF}" cy="22" r="3.5" fill="${colColor(ev.fromCol ?? 0)}" />`);
        parts.push(`<circle cx="${xT}" cy="33" r="4" fill="${colColor(ev.toCol ?? 2)}" stroke="var(--bg)" stroke-width="1.2" />`);
        if (ev.laneId) openByLane.set(ev.laneId, ev.toCol ?? 2);
      } else if (ev.kind === "return") {
        const xF = colX(ev.fromCol ?? 2);
        const xT = colX(ev.toCol ?? 0);
        const stillInProgress = Boolean(ev.inspectItem?.in_progress);
        if (!stillInProgress && ev.laneId) openByLane.delete(ev.laneId);
        const remainingCols = new Set<number>([0]);
        for (const c of openByLane.values()) remainingCols.add(c);
        for (const c of activeCols) {
          addSeg(c, "0", remainingCols.has(c) ? "0" : "50%");
        }
        if (stillInProgress) {
          parts.push(`<circle cx="${xF}" cy="22" r="4.5" fill="${colColor(ev.fromCol ?? 2)}" stroke="var(--bg)" stroke-width="1.3" />`);
        } else {
          parts.push(`<path d="M ${xF} 0 C ${xF} 18, ${xT} 10, ${xT} 22" fill="none" stroke="${colColor(ev.fromCol ?? 2)}" stroke-width="2.2" />`);
          parts.push(`<circle cx="${xT}" cy="22" r="4.5" fill="${colColor(ev.fromCol ?? 2)}" stroke="var(--bg)" stroke-width="1.3" />`);
        }
      } else {
        for (const c of activeCols) {
          addSeg(c, "0", isLastOverall ? "50%" : "0");
        }
        const xN = colX(ev.col);
        const fillC =
          ev.kind === "loop_back"
            ? "var(--err)"
            : ev.kind === "remote"
              ? (ev.badgeCls === "p-err" ? "var(--err)" : "var(--ok)")
              : ev.kind === "turn"
                ? "var(--warn)"
                : colColor(ev.col);
        parts.push(`<circle cx="${xN}" cy="22" r="${ev.kind === "loop_back" ? 5.5 : ev.kind === "action" ? 3.4 : 4}" fill="${fillC}" stroke="var(--bg)" stroke-width="1.3" />`);
      }
      return `<span class="story-rail-wrap" aria-hidden="true">${segs.join("")}<svg class="story-rail" width="62" height="44" viewBox="0 0 62 44">${parts.join("")}</svg></span>`;
    };

    const legendHtml = `<div class="story-legend small muted">
      <span class="story-leg-item"><i style="background:var(--accent)"></i>轨0 主控总脑</span>
      <span class="story-leg-item"><i style="background:var(--ok)"></i>轨1 常驻督察（sim_verifier）</span>
      <span class="story-leg-item"><i style="background:var(--warn)"></i>轨2/3 科研执行子代理</span>
      ${hasModelDowngrade ? `<span class="pill p-err">⚠ 检测到违规降模（Flash）</span>` : ""}
    </div>`;

    const roundsHtml = rounds
      .map((rd, rIdx) => {
        const rowsHtml = rd.rows
          .map((ev, eIdx) => {
            const isLastOverall = rIdx === rounds.length - 1 && eIdx === rd.rows.length - 1;
            const isSel = store.traceSelectedKey === ev.key;
            const sel = isSel ? " selected" : "";
            const rowTone =
              ev.kind === "loop_back" || (ev.kind === "remote" && ev.badgeCls === "p-err")
                ? " tone-err"
                : ev.isGuardian || ev.col === 1
                  ? " tone-guardian"
                  : ev.kind === "fork" || ev.kind === "return"
                    ? " tone-branch"
                    : ev.kind === "action"
                      ? " kind-action"
                      : "";
            const timeStr = ev.ts > 0 ? formatClock(ev.ts) : "";
            const inlineDetailHtml = isSel
              ? `<div class="story-inline-detail">${renderDetailInnerHtml(itemByKey.get(ev.key))}</div>`
              : "";
            return `<button type="button" class="story-row${rowTone}${sel}" data-trace-key="${esc(ev.key)}">
              ${renderRailSvg(ev, isLastOverall)}
              <div class="story-body">
                <div class="story-top">
                  <span class="story-title">${esc(ev.title)}</span>
                  <span class="inline-pills">
                    ${ev.badge ? `<span class="pill ${ev.badgeCls || "p-muted"}">${esc(ev.badge)}</span>` : ""}
                    ${timeStr ? `<span class="story-time mono small muted">${esc(timeStr)}</span>` : ""}
                  </span>
                </div>
                <div class="story-sub small muted">${esc(ev.sub)}</div>
              </div>
            </button>${inlineDetailHtml}`;
          })
          .join("");
        const loopFooter = rd.hasLoopBack
          ? `<div class="story-loop-tag small">↺ 打回重做，进入第 ${rd.roundNo + 1} 轮</div>`
          : "";
        return `<div class="story-round${rd.hasLoopBack ? " has-loop" : ""}">
          <div class="story-round-hd">
            <span class="pill ${rd.roundNo > 1 ? "p-warn" : "p-muted"} mono">第 ${rd.roundNo} 轮${rd.roundNo > 1 ? "（返工修复）" : ""}</span>
            <span class="small muted mono">${rd.rows.length} 个关键节点</span>
          </div>
          <div class="story-list">${rowsHtml}</div>
          ${loopFooter}
        </div>`;
      })
      .join("");

    return `<div class="story-timeline">${legendHtml}${roundsHtml}</div>`;
  })();

  const cycleRoundHtml = cycleFlow.length
    ? (() => {
        const byRound = new Map<number, any[]>();
        for (let idx = 0; idx < cycleFlow.length; idx++) {
          const cf = cycleFlow[idx];
          const rNo = Math.max(1, Number(cf.round || 1));
          if (!byRound.has(rNo)) byRound.set(rNo, []);
          const key = `cycle:${idx}`;
          itemByKey.set(key, { kind: "cycle", lane: { title: `循环轮次 #${rNo}` }, item: cf });
          byRound.get(rNo)!.push({ cf, key });
        }
        const roundsHtml = Array.from(byRound.entries())
          .map(([rNo, items]) => {
            const hasBack = items.some((x) => x.cf.kind === "loop_back");
            const chips = items
              .map(({ cf, key }) => {
                const sel = store.traceSelectedKey === key ? " selected" : "";
                const cls =
                  cf.kind === "loop_back"
                    ? "p-err"
                    : cf.kind === "fork"
                      ? "p-accent"
                      : cf.kind === "return" || cf.kind === "end"
                        ? "p-ok"
                        : "p-muted";
                const prefix = cf.kind === "loop_back" ? "↺ " : "";
                return `<button type="button" class="pill ${cls} cycle-chip${sel}" data-trace-key="${esc(key)}" title="${esc(cf.detail || cf.label)} · ${cf.ts_ms ? formatClock(cf.ts_ms) : ""}">${prefix}${esc(cf.label)}</button>`;
              })
              .join(`<span class="muted small">→</span>`);
            return `<div class="cycle-round">
              <span class="pill ${hasBack ? "p-err" : "p-muted"} mono">第${rNo}轮${hasBack ? " ↺" : ""}</span>
              <div class="cycle-chips">${chips}</div>
            </div>`;
          })
          .join("");
        return `<div class="trace-cycle-flow">
          <div class="sec-row" style="margin-bottom:4px">
            <span class="small"><strong>循环与子代理流转</strong>（共 ${loopRounds} 轮 · 起止→叉出↘→试算/返工↺→归来↗→收口）</span>
          </div>
          ${roundsHtml}
        </div>`;
      })()
    : "";

  // Pick default selected item if none selected (in Story mode allow collapsed by default unless clicked)
  let activeKey = store.traceSelectedKey;
  if (store.traceViewMode === "gantt" && (!activeKey || !itemByKey.has(activeKey))) {
    const firstTurnKey = Array.from(itemByKey.keys()).find((k) => k.startsWith("turn:"));
    activeKey = firstTurnKey || Array.from(itemByKey.keys())[0] || "";
  }
  const picked = activeKey && itemByKey.has(activeKey) ? itemByKey.get(activeKey) : null;
  let inspectorHtml = store.traceViewMode === "story"
    ? `<div class="trace-inspector muted">${picked ? "已在上方行内展开选中节点详情（再次点击该行可收起）" : "点击任意节点（尤其红色失败/返工节点或合并步），即可在该行正下方原位展开具体原因与原始命令"}</div>`
    : `<div class="trace-inspector muted">点击任意色块、↘分叉 / ↗归来节点或循环流转节点查看明细</div>`;
  if (picked && store.traceViewMode === "gantt") {
    inspectorHtml = `<div class="trace-inspector">${renderDetailInnerHtml(picked)}</div>`;
  }

  const bodyContentHtml = store.traceViewMode === "story"
    ? storyHtml
    : `<div class="trace-scroll">
        <div class="trace-canvas">${canvasBodyHtml}</div>
      </div>
      ${cycleRoundHtml}`;

  const backjumpCount = lineageMarkers.filter((m) => m.is_backjump).length;
  const paneEl = document.getElementById("pane-pulse");
  const prevPaneScroll = paneEl?.scrollTop ?? 0;
  const activeBefore = document.activeElement as HTMLElement | null;
  let restoreFocusSel = "";
  if (activeBefore && host.contains(activeBefore)) {
    if (activeBefore.dataset.traceKey) restoreFocusSel = `[data-trace-key="${CSS.escape(activeBefore.dataset.traceKey)}"]`;
    else if (activeBefore.dataset.traceMode) restoreFocusSel = `[data-trace-mode="${CSS.escape(activeBefore.dataset.traceMode)}"]`;
    else if (activeBefore.dataset.storyDetail) restoreFocusSel = `[data-story-detail="${CSS.escape(activeBefore.dataset.storyDetail)}"]`;
    else if (activeBefore.dataset.traceZoom) restoreFocusSel = `[data-trace-zoom="${CSS.escape(activeBefore.dataset.traceZoom)}"]`;
    else if (activeBefore.id) restoreFocusSel = `#${CSS.escape(activeBefore.id)}`;
  }
  host.innerHTML = `
    <div class="trace-toolbar">
      <div class="trace-summary-pills">
        <span class="pill p-muted">全链路 ${lanes.length} 泳道 · ${tl.total_turns || 0} 轮</span>
        <span class="pill p-muted">总墙钟 ${tl.total_wall_s || 0}s</span>
        ${loopRounds > 1 ? `<span class="pill p-warn">循环 ${loopRounds} 轮</span>` : ""}
        ${Number(tl.total_model_switches || 0) > 0 ? `<span class="pill p-warn">模型切换 ${tl.total_model_switches} 次</span>` : ""}
        ${backjumpCount > 0 ? `<span class="pill p-err">小循环回跳 ×${backjumpCount}</span>` : ""}
        ${calBadge}
        ${remoteSpans.length ? `<span class="pill p-ok">远端 Span ${remoteSpans.length}</span>` : ""}
      </div>
      <div class="trace-zoom-group">
        ${modeBtns}
        ${zoomBtns}
        <button type="button" class="btn-ghost-xs" id="btn-refresh-trace">重扫</button>
      </div>
    </div>
    ${bodyContentHtml}
    ${inspectorHtml}
  `;

  if (prevScrollLeft > 0) {
    const nextScroll = host.querySelector<HTMLElement>(".trace-scroll");
    if (nextScroll) nextScroll.scrollLeft = prevScrollLeft;
  }
  if (paneEl && prevPaneScroll > 0) paneEl.scrollTop = prevPaneScroll;
  if (restoreFocusSel) {
    try { host.querySelector<HTMLElement>(restoreFocusSel)?.focus({ preventScroll: true }); } catch {}
  }
  host.querySelectorAll<HTMLButtonElement>("[data-trace-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      store.traceViewMode = btn.dataset.traceMode === "gantt" ? "gantt" : "story";
      renderTraceTimeline(true);
    });
  });
  host.querySelectorAll<HTMLButtonElement>("[data-story-detail]").forEach((btn) => {
    btn.addEventListener("click", () => {
      store.traceStoryDetail = btn.dataset.storyDetail !== "compact";
      renderTraceTimeline(true);
    });
  });
  host.querySelectorAll<HTMLButtonElement>("[data-trace-zoom]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const z = Number(btn.dataset.traceZoom || 1);
      store.traceZoom = z === 4 ? 4 : z === 2 ? 2 : 1;
      renderTraceTimeline(true);
    });
  });
  host.querySelectorAll<HTMLButtonElement>("[data-trace-key]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextKey = btn.dataset.traceKey || "";
      store.traceSelectedKey = store.traceViewMode === "story" && store.traceSelectedKey === nextKey ? "" : nextKey;
      renderTraceTimeline(true);
    });
  });
  document.getElementById("btn-refresh-trace")?.addEventListener("click", () => {
    void fetchTraceTimeline(store.selectedAgentRootId || tl.root_id || "", true);
  });
}

async function fetchTraceTimeline(rootId = "", manual = false, explicitCaseId = "") {
  if (store.traceInFlight && !manual) return;
  const seq = ++traceReqSeq;
  store.traceInFlight = true;
  if (manual || !getResourceData(store.traceTimeline)) {
    store.traceTimeline = toLoading(store.traceTimeline);
    renderTraceTimeline();
  }
  try {
    const args: Record<string, unknown> = { max_turns: 60 };
    if (rootId) args.root_id = rootId;
    if (explicitCaseId) {
      args.case_id = explicitCaseId;
    } else {
      const hData = getResourceData(store.host);
      const roots: any[] = Array.isArray(hData?.agents?.roots) ? hData.agents.roots : [];
      const chosenRoot = roots.find((r) => r.id === (rootId || store.selectedAgentRootId)) || roots[0];
      const lockScope = hData?.lock?.locked ? String(hData.lock.scope || "") : "";
      const lockCase = lockScope ? lockScope.split(/[\\/]/).pop() || "" : "";
      if (chosenRoot?.matches_lock && lockCase) {
        args.case_id = lockCase;
      } else if (Array.isArray(chosenRoot?.case_hints) && chosenRoot.case_hints.length > 0) {
        args.case_id = String(chosenRoot.case_hints[0]);
      }
    }
    const data = await callCockpitTool("cockpit_trace_timeline", args);
    if (seq !== traceReqSeq) return;
    if (data && data.ok !== false) {
      store.traceRootId = String(data.root_id || rootId || "");
      store.traceTimeline = toReady(data);
    } else {
      store.traceTimeline = toError(store.traceTimeline, data?.error || "时间线加载失败");
    }
  } catch (e: any) {
    if (seq !== traceReqSeq) return;
    store.traceTimeline = toError(store.traceTimeline, e?.message || "时间线请求异常");
  } finally {
    if (seq === traceReqSeq) {
      store.traceInFlight = false;
      const hAgents = getResourceData(store.host)?.agents;
      if (hAgents) renderAgentsSection(hAgents);
      else renderTraceTimeline();
    }
  }
}

export async function refreshPulseTraceIfNeeded(manual = false): Promise<void> {
  if (store.tab !== "pulse") return;
  const hData = getResourceData(store.host);
  const roots: any[] = Array.isArray(hData?.agents?.roots) ? hData.agents.roots : [];
  const targetRootId = store.selectedAgentRootId || String(roots[0]?.id || "");
  if (!targetRootId) return;
  if (manual || store.traceExpanded || Number(hData?.agents?.active_count || 0) > 0) {
    await fetchTraceTimeline(targetRootId, manual);
  }
}

function renderAgentsSection(agents: any) {
  const card = document.getElementById("p-agents-card");
  const body = document.getElementById("p-agents-body");
  const dot = document.getElementById("p-agents-dot");
  const badge = document.getElementById("p-agents-badge");
  const sel = document.getElementById("p-agents-select") as HTMLSelectElement | null;
  const toggleBtn = document.getElementById("btn-toggle-trace");
  if (!card || !body) return;
  const roots: any[] = Array.isArray(agents?.roots) ? agents.roots : [];
  if (!agents || agents.ok === false || roots.length === 0) {
    card.hidden = true;
    return;
  }
  card.hidden = false;

  const chosenId =
    store.selectedAgentRootId && roots.some((r) => r.id === store.selectedAgentRootId)
      ? store.selectedAgentRootId
      : String(agents.default_root_id || roots[0].id);
  const root = roots.find((r) => r.id === chosenId) || roots[0];

  const sumStrip = document.getElementById("p-trace-summary");
  const handleTraceToggle = () => {
    store.traceExpanded = !store.traceExpanded;
    if (toggleBtn) {
      toggleBtn.textContent = store.traceExpanded ? "收起全量时间线" : "展开全量时间线";
      toggleBtn.setAttribute("aria-expanded", String(store.traceExpanded));
    }
    if (sumStrip) sumStrip.setAttribute("aria-expanded", String(store.traceExpanded));
    if (store.traceExpanded) {
      const curTl = getResourceData(store.traceTimeline);
      if (!curTl || store.traceRootId !== root.id) {
        void fetchTraceTimeline(root.id, true);
      } else {
        renderTraceTimeline(true);
      }
    } else {
      renderTraceTimeline(true);
    }
  };
  if (toggleBtn) {
    toggleBtn.textContent = store.traceExpanded ? "收起全量时间线" : "展开全量时间线";
    toggleBtn.setAttribute("aria-expanded", String(store.traceExpanded));
    toggleBtn.onclick = handleTraceToggle;
  }

  if (sumStrip) {
    sumStrip.setAttribute("aria-expanded", String(store.traceExpanded));
    sumStrip.onclick = handleTraceToggle;
    const rawTl = getResourceData(store.traceTimeline);
    const tl = rawTl && (!store.traceRootId || store.traceRootId === root.id) ? rawTl : null;
    const subsCnt = Array.isArray(root.subagents) ? root.subagents.length : 0;
    const mStr = root.current_model ? `${root.current_model}${root.current_effort ? ` (${root.current_effort})` : ""}` : "模型待定";
    const mkList: any[] = Array.isArray(tl?.lineage_markers) ? tl.lineage_markers : [];
    const backjumps = mkList.filter((m) => m.is_backjump);
    const tlOff = tl?.clock_calibration?.clock_offset_ms;
    const offPill = typeof tlOff === "number" && Number.isFinite(tlOff) ? `<span class="pill p-ok">Δt ${tlOff >= 0 ? "+" : ""}${tlOff}ms</span>` : "";
    const jumpPills = backjumps.slice(0, 3).map((m) => `<span class="pill p-err">${esc(m.badge)}</span>`).join("");
    const metricsTxt = tl
      ? ` · ${tl.total_turns || 0} 轮 · ${tl.total_wall_s || 0}s`
      : store.traceInFlight
        ? " · 正在加载该会话摘要…"
        : "";
    const engTag = root.engine === "codex" ? `<span class="pill p-accent">Codex</span> · ` : "";
    sumStrip.hidden = false;
    sumStrip.innerHTML = `
      <span class="mono small"><strong>统一时间轴摘要</strong> · ${engTag}${subsCnt + 1} 泳道 · <span class="pill ${modelPillTone(mStr)}">${esc(mStr)}</span>${metricsTxt}${tl?.remote_spans?.length ? ` · Win ${tl.remote_spans.length} span` : ""}</span>
      <span class="inline-pills">${offPill}${jumpPills || (mkList.length ? `<span class="pill p-ok">0 回跳</span>` : "")}</span>
    `;
    if (!store.traceSummaryAutoFetched && store.traceTimeline.status === "idle" && !store.traceInFlight) {
      store.traceSummaryAutoFetched = true;
      void fetchTraceTimeline(root.id, false);
    }
  }

  if (sel) {
    if (roots.length > 1) {
      sel.hidden = false;
      const sig = roots.map((r) => `${r.id}:${r.engine || "agy"}:${r.title}:${r.state}:${r.subagents?.length || 0}`).join("|");
      if (sel.dataset.sig !== sig) {
        sel.dataset.sig = sig;
        sel.innerHTML = roots
          .map((r) => {
            const prefix = r.state === "running" ? "● " : "";
            const engTag = r.engine === "codex" ? "[Codex] " : "";
            const tailTag = r.state === "running" ? "运行中" : (r.age_label || r.state_label || "待命");
            return `<option value="${esc(r.id)}">${prefix}${engTag}${esc(r.title)} (${r.subagents?.length || 0}子 · ${esc(tailTag)})</option>`;
          })
          .join("");
      }
      if (sel.value !== root.id) sel.value = root.id;
      sel.onchange = () => {
        store.selectedAgentRootId = sel.value;
        store.traceSelectedKey = "";
        store.traceRootId = "";
        store.traceTimeline = { status: "idle" };
        renderAgentsSection(agents);
        void fetchTraceTimeline(sel.value, true);
      };
    } else {
      sel.hidden = true;
    }
  }

  const subs: any[] = Array.isArray(root.subagents) ? root.subagents : [];
  const activeCount = Number(agents.active_count || 0);
  if (dot) dot.className = activeCount > 0 ? "dot live sm" : root.state === "scheduled" ? "dot warn sm" : "dot ok sm";
  if (badge) {
    const casesData = store.cases.status === "ready" ? getResourceData(store.cases) : null;
    const al = casesData?.detail?.asset_lineage;
    const stageTag = al?.active_module_label ? ` · ${al.active_module_label}${al.has_stale ? "(stale)" : ""}` : "";
    badge.className = `pill ${activeCount > 0 ? "p-ok" : al?.has_stale ? "p-warn" : "p-muted"}`;
    badge.textContent = (activeCount > 0 ? `${activeCount} 代理活跃` : `${subs.length} 子代理 · ${root.state_label || "待命"}`) + stageTag;
  }

  const steps: any[] = Array.isArray(root.steps) ? root.steps : [];
  const doneSteps = steps.filter((s) => s.status === "done").length;
  const stepFrac = steps.length ? `${doneSteps}/${steps.length} 步` : `${root.step_count || 0} 步`;
  const mainModelTxt = root.current_model
    ? `${root.current_model}${root.current_effort ? ` (${root.current_effort})` : ""}`
    : "";
  const mainModelBadge = mainModelTxt
    ? `<span class="pill ${modelPillTone(mainModelTxt)}">${esc(mainModelTxt)}</span>`
    : "";
  const mainTool = root.latest_tool
    ? `<span class="mono muted small">最近动作：${esc(root.latest_tool.name)}${root.latest_tool.summary ? ` · ${esc(root.latest_tool.summary)}` : ""}</span>`
    : "";
  const stepsHtml = steps.length
    ? `<div class="agent-steps">${steps
        .map((st) => {
          const sCls = st.status === "done" ? "done" : st.status === "in_progress" ? "curr" : st.status === "failed" ? "fail" : "";
          const ic = st.status === "done" ? "✓" : st.status === "in_progress" ? "●" : st.status === "failed" ? "×" : "○";
          return `<span class="agent-step ${sCls}" title="${esc(st.title)}">${ic} ${esc(st.title)}</span>`;
        })
        .join("")}</div>`
    : "";

  const subsHtml = subs.length
    ? `<div class="agent-subs">${subs
        .map((s) => {
          const depth = Math.max(1, Number(s.depth || 1));
          const subModelLabel = s.current_model
            ? `${s.current_model}${s.current_effort ? ` (${s.current_effort})` : ""}`
            : String(s.model_opt || "inherit");
          const mCls = modelPillTone(subModelLabel);
          const stCls = s.state === "running" ? "p-ok" : s.state === "scheduled" ? "p-warn" : "p-muted";
          const detailLine = s.focus
            ? esc(s.focus)
            : s.latest_tool
              ? `${esc(s.latest_tool.name)}${s.latest_tool.summary ? ` · ${esc(s.latest_tool.summary)}` : ""}`
              : "等待任务指令";
          const toolHint = s.focus && s.latest_tool ? ` <span class="mono muted">(${esc(s.latest_tool.name)}${s.latest_tool.summary ? `: ${esc(s.latest_tool.summary)}` : ""})</span>` : "";
          const indentPx = depth > 1 ? Math.min(28, (depth - 1) * 14) : 0;
          const depthBadge = depth > 1 ? `<span class="pill p-muted">↳ L${depth}</span>` : "";
          return `<div class="agent-sub-row tone-${esc(s.state || "idle")}"${indentPx ? ` style="margin-left:${indentPx}px"` : ""}>
            <div class="agent-sub-head">
              <span class="agent-sub-name"><span class="${agentDotClass(s.state)}"></span>${depthBadge}<strong>${esc(s.role || s.type_name)}</strong></span>
              <span class="agent-sub-meta">
                <span class="pill p-muted">${esc(s.type_name || "subagent")}</span>
                <span class="pill ${mCls}">${esc(subModelLabel)}</span>
                <span class="pill ${stCls}">${esc(s.state_label || "待命")}</span>
                <span class="mono muted small">${esc(s.age_label || "")}</span>
              </span>
            </div>
            <div class="agent-focus small">${detailLine}${toolHint}</div>
          </div>`;
        })
        .join("")}</div>`
    : `<div class="small muted" style="margin-top:6px">暂无子代理（仅主代理运行中）</div>`;

  const mainRoleBadge = root.engine === "codex"
    ? `<span class="pill p-accent">Codex</span>`
    : `<span class="pill p-muted">主代理</span>`;
  const nextAgentsBodyHtml = `
    <div class="agent-main">
      <div class="agent-sub-head">
        <span class="agent-sub-name"><span class="${agentDotClass(root.state)}"></span>${mainRoleBadge}<strong title="${esc(root.title)}">${esc(root.title)}</strong>${root.matches_lock ? `<span class="pill p-ok">当前持锁</span>` : ""}</span>
        <span class="agent-sub-meta">
          ${mainModelBadge}
          <span class="pill ${root.state === "running" ? "p-ok" : "p-muted"}">${esc(root.state_label || "待命")}</span>
          <span class="small muted">${esc(stepFrac)} · ${esc(root.age_label || "")}</span>
        </span>
      </div>
      ${root.focus ? `<div class="agent-focus small">${esc(root.focus)}</div>` : ""}
      ${mainTool}
      ${stepsHtml}
    </div>
    ${subsHtml}
  `;
  if (nextAgentsBodyHtml !== lastAgentsBodySig) {
    lastAgentsBodySig = nextAgentsBodyHtml;
    body.innerHTML = nextAgentsBodyHtml;
  }
  if (store.traceExpanded) renderTraceTimeline();
}

export async function fetchHostStatus(manual = true) {
  if (store.hostInFlight) {
    if (manual) showToast("探针正在检测中，请稍候…");
    return;
  }
  store.hostInFlight = true;
  onLinkUpdatedCb?.();
  if (manual) pollCtrl?.resetCircuitForManualRetry();
  store.host = toLoading(store.host);
  const rbtn = document.getElementById("btn-refresh");
  rbtn?.classList.add("spinning");
  try {
    const data = await callCockpitTool("cockpit_host_status", {});
    if (data && data.ok !== false) {
      if (data.link) {
        store.link = data.link;
        store.linkUpdatedAt = Number(data.link.observed_at || Date.now());
      } else {
        store.link = {
          observed_at: Date.now(),
          overall: data.sys_probe_ok === false ? "degraded" : "ok",
          error_hop: data.sys_probe_ok === false ? "win_sys" : null,
          error_msg: data.sys_probe_err || "",
          local: {
            host_name: "Antigravity 宿主",
            mcp_name: "itasca-cockpit",
            mcp_version: "5.5.0",
            transport: "stdio",
            tailscale: { state: "unavailable", label: "未采集" },
            ssh: { ok: true, target: "win@100.68.108.108", mux_requested: "mux", mux_effective: data._meta?.mux || "mux", attempts: 1, rtt_ms: data._meta?.probe_ms || 0 },
          },
          remote: {
            reachable: true,
            py_total_ms: data.spans_ms?.py_total_ms ?? null,
            spans_ms: data.spans_ms || {},
            sys_backend: data._meta?.sys_backend || "win32",
            sys_probe_ok: data.sys_probe_ok !== false,
            sys_probe_err: data.sys_probe_err || "",
            bridges: {
              "9011": { port: "9011", default_label: "FLAC3D", product: "FLAC3D", up: Boolean(data.bridges?.["9011"]?.up), status: data.bridges?.["9011"]?.up ? "online" : "standby" },
              "9012": { port: "9012", default_label: "PFC3D", product: "PFC3D", up: Boolean(data.bridges?.["9012"]?.up), status: data.bridges?.["9012"]?.up ? "online" : "standby" },
            },
            solvers_count: Array.isArray(data.solvers) ? data.solvers.length : 0,
            solvers_gb: Number(data.mem_parts?.solver_gb || 0),
            mcps_count: Array.isArray(data.mcps) ? data.mcps.length : 0,
            lock: data.lock || { locked: false },
            fts: { ok: true, rows: Number(data.fts_rows || 0), gb: Number(data.fts_gb || 0) },
            repos: data.repos || {},
          },
        };
        store.linkUpdatedAt = Date.now();
      }
      const okTs = data.sys_probe_ok !== false ? (data.ts || undefined) : getResourceTsLabel(store.host) || undefined;
      store.host = toReady(data, okTs);
      if (data.sys_probe_ok !== false) {
        if (typeof data.cpu_pct === "number" && Number.isFinite(data.cpu_pct)) {
          store.cpuHistory.push(Math.max(0, Math.min(100, data.cpu_pct)));
          if (store.cpuHistory.length > 24) store.cpuHistory.shift();
        }
        const totG = Number(data.total_mem_gb);
        const freeG = Number(data.free_mem_gb);
        const ramPct =
          Number.isFinite(totG) && totG > 0 && Number.isFinite(freeG)
            ? Math.max(0, Math.min(100, Math.round(((totG - freeG) / totG) * 100)))
            : 0;
        store.ramHistory.push(ramPct);
        if (store.ramHistory.length > 24) store.ramHistory.shift();

        // Keep 5s auto-polling active whenever solvers are running, an L1 lock is held, OR local agents are active
        // Never auto-disable polling on a transient inter-step idle blip; user toggle & hidden-tab auto-pause still apply.
        if (pollCtrl && !pollCtrl.isUserOverridden() && Array.isArray(data.solvers)) {
          const activeRunning = data.solvers.length > 0 || Boolean(data.lock?.locked) || Number(data.agents?.active_count || 0) > 0;
          if (activeRunning && !pollCtrl.isEnabled()) pollCtrl.setEnabled(true, false);
        }
      }
      pollCtrl?.recordOutcome(data.sys_probe_ok !== false);
      renderBluf();
      renderStatusBanner();
      patchPulseView();
    } else {
      const msg = data?.error || "模拟机连接失败";
      if (data?.link) {
        store.link = data.link;
        store.linkUpdatedAt = Number(data.link.observed_at || Date.now());
      } else {
        store.link = {
          observed_at: Date.now(),
          overall: "fault",
          error_hop: "ssh_tunnel",
          error_msg: msg,
          local: {
            host_name: "Antigravity 宿主",
            mcp_name: "itasca-cockpit",
            mcp_version: "5.5.0",
            transport: "stdio",
            tailscale: { state: "unavailable", label: "未知" },
            ssh: { ok: false, target: "win@100.68.108.108", mux_requested: "mux", mux_effective: "direct", attempts: 1, rtt_ms: 0, error: msg },
          },
          remote: { reachable: false, reason: "upstream_ssh_failed" },
        };
        store.linkUpdatedAt = Date.now();
      }
      store.host = toError(store.host, msg);
      pollCtrl?.recordOutcome(false);
      renderBluf();
      renderStatusBanner();
      patchPulseView();
      if (manual) showToast(msg);
    }
  } catch (e: any) {
    const msg = e?.message || "SSH 连接中断";
    store.link = {
      observed_at: Date.now(),
      overall: "fault",
      error_hop: "mcp_stdio",
      error_msg: msg,
      local: {
        host_name: "Antigravity 宿主",
        mcp_name: "itasca-cockpit",
        mcp_version: "5.5.0",
        transport: "stdio",
        tailscale: { state: "unavailable", label: "上游中断" },
        ssh: { ok: false, target: "win@100.68.108.108", error: "MCP stdio 通信中断" },
      },
      remote: { reachable: false, reason: "upstream_mcp_failed" },
    };
    store.linkUpdatedAt = Date.now();
    store.host = toError(store.host, msg);
    pollCtrl?.recordOutcome(false);
    renderBluf();
    renderStatusBanner();
    patchPulseView();
    onLinkUpdatedCb?.();
    if (manual) showToast(`连接失败：${msg}`);
  } finally {
    store.hostInFlight = false;
    onLinkUpdatedCb?.();
    window.setTimeout(() => rbtn?.classList.remove("spinning"), 200);
  }
}
