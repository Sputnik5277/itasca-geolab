import { buildFatalErrorCardHtml, buildStaleBarHtml, esc } from "../shared/dom";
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
        <div>输入命令或中文关键词检索 FTS5 知识库</div>
        <div class="fts-quick-row">${starters.map((q) => `<button type="button" class="chip" data-quick-q="${esc(q)}">${esc(q)}</button>`).join("")}</div>
      </div>`;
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
