import { buildFatalErrorCardHtml, buildStaleBarHtml, esc, showToast } from "../shared/dom";
import { IC } from "../shared/icons";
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
  if (store.poolDetailInFlight) {
    showToast("正在加载资产池明细，请稍候…");
    return;
  }
  if (!force && store.poolDetailCache[poolId]) {
    const closing = store.selectedAssetPool === poolId;
    store.selectedAssetPool = closing ? "" : poolId;
    poolDetailError = "";
    pendingScrollPool = !closing;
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
  } catch {
  } finally {
    poolLoadingMore = false;
    renderFtsResultsOnly();
  }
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
      const limit = poolVisibleLimits[selPool] || 40;
      const shownItems = detail.items.slice(0, limit);
      const totalItems = Number(detail.total ?? detail.items.length);
      const hasMoreToShow = shownItems.length < totalItems;
      const itemsHtml = shownItems
        .map((it: any) => {
          const tCls = it.tier === "PROMOTED" ? "p-ok" : it.tier === "DEMOTED" ? "p-err" : it.tier === "WATCH" ? "p-warn" : "p-muted";
          const caseBtn = it.case_id
            ? `<button type="button" class="btn-ghost-xs" data-pool-case="${esc(it.case_id)}">${esc(it.case_id.split("_")[0])} →</button>`
            : "";
          return `<div class="pool-item-row">
            <div class="sec-row">
              <span class="mono small truncate"><strong>${esc(it.id)}</strong> <span class="pill p-muted">${esc(it.subpool || "")}</span>${it.evidence_tier ? ` <span class="pill p-muted">${esc(it.evidence_tier)}</span>` : ""}</span>
              <span class="inline-pills">
                <span class="pill ${tCls}">${esc(it.tier)}</span>
                ${it.hits ? `<span class="pill p-ok mono">命中×${it.hits}</span>` : ""}
                ${caseBtn}
              </span>
            </div>
            <div class="small muted truncate" title="${esc(it.title)}">${esc(it.title)}</div>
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
      detailHtml = `<div class="pool-detail-box" id="pool-detail-box">
        <div class="sec-row" style="margin-bottom:6px">
          <span class="sec-title">${esc(detail.pool_id)} ${esc(detail.label || "")} 明细 (已显示 ${shownItems.length} / 共 ${totalItems})</span>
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
      const topPreview = (p.top_items || [])
        .slice(0, 2)
        .map((it: any) => `<div class="small muted truncate">${esc(it.id)}${it.hits ? ` (${it.hits}次)` : ""} · ${esc(it.title)}</div>`)
        .join("");
      const subBadges = Object.entries(p.subpools || {})
        .slice(0, 4)
        .map(([k, v]) => `<span class="pill p-muted">${esc(k)} ${v}</span>`)
        .join("");
      const stateTag = isSel
        ? (store.poolDetailInFlight && !detail ? "加载中…" : "已展开 ▾")
        : "明细 ▸";
      const cardBtn = `<button type="button" class="pool-card${isSel ? " selected" : ""}" data-pool-id="${esc(p.id)}" aria-expanded="${isSel}">
        <div class="sec-row">
          <span class="mono small"><strong>${esc(p.id)}</strong> ${esc(p.label)}</span>
          <span class="inline-pills">
            <span class="pill p-muted">${p.host === "mac" ? "Mac" : "Win"}</span>
            <span class="pill p-accent mono">${p.count}</span>
            <span class="pill ${isSel ? "p-accent" : "p-muted"}">${stateTag}</span>
          </span>
        </div>
        <div class="inline-pills" style="margin-top:4px">
          <span class="pill p-ok">P:${pCnt.PROMOTED ?? 0}</span>
          <span class="pill p-warn">W:${pCnt.WATCH ?? 0}</span>
          <span class="pill p-muted">H:${pCnt.HELD ?? 0}</span>
          ${(pCnt.DEMOTED ?? 0) > 0 ? `<span class="pill p-err">D:${pCnt.DEMOTED}</span>` : ""}
          <span class="pill p-muted mono">Intake:${p.intake_hits ?? 0}</span>
        </div>
        ${subBadges ? `<div class="inline-pills" style="margin-top:4px">${subBadges}</div>` : ""}
        ${topPreview ? `<div class="pool-top-list" style="margin-top:4px">${topPreview}</div>` : ""}
      </button>`;
      return isSel && detailHtml ? `${cardBtn}${detailHtml}` : cardBtn;
    })
    .join("");

  return `<div class="card" id="fts-asset-catalog">
    <div class="sec-row" style="margin-bottom:6px">
      <span class="sec-title">7 池常驻资产目录（双态总览）</span>
      <span class="inline-pills">
        <span class="pill p-accent mono">总库存 ${cat.total_assets ?? 0}</span>
        <span class="pill p-ok">PROMOTED ${pc.PROMOTED ?? 0}</span>
        <span class="pill p-warn">WATCH ${pc.WATCH ?? 0}</span>
        <span class="pill p-muted">HELD ${pc.HELD ?? 0}</span>
        ${(pc.DEMOTED ?? 0) > 0 ? `<span class="pill p-err">DEMOTED ${pc.DEMOTED}</span>` : ""}
        <span class="pill p-muted mono">Intake 命中 ${cat.total_intake_hits ?? 0}</span>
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
    });
  });
  pane.querySelectorAll<HTMLButtonElement>("[data-vf]").forEach((b) => {
    b.addEventListener("click", () => {
      store.ftsVf = b.dataset.vf || "";
      pane.querySelectorAll<HTMLButtonElement>("[data-vf]").forEach((x) => x.classList.toggle("active", x === b));
      if (store.ftsQuery.trim()) void runFtsSearch();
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
      const starters = ["flatjoint", "巴西劈裂", "bond_break", "ratio-average"];
      box.innerHTML = `<div class="card empty-soft">
        <div>输入命令或中文关键词检索 FTS5 知识库（清空检索秒回 7 池总览）</div>
        <div class="fts-quick-row">${starters.map((q) => `<button type="button" class="chip" data-quick-q="${esc(q)}">${esc(q)}</button>`).join("")}</div>
      </div>
      ${buildCatalogRestingHtml()}`;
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
