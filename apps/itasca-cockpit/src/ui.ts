import {
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import { esc, moveSlider, showToast } from "./shared/dom";
import { applyPlainMode, isPlainMode, readSavedPlainMode } from "./shared/plain";
import { createPollController } from "./shared/poll";
import { app, renderAttachedBar } from "./shared/rpc";
import { store } from "./shared/store";
import { ALL_TABS, type DetailSubTab, type TabId, getResourceData } from "./shared/types";
import {
  bindCasesViewStateChange,
  clearCasesBrush,
  closeLightbox,
  fetchCases,
  onCasesTabActivated,
  openCasePlotByName,
  stepCaseSelection,
  syncCaseListCollapse,
} from "./tabs/cases";
import { isLightboxOpen } from "./shared/compare-viewer";
import { bindFtsCatalogCallbacks, clearPoolDetailCache, mountFtsShellOnce, renderFtsCatalogIfIdle } from "./tabs/fts";
import { bindLinksCallbacks, closeLinksDrawer, isLinksDrawerOpen, onLinksTabActivated, renderLinksView } from "./tabs/links";
import { bindParityNavigation, fetchParityEvolution, onParityTabActivated } from "./tabs/parity";
import {
  bindPulseCaseJump,
  bindPulseCatalogCallbacks,
  bindPulseLinkCallbacks,
  bindPulsePollController,
  fetchHostStatus,
  patchPulseView,
  refreshPulseTraceIfNeeded,
  renderPulseRestingCatalogBar,
} from "./tabs/pulse";

const poll = createPollController(async () => {
  await fetchHostStatus(false);
  if (store.tab === "cases") await fetchCases(undefined, true);
  else if (store.tab === "pulse") await refreshPulseTraceIfNeeded(false);
});

const openCaseFromOtherTab = (cid: string) => {
  store.userPickedSubTab = false;
  if (store.casesInFlight) store.caseReqSeq++;
  switchTab("cases");
  void fetchCases(cid, false);
};

bindPulsePollController(poll);
bindPulseCaseJump(openCaseFromOtherTab);
bindPulseLinkCallbacks({
  onOpenLinks: () => switchTab("links"),
  onLinkUpdated: () => renderLinksView(),
});
bindPulseCatalogCallbacks({
  onOpenCatalog: () => switchTab("fts"),
  onEnsureCatalog: () => void fetchParityEvolution(false),
  onOpenCases: (cid?: string) => (cid ? openCaseFromOtherTab(cid) : switchTab("cases")),
});
bindFtsCatalogCallbacks({
  onEnsureCatalog: () => {
    clearPoolDetailCache(true);
    void fetchParityEvolution(true);
  },
  onOpenCase: openCaseFromOtherTab,
});
bindParityNavigation(openCaseFromOtherTab, () => {
  renderFtsCatalogIfIdle();
  renderPulseRestingCatalogBar();
});
bindLinksCallbacks({
  onRefresh: triggerManualRefresh,
  onSwitchTab: switchTab,
  onOpenCase: openCaseFromOtherTab,
  pollCtrl: poll,
});

const VIEW_STATE_KEY = "itasca_cockpit_view_v1";
const VALID_SUB_TABS: DetailSubTab[] = ["overview", "log", "plots"];

function saveViewState(): void {
  const payload = {
    tab: store.tab,
    caseId: store.selectedCase || "",
    subTab: store.userPickedSubTab ? store.subTab : "",
  };
  try {
    sessionStorage.setItem(VIEW_STATE_KEY, JSON.stringify(payload));
  } catch {}
  try {
    const params = new URLSearchParams();
    if (payload.tab && payload.tab !== "pulse") params.set("tab", payload.tab);
    if (payload.caseId) params.set("case", payload.caseId);
    if (payload.subTab) params.set("sub", payload.subTab);
    if (isPlainMode()) params.set("plain", "1");
    const nextHash = params.toString() ? `#${params.toString()}` : "";
    if (window.location.hash !== nextHash) {
      window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}${nextHash}`);
    }
  } catch {}
}

function restoreViewState(): { tab: TabId; caseId: string; subTab: DetailSubTab | "" } {
  const out: { tab: TabId; caseId: string; subTab: DetailSubTab | "" } = { tab: "pulse", caseId: "", subTab: "" };
  try {
    const raw = sessionStorage.getItem(VIEW_STATE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed?.tab && ALL_TABS.includes(parsed.tab)) out.tab = parsed.tab;
      if (typeof parsed?.caseId === "string") out.caseId = parsed.caseId;
      if (parsed?.subTab && VALID_SUB_TABS.includes(parsed.subTab)) out.subTab = parsed.subTab;
    }
  } catch {}
  try {
    const h = window.location.hash.replace(/^#/, "");
    if (h) {
      const params = new URLSearchParams(h);
      const ht = params.get("tab") as TabId | null;
      const hc = params.get("case");
      const hs = params.get("sub") as DetailSubTab | null;
      if (ht && ALL_TABS.includes(ht)) out.tab = ht;
      if (hc) out.caseId = hc;
      if (hs && VALID_SUB_TABS.includes(hs)) out.subTab = hs;
    }
  } catch {}
  return out;
}

bindCasesViewStateChange(saveViewState);

function togglePlainMode(): void {
  const next = !isPlainMode();
  applyPlainMode(
    next,
    true,
    () => {
      const topTabs = document.getElementById("top-tabs");
      moveSlider(topTabs, topTabs?.querySelector<HTMLElement>(".tab-btn.active") || null);
      const subSeg = document.getElementById("sub-seg");
      moveSlider(subSeg, subSeg?.querySelector<HTMLElement>(".seg-btn.active") || null);
    },
    () => {
      if (store.tab === "links") renderLinksView(true);
    },
  );
  saveViewState();
}

function switchTab(t: TabId) {
  store.tab = t;
  // Close any open modal viewer, help/cmd modal, or slide-over drawer and invalidate pending loads from another tab
  closeLightbox();
  closeHelpModal();
  closeCmdModal();
  closeLinksDrawer();
  saveViewState();
  store.lightboxReqSeq++;
  const tabSeg = document.getElementById("top-tabs");
  let activeBtn: HTMLElement | null = null;
  document.querySelectorAll<HTMLButtonElement>(".tab-btn").forEach((b) => {
    const isAct = b.dataset.tab === t;
    b.classList.toggle("active", isAct);
    if (isAct) activeBtn = b;
  });
  moveSlider(tabSeg, activeBtn);

  ALL_TABS.forEach((id) => {
    const p = document.getElementById(`pane-${id}`);
    if (p) p.classList.toggle("active", id === t);
  });

  if (t === "cases") {
    onCasesTabActivated();
  } else if (t === "parity") {
    onParityTabActivated();
  } else if (t === "fts") {
    mountFtsShellOnce();
    if (!store.ftsQuery.trim() && store.parity.status === "idle" && !store.parityInFlight) {
      void fetchParityEvolution(false);
    } else {
      renderFtsCatalogIfIdle();
    }
  } else if (t === "links") {
    onLinksTabActivated();
  }
}

function triggerManualRefresh() {
  if (!store.hostInFlight) poll.resetCircuitForManualRetry();
  void fetchHostStatus(true);
  if (store.tab === "pulse") void refreshPulseTraceIfNeeded(true);
  else if (store.tab === "cases") void fetchCases(undefined, false);
  else if (store.tab === "parity") {
    clearPoolDetailCache(false);
    void fetchParityEvolution(true);
  } else if (store.tab === "fts") {
    clearPoolDetailCache(true);
    void fetchParityEvolution(true);
  }
}

const SKINS = [
  { id: "", label: "皮肤" },
  { id: "dark", label: "海蓝金" },
  { id: "mist", label: "雾绿" },
  { id: "paper", label: "暖纸" },
] as const;

function applyVersionASkin(skinId: string): void {
  const root = document.documentElement;
  if (skinId) root.dataset.skin = skinId;
  else root.removeAttribute("data-skin");
  const txt = document.querySelector("#btn-skin .skin-txt");
  const entry = SKINS.find((s) => s.id === skinId) || SKINS[0];
  if (txt) txt.textContent = entry.label;
  try {
    if (skinId) {
      localStorage.setItem("itasca_pilot_skin", skinId);
      localStorage.setItem("v35_theme", skinId);
      localStorage.setItem("geolab-arch-theme", skinId);
    } else {
      localStorage.removeItem("itasca_pilot_skin");
    }
  } catch {}
}

function cycleVersionASkin(): void {
  const cur = document.documentElement.dataset.skin || "";
  const idx = SKINS.findIndex((s) => s.id === cur);
  const next = SKINS[(idx + 1) % SKINS.length];
  applyVersionASkin(next.id);
}

const HELP_TAB_GUIDES: Record<TabId, { name: string; doWhat: string; tips: string }> = {
  pulse: {
    name: "1·脉搏（算力与进度总览）",
    doWhat: "看模拟机 CPU/内存、求解器是否卡住、主 Agent 与督察时间线。",
    tips: "切「故事流 / 泳道」复盘多智能体协作；有正在跑的算例点标题直跳详情。",
  },
  cases: {
    name: "2·算例（物性、M1–M7 与审图）",
    doWhat: "看单个算例的 M1–M7 阶段血缘、多工况标定误差、裂纹与成图。",
    tips: "点 M1–M7 节点查明细；点标定表行联动筛图；点图全屏放大，点「钉选A → 对比A」同屏卷帘对标。",
  },
  parity: {
    name: "3·对标（跨算例与版本矩阵）",
    doWhat: "横向比较各算例物理达标率、误差趋势与 7 池资产演进。",
    tips: "点表头排序；点算例名直接切到「2·算例」深挖。",
  },
  fts: {
    name: "4·知识库（115k 官方命令与案例）",
    doWhat: "秒查 PFC / FLAC3D / 3DEC / UDEC 命令语法、FISH 与工程案例。",
    tips: "按 / 键聚焦搜索框；可按软件与版本过滤，空搜索态可浏览 7 池资产目录。",
  },
  links: {
    name: "5·链路（双机架构与排障拓扑）",
    doWhat: "排查 Mac 主控、:19080 GeoLab、模拟机 SSH 与 Web 桥接通断。",
    tips: "点任意节点展开右侧诊断抽屉，按 Esc 或遮罩关闭。",
  },
};

const HELP_GLOSSARY: Array<[string, string]> = [
  ["M1–M7", "科研仿真 7 阶段闭环：指令→理论→代码→试算→标定→出图→验收"],
  ["吸收旧砖 / 回跳", "复用已有物理成品或失败后回退上游阶段重算的因果审计记录"],
  ["L1 锁", "同一算例互斥文件锁，防止两个求解进程同时改写 SAV/日志"],
  ["准静态能比", "动能 / 边界功 < 1%，确保静态加载未受惯性冲击失真"],
  ["RSI / CFC", "科研仿真指数 / 跨算例一致性检查指标"],
  ["Paired", "已自动配对的「论文原图 vs 仿真复现图」，支持一键同屏对标"],
  ["19080 原语", "Mac 单脑主控 GeoLab v2 的 7 个标准提交/渲染/验真接口"],
  ["实时轮询", "求解运行时自动每 5 秒刷新；连续失败会自动熔断，点「实时」恢复"],
];

let helpTriggerEl: HTMLElement | null = null;

function isHelpModalOpen(): boolean {
  const dlg = document.getElementById("help-modal") as HTMLDialogElement | null;
  return Boolean(dlg && dlg.open);
}

function closeHelpModal(): void {
  const dlg = document.getElementById("help-modal") as HTMLDialogElement | null;
  if (!dlg || !dlg.open) return;
  if (typeof dlg.close === "function") dlg.close();
  else dlg.removeAttribute("open");
  const prev = helpTriggerEl;
  helpTriggerEl = null;
  if (prev && prev.isConnected) {
    try { prev.focus({ preventScroll: true }); } catch {}
  }
}

function openHelpModal(trigger?: HTMLElement | null): void {
  const dlg = document.getElementById("help-modal") as HTMLDialogElement | null;
  if (!dlg) return;
  if (dlg.open) {
    closeHelpModal();
    return;
  }
  closeCmdModal();
  closeLinksDrawer();
  helpTriggerEl = trigger ?? (document.activeElement as HTMLElement | null);
  const curTab = store.tab;
  const cur = HELP_TAB_GUIDES[curTab];
  const otherTabs = ALL_TABS.filter((t) => t !== curTab);
  dlg.innerHTML = `
    <div class="cm-shell">
      <div class="cm-head">
        <span id="help-modal-title" class="cm-title">操作速览与术语表</span>
        <button type="button" class="btn-ghost-xs" id="btn-help-close">关闭 (Esc)</button>
      </div>
      <div class="cm-body">
        <div class="cm-sec cm-cur">
          <div class="cm-sec-h">当前页：${esc(cur.name)}</div>
          <div class="cm-item"><strong>看什么：</strong>${esc(cur.doWhat)}</div>
          <div class="cm-item"><strong>怎么点：</strong>${esc(cur.tips)}</div>
        </div>
        <div class="cm-sec">
          <div class="cm-sec-h">5 个页面速查（点击直达）</div>
          <div class="cm-grid">
            ${otherTabs
              .map((t) => {
                const g = HELP_TAB_GUIDES[t];
                return `<button type="button" class="btn-ghost-xs" data-help-jump="${t}" style="text-align:left;padding:6px 8px;height:auto;white-space:normal"><strong>${esc(g.name)}</strong><div class="small muted" style="margin-top:2px">${esc(g.doWhat)}</div></button>`;
              })
              .join("")}
          </div>
        </div>
        <div class="cm-sec">
          <div class="cm-sec-h">高频术语白话</div>
          <div class="cm-grid">
            ${HELP_GLOSSARY.map(([k, v]) => `<div class="cm-item"><strong>${esc(k)}</strong>：${esc(v)}</div>`).join("")}
          </div>
        </div>
        <div class="cm-sec">
          <div class="cm-sec-h">快捷键</div>
          <div class="cm-grid">
            <div class="cm-item"><span class="cm-kbd">⌘K</span> 全局命令 / 算例 / 图件直达</div>
            <div class="cm-item"><span class="cm-kbd">1</span>–<span class="cm-kbd">5</span> 切换 5 个页面</div>
            <div class="cm-item"><span class="cm-kbd">J</span> / <span class="cm-kbd">K</span> 算例页上下切换算例</div>
            <div class="cm-item"><span class="cm-kbd">/</span> 直达知识库搜索</div>
            <div class="cm-item"><span class="cm-kbd">R</span> 手动刷新当前页</div>
            <div class="cm-item"><span class="cm-kbd">?</span> 打开 / 关闭本速览</div>
            <div class="cm-item"><span class="cm-kbd">Esc</span> 关闭弹窗或清除工况筛选</div>
            <div class="cm-item"><span class="cm-kbd">←</span><span class="cm-kbd">→</span> <span class="cm-kbd">+</span><span class="cm-kbd">-</span><span class="cm-kbd">0</span> 灯箱切图与缩放</div>
          </div>
        </div>
      </div>
    </div>
  `;
  if (typeof dlg.showModal === "function") dlg.showModal();
  else dlg.setAttribute("open", "");
  document.getElementById("btn-help-close")?.addEventListener("click", closeHelpModal);
  dlg.querySelectorAll<HTMLButtonElement>("[data-help-jump]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.helpJump as TabId;
      closeHelpModal();
      if (ALL_TABS.includes(target)) switchTab(target);
    });
  });
  document.getElementById("btn-help-close")?.focus({ preventScroll: true });
}

interface CmdItem {
  title: string;
  sub: string;
  tag: string;
  hay: string;
  run: () => void;
}

let cmdTriggerEl: HTMLElement | null = null;
let cmdItemsAll: CmdItem[] = [];
let cmdItemsFiltered: CmdItem[] = [];
let cmdActiveIdx = 0;

function isCmdModalOpen(): boolean {
  const dlg = document.getElementById("cmd-modal") as HTMLDialogElement | null;
  return Boolean(dlg && dlg.open);
}

function closeCmdModal(): void {
  const dlg = document.getElementById("cmd-modal") as HTMLDialogElement | null;
  if (!dlg || !dlg.open) return;
  if (typeof dlg.close === "function") dlg.close();
  else dlg.removeAttribute("open");
  const prev = cmdTriggerEl;
  cmdTriggerEl = null;
  if (prev && prev.isConnected) {
    try { prev.focus({ preventScroll: true }); } catch {}
  }
}

function buildCmdItems(): CmdItem[] {
  const items: CmdItem[] = [];
  ALL_TABS.forEach((t, idx) => {
    const g = HELP_TAB_GUIDES[t];
    items.push({
      title: g.name,
      sub: g.doWhat,
      tag: `Tab ${idx + 1}`,
      hay: `${g.name} ${g.doWhat} ${t} tab ${idx + 1}`.toLowerCase(),
      run: () => switchTab(t),
    });
  });

  const casesData = getResourceData(store.cases);
  const casesList: any[] = casesData?.cases || [];
  casesList.forEach((c) => {
    const cid = String(c.case_id || "");
    if (!cid) return;
    const sub = `${c.stage || ""}${c.updated ? ` · ${c.updated}` : ""}`;
    items.push({
      title: cid,
      sub: sub || "切换到此算例",
      tag: "算例",
      hay: `${cid} ${c.stage || ""} case 算例`.toLowerCase(),
      run: () => openCaseFromOtherTab(cid),
    });
  });

  const det = casesData?.detail;
  const plots: any[] = det?.plots || [];
  plots.forEach((p) => {
    const pname = String(p.name || "");
    if (!pname) return;
    items.push({
      title: pname,
      sub: `${det.case_id} · 全屏审图`,
      tag: "图件",
      hay: `${pname} ${det.case_id} ${p.role || ""} plot 图件`.toLowerCase(),
      run: () => {
        if (store.tab !== "cases") switchTab("cases");
        if (!openCasePlotByName(pname)) showToast("图件暂不可用");
      },
    });
  });

  if (store.brushedGroup) {
    const bg = store.brushedGroup;
    items.push({
      title: `清除工况筛选（${bg}）`,
      sub: "恢复全部图件排序与显示",
      tag: "动作",
      hay: `清除筛选 brush ${bg} clear`.toLowerCase(),
      run: () => {
        if (clearCasesBrush()) showToast("已清除工况筛选");
      },
    });
  }
  items.push(
    {
      title: "手动刷新当前页",
      sub: "立即重新探测模拟机与当前模块数据",
      tag: "R",
      hay: "刷新 refresh reload r".toLowerCase(),
      run: () => triggerManualRefresh(),
    },
    {
      title: "切换主题皮肤",
      sub: "自动 / 海蓝金 / 雾绿 / 暖纸 循环切换",
      tag: "皮肤",
      hay: "皮肤 主题 theme skin dark mist paper".toLowerCase(),
      run: () => cycleVersionASkin(),
    },
    {
      title: poll.isEnabled() ? "暂停 5s 自动实时刷新" : "开启 5s 自动实时刷新",
      sub: "在自动轮询与手动刷新之间切换",
      tag: "实时",
      hay: "实时 轮询 poll auto refresh".toLowerCase(),
      run: () => {
        const next = !poll.isEnabled();
        poll.setEnabled(next, true);
        showToast(next ? "已开启 5s 自动实时刷新" : "已切回手动刷新");
      },
    },
    {
      title: isPlainMode() ? "切回专业术语模式" : "开启全局白话模式 🌱",
      sub: "一键把全站 5 页专业术语实时转为通俗大白话（并展开每页导读）",
      tag: "白话",
      hay: "白话 专业 翻译 通俗 人话 plain simple".toLowerCase(),
      run: () => togglePlainMode(),
    },
    {
      title: "打开操作速览与术语表",
      sub: "查看当前页指南、高频术语白话与快捷键",
      tag: "?",
      hay: "帮助 术语 快捷键 help glossary ?".toLowerCase(),
      run: () => openHelpModal(document.getElementById("btn-help")),
    },
    {
      title: "直达知识库搜索",
      sub: "切到 4·知识库并聚焦检索框",
      tag: "/",
      hay: "知识库 搜索 fts search /".toLowerCase(),
      run: () => {
        switchTab("fts");
        setTimeout(() => document.getElementById("fts-input")?.focus(), 30);
      },
    },
  );
  return items;
}

function renderCmdList(query: string): void {
  const listEl = document.getElementById("cmd-list");
  if (!listEl) return;
  const toks = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  cmdItemsFiltered = (toks.length
    ? cmdItemsAll.filter((it) => toks.every((tok) => it.hay.includes(tok)))
    : cmdItemsAll
  ).slice(0, 32);
  if (cmdActiveIdx >= cmdItemsFiltered.length) cmdActiveIdx = 0;
  if (!cmdItemsFiltered.length) {
    listEl.innerHTML = `<div class="small muted" style="padding:14px;text-align:center">无匹配命令、算例或图件</div>`;
    return;
  }
  listEl.innerHTML = cmdItemsFiltered
    .map(
      (it, idx) => `<button type="button" class="cmd-item${idx === cmdActiveIdx ? " active" : ""}" data-cmd-idx="${idx}">
        <span class="cmd-item-main">
          <span class="cmd-item-title">${esc(it.title)}</span>
          <span class="cmd-item-sub">${esc(it.sub)}</span>
        </span>
        <span class="cmd-tag">${esc(it.tag)}</span>
      </button>`,
    )
    .join("");
  listEl.querySelectorAll<HTMLButtonElement>("[data-cmd-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const i = Number(btn.dataset.cmdIdx || 0);
      const picked = cmdItemsFiltered[i];
      closeCmdModal();
      picked?.run();
    });
  });
}

function openCmdModal(trigger?: HTMLElement | null): void {
  const dlg = document.getElementById("cmd-modal") as HTMLDialogElement | null;
  if (!dlg || isLightboxOpen()) return;
  if (dlg.open) {
    closeCmdModal();
    return;
  }
  closeHelpModal();
  closeLinksDrawer();
  cmdTriggerEl = trigger ?? (document.activeElement as HTMLElement | null);
  cmdItemsAll = buildCmdItems();
  cmdActiveIdx = 0;
  dlg.innerHTML = `
    <div class="cm-shell">
      <div class="cmd-input-wrap">
        <span class="cm-kbd">⌘K</span>
        <input id="cmd-input" class="cmd-input" type="search" autocomplete="off" placeholder="输入页面、算例名、图件名或动作…" />
        <button type="button" class="btn-ghost-xs" id="btn-cmd-close">Esc</button>
      </div>
      <div class="cmd-list" id="cmd-list" role="listbox"></div>
      <div class="cmd-foot">
        <span>↑↓ 选择 · Enter 直达 · Esc 关闭</span>
        <span>${cmdItemsAll.length} 项可直达</span>
      </div>
    </div>
  `;
  if (typeof dlg.showModal === "function") dlg.showModal();
  else dlg.setAttribute("open", "");
  renderCmdList("");
  const input = document.getElementById("cmd-input") as HTMLInputElement | null;
  document.getElementById("btn-cmd-close")?.addEventListener("click", closeCmdModal);
  input?.addEventListener("input", () => {
    cmdActiveIdx = 0;
    renderCmdList(input.value);
  });
  input?.addEventListener("keydown", (e) => {
    if (e.isComposing || (e as any).keyCode === 229) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!cmdItemsFiltered.length) return;
      e.preventDefault();
      const delta = e.key === "ArrowDown" ? 1 : -1;
      cmdActiveIdx = (cmdActiveIdx + delta + cmdItemsFiltered.length) % cmdItemsFiltered.length;
      renderCmdList(input.value);
      document.querySelector<HTMLElement>(`#cmd-list [data-cmd-idx="${cmdActiveIdx}"]`)?.scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter") {
      e.preventDefault();
      const picked = cmdItemsFiltered[cmdActiveIdx];
      closeCmdModal();
      picked?.run();
    }
  });
  input?.focus({ preventScroll: true });
}

function bindShellControls() {
  document.querySelectorAll<HTMLButtonElement>(".tab-btn").forEach((b) => {
    b.addEventListener("click", () => switchTab((b.dataset.tab as TabId) || "pulse"));
  });
  try {
    const saved =
      localStorage.getItem("itasca_pilot_skin") ||
      localStorage.getItem("v35_theme") ||
      localStorage.getItem("geolab-arch-theme") ||
      "";
    applyVersionASkin(SKINS.some((s) => s.id === saved) ? saved : "");
  } catch {}
  document.getElementById("btn-plain")?.addEventListener("click", togglePlainMode);
  document.getElementById("btn-cmd")?.addEventListener("click", (e) => {
    openCmdModal(e.currentTarget as HTMLElement);
  });
  document.getElementById("btn-help")?.addEventListener("click", (e) => {
    openHelpModal(e.currentTarget as HTMLElement);
  });
  document.getElementById("btn-skin")?.addEventListener("click", cycleVersionASkin);
  document.getElementById("btn-refresh")?.addEventListener("click", triggerManualRefresh);
  document.getElementById("btn-poll")?.addEventListener("click", () => {
    const cs = poll.getCircuitState();
    if (cs === "open" || cs === "half_open") {
      poll.setEnabled(true, true);
      showToast("已重新探测并恢复 5s 自动刷新");
      return;
    }
    const next = !poll.isEnabled();
    poll.setEnabled(next, true);
    showToast(next ? "已开启 5s 自动实时刷新" : "已切回手动刷新");
  });

  const dlg = document.getElementById("lightbox") as HTMLDialogElement | null;
  dlg?.addEventListener("cancel", (e) => {
    e.preventDefault();
    closeLightbox();
  });
  dlg?.addEventListener("click", (e) => {
    if (e.target === dlg) closeLightbox();
  });

  const helpDlg = document.getElementById("help-modal") as HTMLDialogElement | null;
  helpDlg?.addEventListener("cancel", (e) => {
    e.preventDefault();
    closeHelpModal();
  });
  helpDlg?.addEventListener("click", (e) => {
    if (e.target === helpDlg) closeHelpModal();
  });

  const cmdDlg = document.getElementById("cmd-modal") as HTMLDialogElement | null;
  cmdDlg?.addEventListener("cancel", (e) => {
    e.preventDefault();
    closeCmdModal();
  });
  cmdDlg?.addEventListener("click", (e) => {
    if (e.target === cmdDlg) closeCmdModal();
  });

  window.addEventListener("resize", () => {
    const topTabs = document.getElementById("top-tabs");
    moveSlider(topTabs, topTabs?.querySelector<HTMLElement>(".tab-btn.active") || null);
    const subSeg = document.getElementById("sub-seg");
    moveSlider(subSeg, subSeg?.querySelector<HTMLElement>(".seg-btn.active") || null);
    syncCaseListCollapse();
  });
  window.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && !e.altKey && (e.key === "k" || e.key === "K")) {
      if (isLightboxOpen()) return;
      e.preventDefault();
      openCmdModal(document.getElementById("btn-cmd"));
      return;
    }
    if (isLightboxOpen()) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeLightbox();
      }
      return;
    }
    if (isCmdModalOpen()) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeCmdModal();
      }
      return;
    }
    if (isHelpModalOpen()) {
      if (e.key === "Escape" || e.key === "?") {
        e.preventDefault();
        closeHelpModal();
      }
      return;
    }
    if (isLinksDrawerOpen()) return;
    const activeEl = document.activeElement as HTMLElement | null;
    const tag = (activeEl?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || activeEl?.isContentEditable) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "Escape") {
      if (store.tab === "cases" && clearCasesBrush()) {
        e.preventDefault();
        showToast("已清除工况筛选");
      }
    } else if (e.key === "?") {
      e.preventDefault();
      openHelpModal(document.getElementById("btn-help"));
    } else if (e.key === "1") switchTab("pulse");
    else if (e.key === "2") switchTab("cases");
    else if (e.key === "3") switchTab("parity");
    else if (e.key === "4") switchTab("fts");
    else if (e.key === "5") switchTab("links");
    else if (e.key === "r" || e.key === "R") triggerManualRefresh();
    else if (e.key === "/") {
      e.preventDefault();
      switchTab("fts");
      setTimeout(() => document.getElementById("fts-input")?.focus(), 30);
    } else if ((e.key === "j" || e.key === "J") && store.tab === "cases") {
      e.preventDefault();
      stepCaseSelection(1);
    } else if ((e.key === "k" || e.key === "K") && store.tab === "cases") {
      e.preventDefault();
      stepCaseSelection(-1);
    }
  });
}

app.ontoolinput = () => {};
app.ontoolresult = (result: any) => {
  const sc = result?.structuredContent;
  if (sc?.initialCase) {
    store.userPickedSubTab = false;
    if (store.casesInFlight) store.caseReqSeq++;
    void fetchCases(sc.initialCase, false);
  }
  if (sc?.initialTab && ALL_TABS.includes(sc.initialTab)) switchTab(sc.initialTab);
};
app.onhostcontextchanged = (ctx: any) => {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

async function boot() {
  const restored = restoreViewState();
  store.tab = restored.tab;
  if (restored.caseId) store.selectedCase = restored.caseId;
  if (restored.subTab) {
    store.subTab = restored.subTab;
    store.userPickedSubTab = true;
  }
  bindShellControls();
  if (readSavedPlainMode()) {
    applyPlainMode(true, false, () => {
      const topTabs = document.getElementById("top-tabs");
      moveSlider(topTabs, topTabs?.querySelector<HTMLElement>(".tab-btn.active") || null);
    });
  }
  poll.attachVisibilityListener();
  mountFtsShellOnce();
  patchPulseView();
  requestAnimationFrame(() => switchTab(store.tab));
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  const caps: any = app.getHostCapabilities() || {};
  store.canContext = Boolean(caps.updateModelContext);
  renderAttachedBar();
  void fetchHostStatus(false);
  void fetchCases(restored.caseId || undefined, true);
  poll.setEnabled(true, false);
}

void boot();
