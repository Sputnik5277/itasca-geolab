import {
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import { moveSlider, showToast } from "./shared/dom";
import { createPollController } from "./shared/poll";
import { app, renderAttachedBar } from "./shared/rpc";
import { store } from "./shared/store";
import { ALL_TABS, type TabId } from "./shared/types";
import { closeLightbox, fetchCases, onCasesTabActivated, syncCaseListCollapse } from "./tabs/cases";
import { isLightboxOpen } from "./shared/compare-viewer";
import { bindFtsCatalogCallbacks, clearPoolDetailCache, mountFtsShellOnce, renderFtsCatalogIfIdle } from "./tabs/fts";
import { bindLinksCallbacks, onLinksTabActivated, renderLinksView } from "./tabs/links";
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

function switchTab(t: TabId) {
  store.tab = t;
  // Close any open modal viewer and invalidate pending loads from another tab
  closeLightbox();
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

function bindShellControls() {
  document.querySelectorAll<HTMLButtonElement>(".tab-btn").forEach((b) => {
    b.addEventListener("click", () => switchTab((b.dataset.tab as TabId) || "pulse"));
  });
  document.getElementById("btn-refresh")?.addEventListener("click", triggerManualRefresh);
  document.getElementById("btn-poll")?.addEventListener("click", () => {
    if (poll.getCircuitState() === "open") {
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

  window.addEventListener("resize", () => {
    const topTabs = document.getElementById("top-tabs");
    moveSlider(topTabs, topTabs?.querySelector<HTMLElement>(".tab-btn.active") || null);
    const subSeg = document.getElementById("sub-seg");
    moveSlider(subSeg, subSeg?.querySelector<HTMLElement>(".seg-btn.active") || null);
    syncCaseListCollapse();
  });
  window.addEventListener("keydown", (e) => {
    if (isLightboxOpen()) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeLightbox();
      }
      return;
    }
    const activeEl = document.activeElement as HTMLElement | null;
    const tag = (activeEl?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || activeEl?.isContentEditable) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "1") switchTab("pulse");
    else if (e.key === "2") switchTab("cases");
    else if (e.key === "3") switchTab("parity");
    else if (e.key === "4") switchTab("fts");
    else if (e.key === "5") switchTab("links");
    else if (e.key === "r" || e.key === "R") triggerManualRefresh();
    else if (e.key === "/") {
      e.preventDefault();
      switchTab("fts");
      setTimeout(() => document.getElementById("fts-input")?.focus(), 30);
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
  bindShellControls();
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
  void fetchCases(undefined, true);
  poll.setEnabled(true, false);
}

void boot();
