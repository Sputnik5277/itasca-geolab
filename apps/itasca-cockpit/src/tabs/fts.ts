import { openSingleViewer, type PlotMeta } from "../shared/compare-viewer";
import { buildFatalErrorCardHtml, buildStaleBarHtml, esc, showToast } from "../shared/dom";
import { IC } from "../shared/icons";
import { observeVisibleThumbs } from "../shared/plot-cache";
import { attachContext, callCockpitTool } from "../shared/rpc";
import { store } from "../shared/store";
import {
  getResourceData,
  getResourceError,
  getResourceTsLabel,
  toError,
  toLoading,
  toReady,
} from "../shared/types";

let showAllFtsHits = false;
let poolVisibleLimits: Record<string, number> = {};
let poolLoadingMore = false;
let poolDetailError = "";
let pendingScrollPool = false;
let onEnsureCatalogCb: (() => void) | null = null;
let onOpenCaseCb: ((caseId: string) => void) | null = null;

export function bindFtsCatalogCallbacks(cbs: {
  onEnsureCatalog: () => void;
  onOpenCase: (caseId: string) => void;
}) {
  onEnsureCatalogCb = cbs.onEnsureCatalog;
  onOpenCaseCb = cbs.onOpenCase;
}

export function clearPoolDetailCache(reloadSelected = false) {
  store.poolDetailCache = {};
  poolVisibleLimits = {};
  poolDetailError = "";
  if (reloadSelected && store.selectedAssetPool) {
    void fetchPoolDetail(store.selectedAssetPool, true);
  }
}

export function renderFtsCatalogIfIdle() {
  if (!store.ftsQuery.trim() && !getResourceData(store.fts)) {
    renderFtsResultsOnly();
  }
}

async function fetchPoolDetail(poolId: string, force = false) {
  if (!force && store.selectedAssetPool === poolId) {
    store.selectedAssetPool = "";
    poolDetailError = "";
    pendingScrollPool = false;
    renderFtsResultsOnly();
    return;
  }
  if (store.poolDetailInFlight) {
    showToast("正在加载资产池明细，请稍候…");
    return;
  }
  if (!force && store.poolDetailCache[poolId]) {
    store.selectedAssetPool = poolId;
    poolDetailError = "";
    pendingScrollPool = true;
    renderFtsResultsOnly();
    return;
  }
  store.selectedAssetPool = poolId;
  poolDetailError = "";
  pendingScrollPool = true;
  if (!poolVisibleLimits[poolId]) poolVisibleLimits[poolId] = 40;
  store.poolDetailInFlight = true;
  renderFtsResultsOnly();
  try {
    const res = await callCockpitTool("cockpit_parity_evolution", { pool: poolId, pool_offset: 0, pool_limit: 120 });
    if (res?.ok && res?.pool_detail) {
      store.poolDetailCache[poolId] = res.pool_detail;
    } else {
      poolDetailError = res?.error || `${poolId} 资产池明细加载失败`;
      showToast(poolDetailError);
    }
  } catch (e: any) {
    poolDetailError = e?.message || `${poolId} 资产池明细请求异常`;
    showToast(poolDetailError);
  } finally {
    store.poolDetailInFlight = false;
    renderFtsResultsOnly();
  }
}

async function loadMorePoolItems(poolId: string, showAll = false) {
  const detail = store.poolDetailCache[poolId];
  if (!detail || poolLoadingMore) return;
  const total = Number(detail.total || detail.items?.length || 0);
  const curLimit = poolVisibleLimits[poolId] || 40;
  const nextLimit = showAll ? Math.max(total, (detail.items?.length || 0) + 120) : curLimit + 40;
  if ((detail.items?.length || 0) >= nextLimit || !detail.has_more) {
    poolVisibleLimits[poolId] = showAll ? Math.max(total, detail.items?.length || 0) : nextLimit;
    renderFtsResultsOnly();
    return;
  }
  poolLoadingMore = true;
  renderFtsResultsOnly();
  try {
    let offset = detail.items?.length || 0;
    let hasMore = Boolean(detail.has_more);
    while (hasMore && offset < nextLimit) {
      const res = await callCockpitTool("cockpit_parity_evolution", {
        pool: poolId,
        pool_offset: offset,
        pool_limit: 120,
      });
      const pd = res?.ok ? res?.pool_detail : null;
      if (!pd || !Array.isArray(pd.items) || pd.items.length === 0) break;
      const existingIds = new Set((detail.items || []).map((x: any) => `${x.subpool}:${x.id}`));
      for (const item of pd.items) {
        const key = `${item.subpool}:${item.id}`;
        if (!existingIds.has(key)) {
          existingIds.add(key);
          detail.items.push(item);
        }
      }
      hasMore = Boolean(pd.has_more);
      detail.has_more = hasMore;
      detail.total = Number(pd.total || detail.items.length);
      offset = detail.items.length;
      if (!showAll) break;
    }
    poolVisibleLimits[poolId] = showAll ? Math.max(Number(detail.total || 0), detail.items.length) : nextLimit;
  } catch (e: any) {
    showToast(`加载更多失败：${e?.message || e}`);
  } finally {
    const prevListTop = document.querySelector<HTMLElement>("#pool-detail-box .pool-items-list")?.scrollTop || 0;
    poolLoadingMore = false;
    renderFtsResultsOnly();
    if (prevListTop > 0) {
      const nextList = document.querySelector<HTMLElement>("#pool-detail-box .pool-items-list");
      if (nextList) nextList.scrollTop = prevListTop;
    }
  }
}

const POOL_UI_META: Record<string, { stage: string; cls: string; desc: string; cta: string; badge?: string }> = {
  M1: { stage: "规划", cls: "pool-s-plan", desc: "开工任务配方与预设模板", cta: "看明细 ▸" },
  M2: { stage: "规划", cls: "pool-s-plan", desc: "事前依据：理论积木·原文·勘误", cta: "看明细 ▸" },
  M3: { stage: "执行", cls: "pool-s-exec", desc: "可复用仿真代码与算例反馈", cta: "看明细 ▸" },
  M4: { stage: "执行", cls: "pool-s-exec", desc: "求解期监控判据与收敛先验", cta: "看明细 ▸" },
  M5: { stage: "视觉", cls: "pool-s-vis", desc: "Mac 原图直读·灯箱缩放/5模式对比", cta: "看画廊 ▸", badge: "可看图" },
  M6: { stage: "沉淀", cls: "pool-s-close", desc: "事后经验：自动防错与演化账本", cta: "看明细 ▸" },
  M7: { stage: "沉淀", cls: "pool-s-close", desc: "终验收 RO-Crate 结案归档包", cta: "看明细 ▸" },
};

const SUBPOOL_ZH: Record<string, string> = {
  presets: "开工配方",
  theory: "理论积木",
  errata: "避坑勘误",
  papers: "顶刊原文",
  cases_feedback: "算例反馈",
  sim: "仿真脚本",
  monitor_priors: "监控先验",
  contrast: "跨案对照",
  rsi_rules_auto: "自动防错",
  evolution_ledger: "演化账本",
  "ro-crate": "结案包",
  "visual-gallery": "永久画廊",
};

function labelSubpool(key: string): string {
  return SUBPOOL_ZH[key] || key;
}

function buildCatalogRestingHtml(): string {
  const parityData = getResourceData(store.parity);
  const cat = parityData?.asset_catalog;
  if (!cat || !Array.isArray(cat.pools)) {
    if (store.parityInFlight || store.parity.status === "loading") {
      return `<div class="card" id="fts-asset-catalog"><div class="small muted">正在聚合双机 7 池资产目录（Mac 画廊 + 模拟机 6 池）…</div><div class="skel skel-line" style="margin-top:6px"></div></div>`;
    }
    return `<div class="card" id="fts-asset-catalog">
      <div class="sec-row">
        <span class="sec-title">7 池常驻软件定义资产目录</span>
        <button type="button" class="btn-ghost-xs" id="btn-load-catalog">刷新 7 池水位</button>
      </div>
      <div class="small muted" style="margin-top:4px">点击刷新或切换至「4·知识库」静息态加载双机 7 池库存、四态晋升水位与 Intake 命中率。</div>
    </div>`;
  }

  const pc = cat.promo_counts || { PROMOTED: 0, WATCH: 0, HELD: 0, DEMOTED: 0 };
  const delta = cat.latest_delta || {};
  const deltaBadge = delta.case_id
    ? `<span class="pill p-ok" title="${esc((delta.items || []).join(", "))}">最近 +Δ：${esc(delta.case_id.split("_")[0])} +${delta.added_count || 0}</span>`
    : `<span class="pill p-muted">暂无近期 +Δ</span>`;

  const selPool = store.selectedAssetPool;
  const detail = selPool ? store.poolDetailCache[selPool] : null;
  let detailHtml = "";
  if (selPool) {
    if (store.poolDetailInFlight && !detail) {
      detailHtml = `<div class="pool-detail-box" id="pool-detail-box"><div class="small muted">正在按需拉取 ${esc(selPool)} 池全量明细…</div></div>`;
    } else if (poolDetailError && !detail) {
      detailHtml = `<div class="pool-detail-box" id="pool-detail-box">
        <div class="sec-row">
          <span class="small c-err">${esc(poolDetailError)}</span>
          <span class="inline-pills">
            <button type="button" class="btn-ghost-xs" id="btn-retry-pool">重试</button>
            <button type="button" class="btn-ghost-xs" id="btn-close-pool">收起 ×</button>
          </span>
        </div>
      </div>`;
    } else if (detail && Array.isArray(detail.items)) {
      const isGalleryPool = detail.pool_id === "M5";
      const limit = poolVisibleLimits[selPool] || 40;
      const shownItems = detail.items.slice(0, limit);
      const totalItems = Number(detail.total ?? detail.items.length);
      const hasMoreToShow = shownItems.length < totalItems;
      let galleryIdxSeq = 0;
      const itemsHtml = shownItems
        .map((it: any) => {
          const tCls = it.tier === "PROMOTED" ? "p-ok" : it.tier === "DEMOTED" ? "p-err" : it.tier === "WATCH" ? "p-warn" : "p-muted";
          const caseBtn = it.case_id
            ? `<button type="button" class="btn-ghost-xs" data-pool-case="${esc(it.case_id)}">${esc(it.case_id.split("_")[0])} →</button>`
            : "";
          const assetFile = isGalleryPool && typeof it.asset_file === "string" ? it.asset_file.trim() : "";
          const gIdx = assetFile ? galleryIdxSeq++ : -1;
          const dateTag = isGalleryPool && it.added_at ? `<span class="pill p-muted mono">${esc(String(it.added_at).slice(5, 10))}</span>` : "";
          const viewBtn = assetFile
            ? `<button type="button" class="btn-action" data-gallery-idx="${gIdx}" title="点开灯箱/5模式对比器预览画廊原图">看图</button>`
            : "";
          const thumbHtml = assetFile
            ? `<button type="button" class="gallery-thumb-btn" data-gallery-idx="${gIdx}" title="点击看大图：${esc(it.title)}"><div class="plot-thumb gallery-thumb" data-slot="__gallery__/${esc(assetFile)}" data-case="__gallery__" data-fn="${esc(assetFile)}" data-ver="${esc(it.ver || "")}" data-source="gallery"><span class="muted small">…</span></div></button>`
            : "";
          return `<div class="pool-item-row${thumbHtml ? " has-thumb" : ""}">
            ${thumbHtml}
            <div class="pool-item-body">
              <div class="sec-row">
                <span class="mono small truncate"><strong>${esc(it.id)}</strong> <span class="pill p-muted">${esc(labelSubpool(it.subpool || ""))}</span>${it.evidence_tier ? ` <span class="pill p-muted">${esc(it.evidence_tier)}</span>` : ""}${dateTag}</span>
                <span class="inline-pills">
                  <span class="pill ${tCls}">${esc(it.tier)}</span>
                  ${it.hits ? `<span class="pill p-ok mono">命中×${it.hits}</span>` : ""}
                  ${viewBtn}
                  ${caseBtn}
                </span>
              </div>
              <div class="small muted pool-item-summary" title="${esc(it.title)}">${esc(it.title)}</div>
            </div>
          </div>`;
        })
        .join("");
      const moreBar = hasMoreToShow
        ? `<div class="sec-row" style="margin-top:6px">
            <span class="small muted">已显示 ${shownItems.length} / 共 ${totalItems} 条</span>
            <span class="inline-pills">
              <button type="button" class="btn-ghost-xs" id="btn-pool-more" ${poolLoadingMore ? "disabled" : ""}>${poolLoadingMore ? "加载中…" : `展开更多 (+${Math.min(40, totalItems - shownItems.length)})`}</button>
              <button type="button" class="btn-ghost-xs" id="btn-pool-all" ${poolLoadingMore ? "disabled" : ""}>展示全部</button>
            </span>
          </div>`
        : "";
      detailHtml = `<div class="pool-detail-box${isGalleryPool ? " is-gallery" : ""}" id="pool-detail-box">
        <div class="sec-row" style="margin-bottom:6px">
          <span class="sec-title">${esc(detail.pool_id)} ${esc(detail.label || "")} 明细 (已显示 ${shownItems.length} / 共 ${totalItems})${isGalleryPool ? " · 点缩略图或「看图」进灯箱/对比器" : ""}</span>
          <button type="button" class="btn-ghost-xs" id="btn-close-pool">收起 ×</button>
        </div>
        <div class="pool-items-list">${itemsHtml || `<div class="empty-soft">当前沉淀池暂无物化条目（0 件就绪）</div>`}</div>
        ${moreBar}
      </div>`;
    }
  }

  const poolsHtml = cat.pools
    .map((p: any) => {
      const pCnt = p.promo_counts || {};
      const isSel = store.selectedAssetPool === p.id;
      const pm = POOL_UI_META[p.id] || { stage: "资产", cls: "", desc: "", cta: "看明细 ▸" };
      const topPreview = (p.top_items || [])
        .slice(0, 2)
        .map((it: any) => `<div class="small muted truncate">${esc(it.id)}${it.hits ? ` (${it.hits}次)` : ""} · ${esc(it.title)}</div>`)
        .join("");
      const subSummary = Object.entries(p.subpools || {})
        .slice(0, 4)
        .map(([k, v]) => `${esc(labelSubpool(k))} ${v}`)
        .join(" · ");
      const stateTag = isSel
        ? (store.poolDetailInFlight && !detail ? "加载中…" : "收起 ▴")
        : pm.cta;
      const cardBtn = `<button type="button" class="pool-card ${pm.cls}${isSel ? " selected" : ""}" data-pool-id="${esc(p.id)}" aria-expanded="${isSel}">
        <div class="sec-row">
          <span class="small"><span class="pool-stage-tag">${esc(pm.stage)}</span> <strong>${esc(p.id)}</strong> ${esc(p.label)}</span>
          <span class="meta-inline">
            ${pm.badge ? `<span class="pill p-ok">${esc(pm.badge)}</span>` : ""}
            <span>${p.host === "mac" ? "Mac" : "Win"}</span>
            <strong>${p.count}</strong>
            <span class="${isSel ? "c-ok" : "muted"}">${stateTag}</span>
          </span>
        </div>
        ${pm.desc ? `<div class="pool-desc truncate">${esc(pm.desc)}</div>` : ""}
        <div class="meta-inline" style="margin-top:4px">
          <span><strong class="c-ok">${pCnt.PROMOTED ?? 0}</strong> 晋升</span>
          <span><strong class="c-warn">${pCnt.WATCH ?? 0}</strong> 观察</span>
          <span><strong>${pCnt.HELD ?? 0}</strong> 暂留</span>
          ${(pCnt.DEMOTED ?? 0) > 0 ? `<span><strong class="c-err">${pCnt.DEMOTED}</strong> 降级</span>` : ""}
          <span>· 命中 ${p.intake_hits ?? 0}</span>
        </div>
        ${subSummary ? `<div class="small muted truncate" style="margin-top:3px">${subSummary}</div>` : ""}
        ${topPreview ? `<div class="pool-top-list" style="margin-top:4px">${topPreview}</div>` : ""}
      </button>`;
      return isSel && detailHtml ? `${cardBtn}${detailHtml}` : cardBtn;
    })
    .join("");

  return `<div class="card" id="fts-asset-catalog">
    <div class="sec-row" style="margin-bottom:6px">
      <span class="sec-title">7 池资产目录</span>
      <span class="meta-inline">
        <span>总计 <strong>${cat.total_assets ?? 0}</strong></span>
        <span><strong class="c-ok">${pc.PROMOTED ?? 0}</strong> 晋升</span>
        <span><strong class="c-warn">${pc.WATCH ?? 0}</strong> 观察</span>
        <span><strong>${pc.HELD ?? 0}</strong> 暂留</span>
        ${(pc.DEMOTED ?? 0) > 0 ? `<span><strong class="c-err">${pc.DEMOTED}</strong> 降级</span>` : ""}
        <span>· 命中 ${cat.total_intake_hits ?? 0}</span>
        ${deltaBadge}
        <button type="button" class="btn-ghost-xs" id="btn-load-catalog">刷新</button>
      </span>
    </div>
    <div class="pool-grid">${poolsHtml}</div>
  </div>`;
}

export async function runFtsSearch() {
  const q = store.ftsQuery.trim();
  if (!q) {
    store.fts = { status: "idle" };
    renderFtsResultsOnly();
    return;
  }
  if (store.ftsInFlight) {
    store.queuedFts = true;
    return;
  }
  store.ftsInFlight = true;
  const reqTuple = `${q}|${store.ftsSw}|${store.ftsVf}`;
  const seq = ++store.ftsReqSeq;
  store.fts = toLoading(store.fts);
  renderFtsResultsOnly();
  try {
    const args: Record<string, unknown> = { query: q, limit: 12 };
    if (store.ftsSw) args.software = store.ftsSw;
    if (store.ftsVf) args.version_family = store.ftsVf;
    const parsed = await callCockpitTool("cockpit_search_fts", args);
    const curTuple = `${store.ftsQuery.trim()}|${store.ftsSw}|${store.ftsVf}`;
    if (seq !== store.ftsReqSeq || reqTuple !== curTuple) {
      return;
    }
    showAllFtsHits = false;
    if (parsed?.ok) {
      store.fts = toReady(parsed);
    } else {
      store.fts = toError(store.fts, parsed?.error || "检索失败");
    }
  } catch (e: any) {
    const curTuple = `${store.ftsQuery.trim()}|${store.ftsSw}|${store.ftsVf}`;
    if (seq === store.ftsReqSeq && reqTuple === curTuple) {
      store.fts = toError(store.fts, e?.message || "检索失败");
    }
  } finally {
    store.ftsInFlight = false;
    renderFtsResultsOnly();
    if (store.queuedFts) {
      store.queuedFts = false;
      void runFtsSearch();
    }
  }
}

export function mountFtsShellOnce() {
  const pane = document.getElementById("pane-fts");
  if (!pane || pane.dataset.mounted === "1") return;
  pane.dataset.mounted = "1";
  const sws = [
    ["", "全部"],
    ["pfc3d", "PFC3D"],
    ["flac3d", "FLAC3D"],
    ["3dec", "3DEC"],
  ];
  const vfs = [
    ["", "全版本"],
    ["unified_9", "9.0"],
    ["generation_6_7", "6/7"],
  ];
  pane.innerHTML = `
    <div class="card">
      <form id="fts-form" class="search-row">
        <div class="input-wrap">
          ${IC.search}
          <input id="fts-input" type="text" placeholder="搜索 Itasca 命令、报错或论文积木（/）" autocomplete="off" />
          <button type="button" id="fts-clear" class="input-clear" hidden title="清空搜索">×</button>
        </div>
        <button class="btn-primary" id="fts-submit" type="submit">检索</button>
      </form>
      <div class="filter-row">
        <div class="inline-pills">${sws.map(([v, lbl]) => `<button type="button" class="chip ${v === "" ? "active" : ""}" data-sw="${v}">${lbl}</button>`).join("")}</div>
        <div class="inline-pills">${vfs.map(([v, lbl]) => `<button type="button" class="chip ${v === "" ? "active" : ""}" data-vf="${v}">${lbl}</button>`).join("")}</div>
      </div>
    </div>
    <div id="fts-results"></div>
  `;
  const inp = document.getElementById("fts-input") as HTMLInputElement;
  const clr = document.getElementById("fts-clear") as HTMLButtonElement;
  const syncClear = () => {
    if (clr) clr.hidden = !inp.value.length;
    if (!inp.value.trim()) {
      // Invalidate any in-flight FTS request so stale failures never overwrite cleared idle state
      store.ftsReqSeq++;
      store.queuedFts = false;
      if (store.fts.status !== "idle") {
        store.fts = { status: "idle" };
        renderFtsResultsOnly();
      }
    }
  };
  inp?.addEventListener("input", () => {
    store.ftsQuery = inp.value;
    syncClear();
  });
  clr?.addEventListener("click", () => {
    inp.value = "";
    store.ftsQuery = "";
    store.ftsReqSeq++;
    store.queuedFts = false;
    store.fts = { status: "idle" };
    syncClear();
    renderFtsResultsOnly();
    inp.focus();
  });
  document.getElementById("fts-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    store.ftsQuery = inp?.value || "";
    void runFtsSearch();
  });
  pane.querySelectorAll<HTMLButtonElement>("[data-sw]").forEach((b) => {
    b.addEventListener("click", () => {
      store.ftsSw = b.dataset.sw || "";
      pane.querySelectorAll<HTMLButtonElement>("[data-sw]").forEach((x) => x.classList.toggle("active", x === b));
      if (store.ftsQuery.trim()) void runFtsSearch();
      else showToast(`已设软件筛选：${store.ftsSw || "全部"}（输入关键词后生效）`);
    });
  });
  pane.querySelectorAll<HTMLButtonElement>("[data-vf]").forEach((b) => {
    b.addEventListener("click", () => {
      store.ftsVf = b.dataset.vf || "";
      pane.querySelectorAll<HTMLButtonElement>("[data-vf]").forEach((x) => x.classList.toggle("active", x === b));
      if (store.ftsQuery.trim()) void runFtsSearch();
      else showToast(`已设版本筛选：${store.ftsVf || "全版本"}（输入关键词后生效）`);
    });
  });
  renderFtsResultsOnly();
}

export function renderFtsResultsOnly() {
  const box = document.getElementById("fts-results");
  const btn = document.getElementById("fts-submit") as HTMLButtonElement | null;
  if (btn) {
    btn.disabled = false;
    btn.setAttribute("aria-busy", String(store.ftsInFlight));
    btn.classList.toggle("is-busy", store.ftsInFlight);
    btn.textContent = store.ftsInFlight ? "检索中…" : "检索";
  }
  if (!box) return;

  const data = getResourceData(store.fts);
  const err = getResourceError(store.fts);

  if (store.ftsInFlight && !data && store.fts.status !== "idle") {
    box.innerHTML = `<div class="card"><div class="skel skel-h"></div><div class="skel skel-line"></div></div>`;
    return;
  }
  if (!data) {
    if (store.fts.status === "fatal_error") {
      box.innerHTML = buildFatalErrorCardHtml(store.fts.error, "btn-retry-fts");
      document.getElementById("btn-retry-fts")?.addEventListener("click", () => void runFtsSearch());
    } else {
      const paneFts = document.getElementById("pane-fts");
      const prevFtsScroll = paneFts?.scrollTop ?? 0;
      const activeBefore = document.activeElement as HTMLElement | null;
      let restoreSel = "";
      if (activeBefore && box.contains(activeBefore)) {
        if (activeBefore.dataset.poolId) restoreSel = `[data-pool-id="${CSS.escape(activeBefore.dataset.poolId)}"]`;
        else if (activeBefore.id) restoreSel = `#${CSS.escape(activeBefore.id)}`;
      }
      const starters = ["flatjoint", "巴西劈裂", "bond_break", "ratio-average"];
      box.innerHTML = `<div class="fts-starter-bar small muted">
        <span>快捷检索：</span>
        <div class="fts-quick-row">${starters.map((q) => `<button type="button" class="chip" data-quick-q="${esc(q)}">${esc(q)}</button>`).join("")}</div>
      </div>
      ${buildCatalogRestingHtml()}`;
      if (paneFts && prevFtsScroll > 0 && !pendingScrollPool) paneFts.scrollTop = prevFtsScroll;
      if (restoreSel) {
        try { box.querySelector<HTMLElement>(restoreSel)?.focus({ preventScroll: true }); } catch {}
      }
      box.querySelectorAll<HTMLButtonElement>("[data-quick-q]").forEach((qb) => {
        qb.addEventListener("click", () => {
          const inp = document.getElementById("fts-input") as HTMLInputElement | null;
          const clr = document.getElementById("fts-clear") as HTMLButtonElement | null;
          const val = qb.dataset.quickQ || "";
          if (inp) inp.value = val;
          if (clr) clr.hidden = !val.length;
          store.ftsQuery = val;
          void runFtsSearch();
        });
      });
      document.getElementById("btn-load-catalog")?.addEventListener("click", () => onEnsureCatalogCb?.());
      document.getElementById("btn-close-pool")?.addEventListener("click", () => {
        store.selectedAssetPool = "";
        renderFtsResultsOnly();
      });
      box.querySelectorAll<HTMLButtonElement>("[data-pool-id]").forEach((pb) => {
        pb.addEventListener("click", () => {
          const pid = pb.dataset.poolId || "";
          if (pid) void fetchPoolDetail(pid);
        });
      });
      box.querySelectorAll<HTMLButtonElement>("[data-pool-case]").forEach((cb) => {
        cb.addEventListener("click", () => {
          const cid = cb.dataset.poolCase || "";
          if (cid) onOpenCaseCb?.(cid);
        });
      });
      if (store.selectedAssetPool === "M5") {
        const m5Detail = store.poolDetailCache.M5;
        const galleryPlots: PlotMeta[] = Array.isArray(m5Detail?.items)
          ? m5Detail.items
              .filter((it: any) => typeof it?.asset_file === "string" && it.asset_file.trim())
              .map((it: any) => ({
                name: String(it.asset_file).trim(),
                ver: String(it.ver || ""),
                source: "gallery" as const,
              }))
          : [];
        box.querySelectorAll<HTMLButtonElement>("[data-gallery-idx]").forEach((gb) => {
          gb.addEventListener("click", () => {
            const idx = Number(gb.dataset.galleryIdx);
            if (Number.isInteger(idx) && idx >= 0 && idx < galleryPlots.length) {
              void openSingleViewer("__gallery__", galleryPlots, idx, gb);
            }
          });
        });
        const detailBox = document.getElementById("pool-detail-box");
        if (detailBox) {
          const listEl = detailBox.querySelector<HTMLElement>(".pool-items-list") || detailBox;
          observeVisibleThumbs(listEl, listEl);
        }
      }
      document.getElementById("btn-pool-more")?.addEventListener("click", () => {
        if (store.selectedAssetPool) void loadMorePoolItems(store.selectedAssetPool, false);
      });
      document.getElementById("btn-pool-all")?.addEventListener("click", () => {
        if (store.selectedAssetPool) void loadMorePoolItems(store.selectedAssetPool, true);
      });
      document.getElementById("btn-retry-pool")?.addEventListener("click", () => {
        if (store.selectedAssetPool) void fetchPoolDetail(store.selectedAssetPool, true);
      });
      if (pendingScrollPool) {
        pendingScrollPool = false;
        requestAnimationFrame(() => {
          document.getElementById("pool-detail-box")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        });
      }
    }
    return;
  }

  const hits: any[] = data.hits || [];
  const shownHits = showAllFtsHits || hits.length <= 5 ? hits : hits.slice(0, 5);
  const hidHits = hits.length - shownHits.length;
  const distPills = Object.entries(data.sw_dist || {})
    .map(([k, v]) => `<span class="pill p-muted">${esc(k)} ${v}</span>`)
    .join("");
  const staleHtml =
    err && store.fts.status === "stale_error"
      ? buildStaleBarHtml(err, getResourceTsLabel(store.fts), "btn-retry-fts-stale")
      : "";

  box.innerHTML = `
    ${staleHtml}
    <div class="sec-row" style="margin:2px 2px 6px">
      <span class="mono muted small">${data.count} 条命中 · ${data.elapsed_ms} ms</span>
      <div class="inline-pills">${distPills}</div>
    </div>
    <div class="fts-list">${
      shownHits.length
        ? shownHits
            .map(
              (h, i) => `<div class="card fts-item">
            <div class="sec-row">
              <span class="fts-title">${esc(h.title || h.id)}</span>
              <span class="inline-pills">
                <span class="pill p-ok" title="${esc(h.software)} ${esc(h.version)}">${esc(h.software)} ${esc(h.version)}</span>
                ${store.canContext ? `<button type="button" class="btn-action" data-cite="${i}">↗ 交给对话分析</button>` : ""}
              </span>
            </div>
            <div class="mono muted small truncate" title="${esc(h.path || h.id)}">${esc(h.path || h.id)}</div>
          </div>`,
            )
            .join("")
        : `<div class="empty-soft">无匹配条目，可放宽软件或版本筛选</div>`
    }</div>
    ${
      hits.length > 5
        ? `<button type="button" class="parity-more-btn" id="btn-fts-fold">${showAllFtsHits ? "收起检索结果（仅看 Top 5）▴" : `展开其余 ${hidHits} 条命中 ▾`}</button>`
        : ""
    }
  `;
  document.getElementById("btn-retry-fts-stale")?.addEventListener("click", () => void runFtsSearch());
  document.getElementById("btn-fts-fold")?.addEventListener("click", () => {
    showAllFtsHits = !showAllFtsHits;
    renderFtsResultsOnly();
  });
  box.querySelectorAll<HTMLButtonElement>("[data-cite]").forEach((b) => {
    b.addEventListener("click", () => {
      const h = getResourceData(store.fts)?.hits?.[Number(b.dataset.cite)];
      if (!h) return;
      void attachContext(
        `[Itasca 知识库条目]\nID: ${h.id}\n标题: ${h.title}\n软件/版本: ${h.software} ${h.version}\n路径: ${h.path}`,
        h.title || h.id,
      );
    });
  });
}
