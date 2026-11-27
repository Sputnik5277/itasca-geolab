import { copyTextToClipboard, esc, hideToast, reducedMotion, restoreToastToBody, safeImgDataUri, showToast } from "./dom";
import {
  acquireComparePriority,
  clearComparePriority,
  getCachedPlotFallback,
  loadPlotImage,
  plotCache,
  plotCacheKey,
  releaseComparePriority,
} from "./plot-cache";
import { attachContext } from "./rpc";
import { store } from "./store";

export type CompareMode = "side" | "blink" | "onion" | "swipe" | "diff";
export type BackdropMode = "theme" | "light" | "gray";

export interface PlotMeta {
  name: string;
  kb?: number;
  ver?: string;
  updated?: string;
  role?: string;
  source?: "case" | "roadmap" | "theory" | "gallery";
  w?: number;
  h?: number;
}

function normPlotSource(source?: string): "case" | "roadmap" | "theory" | "gallery" {
  if (source === "roadmap") return "roadmap";
  if (source === "theory") return "theory";
  if (source === "gallery") return "gallery";
  return "case";
}

function isViewerInContext(caseId: string, srcKind: string): boolean {
  if (srcKind === "gallery") return store.tab === "fts";
  return store.tab === "cases" && store.selectedCase === caseId;
}

export interface PlotPairMeta {
  fig: string;
  ref: string;
  sim: string;
  same_size?: boolean;
  ar_diff_pct?: number | null;
}

interface ViewerState {
  kind: "single" | "compare";
  caseId: string;
  plotList: PlotMeta[];
  plotPairs: PlotPairMeta[];
  index: number;
  targetIndex: number;
  imgA: any;
  imgB: any | null;
  roleA?: string;
  roleB?: string;
  mode: CompareMode;
  blinkShowB: boolean;
  onionPct: number;
  swipePct: number;
  zoom: number;
  panX: number; // normalized [-0.5, 0.5] of viewport width
  panY: number; // normalized [-0.5, 0.5] of viewport height
  loadedMaxWidth: number;
  hdLoading: boolean;
  uhdRequested: boolean;
  sameSize: boolean;
  arDiffPct: number | null;
  backdrop: BackdropMode;
  titleHint: string;
  onPinChange?: () => void;
}

function backdropClass(b: BackdropMode): string {
  return b === "light" ? " cmp-bg-light" : b === "gray" ? " cmp-bg-gray" : "";
}

function backdropLabel(b: BackdropMode): string {
  return b === "light" ? "画布:白" : b === "gray" ? "画布:灰" : "画布:自动";
}

function cycleBackdrop(b: BackdropMode): BackdropMode {
  return b === "theme" ? "light" : b === "light" ? "gray" : "theme";
}

function slotRoleLabel(role: string | undefined, slot: "A" | "B"): string {
  if (role === "ref") return "论文原图/基准";
  if (role === "sim") return "仿真实测";
  return slot === "A" ? "左图" : "右图";
}

let viewer: ViewerState | null = null;
let keyHandlerBound = false;
let renderGen = 0;
let closeSeq = 0;
let isClosing = false;
const activeRafs = new Set<number>();
let roiTimer: ReturnType<typeof setTimeout> | null = null;
let roiSeq = 0;
let activeRoiBox: { x: number; y: number; w: number; h: number; zoom: number } | null = null;

function clearRoiOverlay() {
  if (roiTimer !== null) {
    clearTimeout(roiTimer);
    roiTimer = null;
  }
  roiSeq++;
  activeRoiBox = null;
  const tileEl = document.getElementById("lb-roi-tile") as HTMLImageElement | null;
  if (tileEl) {
    tileEl.hidden = true;
    tileEl.removeAttribute("src");
  }
}

function scheduleRoiTileFetch() {
  if (roiTimer !== null) {
    clearTimeout(roiTimer);
    roiTimer = null;
  }
  if (!viewer || viewer.kind !== "single") return;
  if (viewer.zoom < 1.8) {
    clearRoiOverlay();
    return;
  }
  const meta = viewer.plotList[viewer.index];
  if (!meta || normPlotSource(meta.source) !== "gallery") return;
  if (viewer.imgA?.lossless) return;
  const origW = Number(viewer.imgA?.width || 0);
  const origH = Number(viewer.imgA?.height || 0);
  if (Math.max(origW, origH) <= 1800) return;

  const capturedIdx = viewer.index;
  const capturedCase = viewer.caseId;
  const capturedReq = store.lightboxReqSeq;
  roiTimer = setTimeout(() => {
    roiTimer = null;
    if (!viewer || viewer.kind !== "single" || viewer.index !== capturedIdx || viewer.caseId !== capturedCase || capturedReq !== store.lightboxReqSeq || viewer.zoom < 1.8) {
      return;
    }
    const vp = document.querySelector<HTMLElement>("#lightbox .cmp-viewport");
    const frame = document.querySelector<HTMLElement>("#lightbox .lb-img-frame");
    const tileEl = document.getElementById("lb-roi-tile") as HTMLImageElement | null;
    if (!vp || !frame || !tileEl) return;
    const vpR = vp.getBoundingClientRect();
    const frR = frame.getBoundingClientRect();
    if (vpR.width <= 0 || vpR.height <= 0 || frR.width <= 0 || frR.height <= 0) return;
    const vx0 = Math.max(0, (vpR.left - frR.left) / frR.width);
    const vy0 = Math.max(0, (vpR.top - frR.top) / frR.height);
    const vx1 = Math.min(1, (vpR.right - frR.left) / frR.width);
    const vy1 = Math.min(1, (vpR.bottom - frR.top) / frR.height);
    const vw = vx1 - vx0;
    const vh = vy1 - vy0;
    if (vw < 0.01 || vh < 0.01) return;
    if (vw >= 0.85 && vh >= 0.85) {
      clearRoiOverlay();
      return;
    }
    if (
      activeRoiBox &&
      !tileEl.hidden &&
      Boolean(tileEl.getAttribute("src")) &&
      activeRoiBox.x <= vx0 + 0.002 &&
      activeRoiBox.y <= vy0 + 0.002 &&
      activeRoiBox.x + activeRoiBox.w >= vx1 - 0.002 &&
      activeRoiBox.y + activeRoiBox.h >= vy1 - 0.002 &&
      viewer.zoom <= activeRoiBox.zoom * 1.35
    ) {
      return;
    }
    const cx = Math.max(0, vx0 - vw * 0.12);
    const cy = Math.max(0, vy0 - vh * 0.12);
    const cw = Math.min(1 - cx, vw * 1.24);
    const ch = Math.min(1 - cy, vh * 1.24);
    const dpr = typeof window !== "undefined" ? Math.min(2.5, window.devicePixelRatio || 2) : 2;
    const tileMaxW = Math.max(1200, Math.min(2600, Math.ceil(Math.max(vpR.width, vpR.height) * dpr * 1.3)));
    const myRoiSeq = ++roiSeq;
    const capturedZoom = viewer.zoom;
    void loadPlotImage(capturedCase, meta.name, tileMaxW, plotVersion(meta), "gallery", { x: cx, y: cy, w: cw, h: ch })
      .then((tile) => {
        if (
          myRoiSeq !== roiSeq ||
          !viewer ||
          viewer.kind !== "single" ||
          viewer.index !== capturedIdx ||
          viewer.caseId !== capturedCase ||
          capturedReq !== store.lightboxReqSeq ||
          viewer.zoom < 1.8
        ) {
          return;
        }
        if (!tile?.ok || !tile.data_uri || !tile.crop_box) return;
        const safeUri = safeImgDataUri(tile.data_uri);
        const liveTile = document.getElementById("lb-roi-tile") as HTMLImageElement | null;
        if (!safeUri || !liveTile) return;
        const cb = tile.crop_box;
        liveTile.style.left = `${(cb.x * 100).toFixed(4)}%`;
        liveTile.style.top = `${(cb.y * 100).toFixed(4)}%`;
        liveTile.style.width = `${(cb.w * 100).toFixed(4)}%`;
        liveTile.style.height = `${(cb.h * 100).toFixed(4)}%`;
        liveTile.src = safeUri;
        liveTile.hidden = false;
        activeRoiBox = { x: cb.x, y: cb.y, w: cb.w, h: cb.h, zoom: capturedZoom };
        const badge = document.getElementById("lb-hd-badge");
        if (badge) {
          badge.hidden = false;
          badge.textContent = tile.lossless ? `原像素无损 ${cb.px_w}×${cb.px_h}` : `原像素贴片 ${cb.px_w}×${cb.px_h}`;
          badge.className = "pill p-ok small";
        }
      })
      .catch(() => {});
  }, 140);
}

export function isLightboxOpen(): boolean {
  const dlg = document.getElementById("lightbox") as HTMLDialogElement | null;
  return Boolean(!isClosing && dlg?.open);
}

function scheduleRaf(fn: () => void): number {
  const gen = renderGen;
  const captured = viewer;
  const id = requestAnimationFrame(() => {
    activeRafs.delete(id);
    if (gen !== renderGen || viewer !== captured) return;
    fn();
  });
  activeRafs.add(id);
  return id;
}

function cancelAllRafs() {
  for (const id of activeRafs) cancelAnimationFrame(id);
  activeRafs.clear();
}

export function plotVersion(p: PlotMeta | null | undefined): string {
  if (p?.ver) return p.ver;
  return `${p?.updated ?? ""}:${p?.kb ?? ""}`;
}

function computeGeometry(a: any, b: any): { sameSize: boolean; arDiffPct: number | null } {
  const wa = Number(a?.width || 0), ha = Number(a?.height || 0);
  const wb = Number(b?.width || 0), hb = Number(b?.height || 0);
  const sameSize = wa > 0 && ha > 0 && wa === wb && ha === hb;
  if (wa > 0 && ha > 0 && wb > 0 && hb > 0) {
    const ara = wa / ha;
    const arb = wb / hb;
    return { sameSize, arDiffPct: Math.round((Math.abs(ara - arb) / Math.max(ara, 0.001)) * 1000) / 10 };
  }
  return { sameSize, arDiffPct: null };
}

function defaultCompareMode(): CompareMode {
  return typeof window !== "undefined" && window.innerWidth < 560 ? "blink" : "side";
}

function clampZoom(z: number): number {
  if (!Number.isFinite(z)) return 1;
  return Math.max(1, Math.min(6, z));
}

const UHD_MAX_WIDTH = 2600;

function maybeUpgradeSingleToUhd() {
  if (!viewer || viewer.kind !== "single") return;
  const v = viewer;
  if (v.zoom <= 1.5 || v.loadedMaxWidth >= UHD_MAX_WIDTH || v.uhdRequested || v.imgA?.lossless) return;
  const origMax = Math.max(Number(v.imgA?.width || 0), Number(v.imgA?.height || 0));
  if (origMax > 0 && origMax <= 1100) return;
  const meta = v.plotList[v.index];
  if (!meta) return;
  v.uhdRequested = true;
  const capturedIdx = v.index;
  const capturedCase = v.caseId;
  const capturedReq = store.lightboxReqSeq;
  const srcKind = normPlotSource(meta.source);
  void loadPlotImage(capturedCase, meta.name, UHD_MAX_WIDTH, plotVersion(meta), srcKind)
    .then((uhd) => {
      if (!uhd?.ok || !uhd.data_uri) return;
      if (!viewer || viewer.kind !== "single" || viewer.caseId !== capturedCase || viewer.index !== capturedIdx || capturedReq !== store.lightboxReqSeq) return;
      viewer.imgA = uhd;
      viewer.loadedMaxWidth = UHD_MAX_WIDTH;
      viewer.hdLoading = false;
      store.lightboxPlot = uhd;
      const safeUri = safeImgDataUri(uhd.data_uri);
      const imgEl = document.querySelector<HTMLImageElement>("#lightbox .cmp-zoom-layer img.lb-base-img, #lightbox .cmp-zoom-layer img");
      if (imgEl && safeUri) imgEl.src = safeUri;
      const badge = document.getElementById("lb-hd-badge");
      if (badge) {
        badge.hidden = false;
        badge.textContent = uhd.lossless ? "无损原图" : `超清 ${UHD_MAX_WIDTH}px`;
        badge.className = "pill p-ok small";
      }
    })
    .catch(() => {});
}

function setViewerZoom(nextZoom: number) {
  if (!viewer) return;
  viewer.zoom = clampZoom(nextZoom);
  clampPan(viewer);
  applyZoomTransformDom();
  maybeUpgradeSingleToUhd();
}

function setViewerZoomAt(nextZoom: number, vp: HTMLElement | null, clientX: number, clientY: number) {
  if (!viewer) return;
  const prevZoom = viewer.zoom;
  const clamped = clampZoom(nextZoom);
  if (vp && Number.isFinite(clientX) && Number.isFinite(clientY) && Math.abs(clamped - prevZoom) > 1e-4) {
    const rect = vp.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      const cx = (clientX - (rect.left + rect.width / 2)) / rect.width;
      const cy = (clientY - (rect.top + rect.height / 2)) / rect.height;
      viewer.panX += cx * (1 / clamped - 1 / prevZoom);
      viewer.panY += cy * (1 / clamped - 1 / prevZoom);
    }
  }
  viewer.zoom = clamped;
  clampPan(viewer);
  applyZoomTransformDom();
  maybeUpgradeSingleToUhd();
}

function clampPan(v: ViewerState) {
  if (v.zoom <= 1.001) {
    v.panX = 0;
    v.panY = 0;
    return;
  }
  // Keep at least half of image inside viewport so user never loses canvas off-screen
  const maxNorm = Math.max(0, (v.zoom - 1) / (2 * v.zoom));
  v.panX = Math.max(-maxNorm, Math.min(maxNorm, v.panX));
  v.panY = Math.max(-maxNorm, Math.min(maxNorm, v.panY));
}

function applyZoomTransformDom() {
  if (!viewer) return;
  const dlg = document.getElementById("lightbox");
  if (!dlg) return;
  const tx = (viewer.panX * 100).toFixed(2);
  const ty = (viewer.panY * 100).toFixed(2);
  const sc = viewer.zoom.toFixed(3);
  const tf = viewer.zoom <= 1.001 ? "translate3d(0,0,0) scale(1)" : `scale(${sc}) translate3d(${tx}%, ${ty}%, 0)`;
  dlg.querySelectorAll<HTMLElement>(".cmp-zoom-layer").forEach((el) => {
    el.style.transform = tf;
  });
  dlg.querySelectorAll<HTMLElement>(".cmp-viewport").forEach((vp) => {
    vp.classList.toggle("zoomed", viewer!.zoom > 1.001);
  });
  dlg.querySelectorAll<HTMLButtonElement>("[data-zoom-preset]").forEach((b) => {
    const z = Number(b.dataset.zoomPreset || 1);
    b.classList.toggle("active", Math.abs(z - viewer!.zoom) < 0.08);
  });
  const resetBtn = document.getElementById("btn-zoom-reset");
  if (resetBtn) {
    const roundedInt = Math.round(viewer.zoom);
    resetBtn.textContent = Math.abs(viewer.zoom - roundedInt) < 0.05 ? `${roundedInt}×` : `${viewer.zoom.toFixed(1)}×`;
    resetBtn.classList.toggle("active", Math.abs(viewer.zoom - 1) < 0.08);
    resetBtn.classList.toggle("zoom-dirty", viewer.zoom > 1.001);
  }
  const knob = document.getElementById("cmp-swipe-knob");
  if (knob) {
    knob.style.transform = `scale(${(1 / Math.max(1, viewer.zoom)).toFixed(3)})`;
  }
  scheduleRoiTileFetch();
}

function resetZoom() {
  if (!viewer) return;
  viewer.zoom = 1;
  viewer.panX = 0;
  viewer.panY = 0;
  applyZoomTransformDom();
}

function ensureModalKeys() {
  if (keyHandlerBound) return;
  keyHandlerBound = true;
  window.addEventListener("keydown", (e) => {
    const dlg = document.getElementById("lightbox") as HTMLDialogElement | null;
    if (!dlg || !dlg.open || !viewer) return;
    const activeEl = document.activeElement as HTMLElement | null;
    const tag = (activeEl?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || activeEl?.isContentEditable) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      if (viewer.plotList.length > 1) {
        e.preventDefault();
        const delta = e.key === "ArrowLeft" ? -1 : 1;
        void stepViewerPlot(delta);
      }
    } else if (e.key === "0") {
      e.preventDefault();
      resetZoom();
    } else if (e.key === "+" || e.key === "=") {
      e.preventDefault();
      setViewerZoom(viewer.zoom < 2 ? viewer.zoom + 0.5 : viewer.zoom + 1);
    } else if (e.key === "-" || e.key === "_") {
      e.preventDefault();
      setViewerZoom(viewer.zoom <= 2 ? viewer.zoom - 0.5 : viewer.zoom - 1);
    } else if (e.key === " " && viewer.kind === "compare" && viewer.mode === "blink") {
      const isBlinkTrigger = activeEl?.id === "btn-cmp-blink" || activeEl?.dataset?.cmpMode === "blink";
      if ((tag === "button" || tag === "a") && !isBlinkTrigger) return;
      e.preventDefault();
      viewer.blinkShowB = !viewer.blinkShowB;
      renderViewer();
    }
  });
}

async function selectViewerIndex(nextIdx: number) {
  if (!viewer || nextIdx < 0 || nextIdx >= viewer.plotList.length) return;
  const v = viewer;
  v.targetIndex = nextIdx;
  const nextMeta = v.plotList[nextIdx];
  if (!nextMeta) return;
  const reqId = ++store.lightboxReqSeq;
  acquireComparePriority(reqId);
  try {
    const nextSrc = normPlotSource(nextMeta.source);
    const img = await loadPlotImage(v.caseId, nextMeta.name, 1100, plotVersion(nextMeta), nextSrc);
    if (reqId !== store.lightboxReqSeq || !viewer) return;
    if (!img?.ok) {
      viewer.targetIndex = viewer.index;
      showToast(img?.error || "图片加载失败");
      return;
    }
    viewer.index = nextIdx;
    viewer.targetIndex = nextIdx;
    viewer.zoom = 1;
    viewer.panX = 0;
    viewer.panY = 0;
    viewer.loadedMaxWidth = img.lossless ? UHD_MAX_WIDTH : 1100;
    viewer.hdLoading = false;
    viewer.uhdRequested = Boolean(img.lossless);
    clearRoiOverlay();
    if (viewer.kind === "single") {
      viewer.imgA = img;
      store.lightboxPlot = img;
    } else {
      viewer.imgB = img;
      viewer.roleB = nextMeta.role;
      const g = computeGeometry(viewer.imgA, viewer.imgB);
      viewer.sameSize = g.sameSize;
      viewer.arDiffPct = g.arDiffPct;
      if (viewer.mode === "diff" && !g.sameSize) viewer.mode = defaultCompareMode();
    }
    renderViewer();
  } catch (e: any) {
    if (reqId === store.lightboxReqSeq) {
      if (viewer) viewer.targetIndex = viewer.index;
      showToast(`拉图失败：${e?.message || e}`);
    }
  } finally {
    releaseComparePriority(reqId);
  }
}

async function stepViewerPlot(delta: number) {
  if (!viewer || viewer.plotList.length < 2) return;
  const nextIdx = (viewer.targetIndex + delta + viewer.plotList.length) % viewer.plotList.length;
  await selectViewerIndex(nextIdx);
}

function showDialogEl(dlg: HTMLDialogElement) {
  closeSeq++;
  isClosing = false;
  if (!dlg.open) dlg.showModal();
  const toast = document.getElementById("toast");
  if (toast && toast.classList.contains("show") && toast.parentElement !== dlg) {
    dlg.appendChild(toast);
  }
  scheduleRaf(() => dlg.classList.add("open"));
}

function showLoadingLightbox(filename: string) {
  const dlg = document.getElementById("lightbox") as HTMLDialogElement | null;
  if (!dlg) return;
  restoreToastToBody();
  dlg.innerHTML = `
    <div class="lb-box lb-single">
      <div class="sec-row lb-head">
        <span class="mono lb-fn">${esc(filename)} <span class="pill p-accent small">加载高清预览…</span></span>
        <span class="inline-pills lb-actions">
          <button type="button" class="btn-ghost-xs" id="btn-lb-close">关闭 (Esc)</button>
        </span>
      </div>
      <div class="lb-img-wrap">
        <div class="skel skel-fill" style="border-radius:8px"></div>
      </div>
    </div>
  `;
  showDialogEl(dlg);
  document.getElementById("btn-lb-close")?.addEventListener("click", closeLightbox);
  document.getElementById("btn-lb-close")?.focus({ preventScroll: true });
}

export async function openSingleViewer(
  caseId: string,
  plotList: PlotMeta[],
  startIndex: number,
  triggerEl: HTMLElement | null,
  onPinChange?: () => void,
  plotPairs: PlotPairMeta[] = [],
) {
  ensureModalKeys();
  const meta = plotList[startIndex];
  if (!meta) return;
  closeSeq++;
  const reqId = ++store.lightboxReqSeq;
  store.lightboxTriggerEl = triggerEl;
  const srcKind = normPlotSource(meta.source);
  const ver = plotVersion(meta);
  const cachedFallback = getCachedPlotFallback(caseId, meta.name, ver, srcKind);
  if (cachedFallback) {
    store.lightboxPlot = cachedFallback.data;
    viewer = {
      kind: "single",
      caseId,
      plotList,
      plotPairs,
      index: startIndex,
      targetIndex: startIndex,
      imgA: cachedFallback.data,
      imgB: null,
      mode: "side",
      blinkShowB: false,
      onionPct: 50,
      swipePct: 50,
      zoom: 1,
      panX: 0,
      panY: 0,
      loadedMaxWidth: cachedFallback.data?.lossless ? UHD_MAX_WIDTH : cachedFallback.width,
      hdLoading: !cachedFallback.data?.lossless && cachedFallback.width < 1100,
      uhdRequested: Boolean(cachedFallback.data?.lossless) || cachedFallback.width >= UHD_MAX_WIDTH,
      sameSize: false,
      arDiffPct: null,
      backdrop: "theme",
      titleHint: "",
      onPinChange,
    };
    hideToast();
    renderViewer(true);
    if (cachedFallback.width >= 1100) return;
  } else {
    showLoadingLightbox(meta.name);
  }
  acquireComparePriority(reqId);
  try {
    const img = await loadPlotImage(caseId, meta.name, 1100, ver, srcKind);
    if (reqId !== store.lightboxReqSeq || !isViewerInContext(caseId, srcKind)) return;
    if (!img?.ok) {
      if (!viewer && (document.getElementById("lightbox") as HTMLDialogElement | null)?.open) {
        closeLightbox();
      } else if (!(document.getElementById("lightbox") as HTMLDialogElement | null)?.open) {
        store.lightboxTriggerEl = null;
      }
      if (viewer && viewer.kind === "single" && viewer.caseId === caseId && viewer.index === startIndex) {
        viewer.hdLoading = false;
        const badge = document.getElementById("lb-hd-badge");
        if (badge) badge.hidden = true;
      }
      showToast(img?.error || "图片加载失败");
      return;
    }
    store.lightboxPlot = img;
    const dlgOpenNow = Boolean((document.getElementById("lightbox") as HTMLDialogElement | null)?.open && !isClosing);
    if (viewer && viewer.kind === "single" && viewer.caseId === caseId && viewer.index === startIndex && dlgOpenNow) {
      // Seamless HD upgrade in place: preserve user's active zoom & pan without flashing DOM (works even on 1ms Mac LRU hit before RAF)
      viewer.imgA = img;
      viewer.loadedMaxWidth = img.lossless ? UHD_MAX_WIDTH : Math.max(viewer.loadedMaxWidth, 1100);
      viewer.uhdRequested = Boolean(img.lossless) || viewer.uhdRequested;
      viewer.hdLoading = false;
      const safeUri = safeImgDataUri(img.data_uri);
      const imgEl = document.querySelector<HTMLImageElement>("#lightbox .cmp-zoom-layer img.lb-base-img, #lightbox .cmp-zoom-layer img");
      if (imgEl && safeUri) imgEl.src = safeUri;
      const badge = document.getElementById("lb-hd-badge");
      if (badge) {
        if (img.lossless) {
          badge.hidden = false;
          badge.textContent = "无损原图";
          badge.className = "pill p-ok small";
        } else {
          badge.hidden = true;
        }
      }
      const metaEl = document.getElementById("lb-dim-meta");
      if (metaEl) metaEl.textContent = `${img.width}×${img.height} · ${img.orig_kb}K`;
      maybeUpgradeSingleToUhd();
      return;
    }
    viewer = {
      kind: "single",
      caseId,
      plotList,
      plotPairs,
      index: startIndex,
      targetIndex: startIndex,
      imgA: img,
      imgB: null,
      mode: "side",
      blinkShowB: false,
      onionPct: 50,
      swipePct: 50,
      zoom: 1,
      panX: 0,
      panY: 0,
      loadedMaxWidth: img.lossless ? UHD_MAX_WIDTH : 1100,
      hdLoading: false,
      uhdRequested: Boolean(img.lossless),
      sameSize: false,
      arDiffPct: null,
      backdrop: "theme",
      titleHint: "",
      onPinChange,
    };
    hideToast();
    renderViewer(true);
  } catch (e: any) {
    if (reqId === store.lightboxReqSeq) showToast(`拉图失败：${e?.message || e}`);
  } finally {
    releaseComparePriority(reqId);
  }
}

export async function openCompareViewer(
  caseId: string,
  metaA: PlotMeta,
  metaB: PlotMeta,
  plotList: PlotMeta[],
  triggerEl: HTMLElement | null,
  titleHint = "",
  onPinChange?: () => void,
  plotPairs: PlotPairMeta[] = [],
) {
  ensureModalKeys();
  closeSeq++;
  const reqId = ++store.lightboxReqSeq;
  store.lightboxTriggerEl = triggerEl;
  showToast(`并行加载双图对比：${metaA.name} ↔ ${metaB.name}`);
  acquireComparePriority(reqId);
  const srcA = normPlotSource(metaA.source);
  const srcB = normPlotSource(metaB.source);
  const ctxSrc = srcA === "gallery" || srcB === "gallery" ? "gallery" : srcA;
  try {
    const [resA, resB] = await Promise.allSettled([
      loadPlotImage(caseId, metaA.name, 1100, plotVersion(metaA), srcA),
      loadPlotImage(caseId, metaB.name, 1100, plotVersion(metaB), srcB),
    ]);
    if (reqId !== store.lightboxReqSeq || !isViewerInContext(caseId, ctxSrc)) return;
    const imgA = resA.status === "fulfilled" ? resA.value : null;
    const imgB = resB.status === "fulfilled" ? resB.value : null;
    if (!imgA?.ok || !imgB?.ok) {
      if (!(document.getElementById("lightbox") as HTMLDialogElement | null)?.open) store.lightboxTriggerEl = null;
      const errMsg =
        (resA.status === "rejected" ? resA.reason?.message : imgA?.error) ||
        (resB.status === "rejected" ? resB.reason?.message : imgB?.error) ||
        "对比图加载失败";
      showToast(errMsg);
      return;
    }
    const g = computeGeometry(imgA, imgB);
    const bIdx = Math.max(0, plotList.findIndex((p) => p.name === metaB.name));
    store.lightboxPlot = imgB;
    viewer = {
      kind: "compare",
      caseId,
      plotList,
      plotPairs,
      index: bIdx,
      targetIndex: bIdx,
      imgA,
      imgB,
      roleA: metaA.role,
      roleB: metaB.role,
      mode: defaultCompareMode(),
      blinkShowB: false,
      onionPct: 50,
      swipePct: 50,
      zoom: 1,
      panX: 0,
      panY: 0,
      loadedMaxWidth: 1100,
      hdLoading: false,
      uhdRequested: false,
      sameSize: g.sameSize,
      arDiffPct: g.arDiffPct,
      backdrop: "theme",
      titleHint,
      onPinChange,
    };
    hideToast();
    renderViewer(true);
  } finally {
    releaseComparePriority(reqId);
  }
}

function buildFilmstripHtml(v: ViewerState): string {
  if (v.plotList.length <= 1) return "";
  const activeName = v.kind === "single" ? v.imgA?.filename : v.imgB?.filename;
  return `<div class="cmp-filmstrip" id="cmp-filmstrip" role="listbox" aria-label="图件胶片条">${v.plotList
    .map((p, idx) => {
      const pSrc = normPlotSource(p.source);
      const ck = plotCacheKey(v.caseId, p.name, 480, plotVersion(p), pSrc);
      const cached = plotCache.get(ck);
      const isAct = p.name === activeName;
      const safeUri = safeImgDataUri(cached?.data_uri);
      const thumb = safeUri ? `<img src="${safeUri}" alt=""/>` : "";
      const short = p.name.replace(/\.(png|jpg|jpeg)$/i, "").slice(0, 14);
      const tag = p.role === "ref" ? "原 " : "";
      return `<button type="button" class="film-item${isAct ? " active" : ""}" data-film-idx="${idx}" title="${esc(p.name)}" aria-selected="${isAct}">${thumb}<span class="truncate">${tag}${esc(short)}</span></button>`;
    })
    .join("")}</div>`;
}

function bindZoomAndPan(dlg: HTMLDialogElement) {
  if (!viewer) return;
  dlg.querySelectorAll<HTMLButtonElement>("[data-zoom-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      setViewerZoom(Number(btn.dataset.zoomPreset || 1));
    });
  });
  document.getElementById("btn-zoom-in")?.addEventListener("click", () => {
    if (!viewer) return;
    setViewerZoom(viewer.zoom < 2 ? viewer.zoom + 0.5 : viewer.zoom + 1);
  });
  document.getElementById("btn-zoom-out")?.addEventListener("click", () => {
    if (!viewer) return;
    setViewerZoom(viewer.zoom <= 2 ? viewer.zoom - 0.5 : viewer.zoom - 1);
  });
  document.getElementById("btn-zoom-reset")?.addEventListener("click", resetZoom);

  dlg.querySelectorAll<HTMLElement>(".cmp-viewport").forEach((vp) => {
    // Prevent native HTML5 image ghost-dragging from hijacking zoomed panning
    vp.addEventListener("dragstart", (e) => e.preventDefault());
    // Wheel & macOS trackpad pinch-to-zoom anchored at cursor position
    vp.addEventListener(
      "wheel",
      (e) => {
        if (!viewer) return;
        if (!Number.isFinite(e.deltaY) || e.deltaY === 0) {
          if (e.ctrlKey) e.preventDefault();
          return;
        }
        e.preventDefault();
        if (e.ctrlKey) {
          const factor = Math.exp(-Math.max(-60, Math.min(60, e.deltaY)) * 0.012);
          setViewerZoomAt(viewer.zoom * factor, vp, e.clientX, e.clientY);
        } else {
          const clamped = Math.max(-120, Math.min(120, e.deltaY));
          const factor = Math.exp(-clamped * 0.0028);
          setViewerZoomAt(viewer.zoom * factor, vp, e.clientX, e.clientY);
        }
      },
      { passive: false },
    );
    // Double-click smart toggle: 1× -> 2.5× zoom-in, >1× -> instant 1× reset (never hijacks swipe knob or Blink A/B click)
    vp.addEventListener("dblclick", (e) => {
      if (!viewer) return;
      if ((e.target as HTMLElement)?.closest(".cmp-swipe-knob")) return;
      if (viewer.kind === "compare" && viewer.mode === "blink") return;
      if (viewer.zoom <= 1.05) setViewerZoom(2.5);
      else resetZoom();
    });
    // Pointer drag synchronized panning when zoomed > 1x (never steals swipe knob drag)
    let activePointerId: number | null = null;
    let startX = 0, startY = 0, basePanX = 0, basePanY = 0;
    let panRafScheduled = false;
    vp.addEventListener("pointerdown", (e) => {
      if (!viewer || viewer.zoom <= 1.001 || activePointerId !== null) return;
      if (e.pointerType === "mouse" && e.button !== 0) return;
      if ((e.target as HTMLElement)?.closest(".cmp-swipe-knob")) return;
      e.preventDefault();
      activePointerId = e.pointerId;
      startX = e.clientX;
      startY = e.clientY;
      basePanX = viewer.panX;
      basePanY = viewer.panY;
      try { vp.setPointerCapture(e.pointerId); } catch {}
    });
    vp.addEventListener("pointermove", (e) => {
      if (activePointerId !== e.pointerId || !viewer) return;
      const rect = vp.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const dx = (e.clientX - startX) / (rect.width * viewer.zoom);
      const dy = (e.clientY - startY) / (rect.height * viewer.zoom);
      viewer.panX = basePanX + dx;
      viewer.panY = basePanY + dy;
      clampPan(viewer);
      if (!panRafScheduled) {
        panRafScheduled = true;
        scheduleRaf(() => {
          panRafScheduled = false;
          applyZoomTransformDom();
        });
      }
    });
    const endDrag = (e: PointerEvent) => {
      if (activePointerId !== e.pointerId) return;
      activePointerId = null;
      try { vp.releasePointerCapture(e.pointerId); } catch {}
    };
    vp.addEventListener("pointerup", endDrag);
    vp.addEventListener("pointercancel", endDrag);
    vp.addEventListener("lostpointercapture", () => { activePointerId = null; });
  });
}

function bindSwipeDirectDrag() {
  const knob = document.getElementById("cmp-swipe-knob");
  const overlay = document.getElementById("cmp-swipe-overlay");
  if (!knob || !overlay || !viewer) return;
  let activePointerId: number | null = null;
  let swipeRafScheduled = false;
  let pendingPct = viewer.swipePct;

  const commitSwipe = () => {
    swipeRafScheduled = false;
    if (!viewer) return;
    viewer.swipePct = pendingPct;
    const img = document.getElementById("cmp-swipe-img");
    if (img) img.style.clipPath = `inset(0 ${100 - pendingPct}% 0 0)`;
    const line = document.getElementById("cmp-swipe-line");
    if (line) line.style.transform = `translate3d(${pendingPct - 100}%,0,0)`;
    const rng = document.getElementById("cmp-swipe-range") as HTMLInputElement | null;
    if (rng) rng.value = String(pendingPct);
    const lbl = document.getElementById("cmp-swipe-val");
    if (lbl) lbl.textContent = `${pendingPct}%`;
  };

  const updateFromClientX = (clientX: number) => {
    const rect = overlay.getBoundingClientRect();
    if (rect.width <= 0) return;
    pendingPct = Math.max(0, Math.min(100, Math.round(((clientX - rect.left) / rect.width) * 100)));
    if (!swipeRafScheduled) {
      swipeRafScheduled = true;
      scheduleRaf(commitSwipe);
    }
  };

  knob.addEventListener("pointerdown", (e) => {
    if (activePointerId !== null) return;
    e.stopPropagation();
    activePointerId = e.pointerId;
    try { knob.setPointerCapture(e.pointerId); } catch {}
    updateFromClientX(e.clientX);
  });
  knob.addEventListener("pointermove", (e) => {
    if (activePointerId !== e.pointerId) return;
    updateFromClientX(e.clientX);
  });
  const end = (e: PointerEvent) => {
    if (activePointerId !== e.pointerId) return;
    activePointerId = null;
    try { knob.releasePointerCapture(e.pointerId); } catch {}
  };
  knob.addEventListener("pointerup", end);
  knob.addEventListener("pointercancel", end);
  knob.addEventListener("lostpointercapture", () => { activePointerId = null; });
}

function renderViewer(focusClose = false) {
  const dlg = document.getElementById("lightbox") as HTMLDialogElement | null;
  if (!dlg || !viewer) return;
  restoreToastToBody();
  const activeEl = document.activeElement as HTMLElement | null;
  let restoreFocusSel = "";
  if (!focusClose && activeEl && dlg.contains(activeEl)) {
    if (activeEl.id && activeEl.id !== "btn-lb-close") restoreFocusSel = `#${CSS.escape(activeEl.id)}`;
    else if (activeEl.id === "btn-lb-close" && viewer.kind === "single") restoreFocusSel = "#btn-lb-close";
    else if (activeEl.dataset.cmpMode) restoreFocusSel = `[data-cmp-mode="${CSS.escape(activeEl.dataset.cmpMode)}"]`;
    else if (activeEl.dataset.zoomPreset) restoreFocusSel = `[data-zoom-preset="${CSS.escape(activeEl.dataset.zoomPreset)}"]`;
    else if (activeEl.dataset.filmIdx) restoreFocusSel = `[data-film-idx="${CSS.escape(activeEl.dataset.filmIdx)}"]`;
  }
  const restoreLightboxFocus = () => {
    if (focusClose) {
      document.getElementById("btn-lb-close")?.focus();
    } else if (restoreFocusSel) {
      try {
        dlg.querySelector<HTMLElement>(restoreFocusSel)?.focus({ preventScroll: true });
      } catch {}
    }
  };
  renderGen++;
  cancelAllRafs();
  clearRoiOverlay();
  const v = viewer;

  if (v.kind === "single") {
    const pl = v.imgA;
    const isRoadmap = v.plotList[v.index]?.source === "roadmap";
    const isGallery = v.plotList[v.index]?.source === "gallery";
    const isPinned = !isRoadmap && store.pinnedPlot?.caseId === v.caseId && store.pinnedPlot?.name === pl.filename;
    const canCompareWithPinned = !isRoadmap && Boolean(store.pinnedPlot && store.pinnedPlot.caseId === v.caseId && store.pinnedPlot.name !== pl.filename);
    // Q3: Show auto-pair shortcut ONLY when current plot belongs to a verified paper pair ("此刻没用的不出现")
    const matchedPair = isRoadmap || isGallery ? null : (v.plotPairs.find((pr) => pr.sim === pl.filename || pr.ref === pl.filename) || null);
    const navHtml =
      v.plotList.length > 1
        ? `<button type="button" class="btn-ghost-xs" id="btn-lb-prev" title="上一张 (←)">←</button>
           <span class="mono muted small">${v.index + 1}/${v.plotList.length}</span>
           <button type="button" class="btn-ghost-xs" id="btn-lb-next" title="下一张 (→)">→</button>`
        : "";
    const bgCls = backdropClass(v.backdrop);
    const singleZoomBtns = `<span class="cmp-btn-group" title="点击缩放 · 滚轮/双指缩放 · 放大后拖拽平移 · 双击 2.5×/复位 · 快捷键 +/-/0">
      <button type="button" class="btn-ghost-xs" id="btn-zoom-out" title="缩小 (-)">−</button>
      <button type="button" class="btn-ghost-xs mono${Math.abs(v.zoom - 1) < 0.08 ? " active" : ""}${v.zoom > 1.001 ? " zoom-dirty" : ""}" id="btn-zoom-reset" title="点击复位 1× (快捷键 0)">${v.zoom.toFixed(v.zoom % 1 === 0 ? 0 : 1)}×</button>
      <button type="button" class="btn-ghost-xs" id="btn-zoom-in" title="放大 (+)">+</button>
      ${[2, 3, 5].map((z) => `<button type="button" class="btn-ghost-xs${Math.abs(v.zoom - z) < 0.08 ? " active" : ""}" data-zoom-preset="${z}">${z}×</button>`).join("")}
    </span>`;
    const hdBadge = v.hdLoading
      ? `<span class="pill p-accent small" id="lb-hd-badge">高清升级中…</span>`
      : pl.lossless
        ? `<span class="pill p-ok small" id="lb-hd-badge">无损原图</span>`
        : v.loadedMaxWidth >= UHD_MAX_WIDTH
          ? `<span class="pill p-ok small" id="lb-hd-badge">超清 ${UHD_MAX_WIDTH}px</span>`
          : `<span class="pill p-ok small" id="lb-hd-badge" hidden></span>`;
    const iw = Number(pl.width) > 0 ? Number(pl.width) : 16;
    const ih = Number(pl.height) > 0 ? Number(pl.height) : 9;
    dlg.innerHTML = `
      <div class="lb-box lb-single">
        <div class="sec-row lb-head">
          <span class="mono lb-fn">${esc(pl.filename)} ${hdBadge}</span>
          <span class="inline-pills lb-actions">
            ${navHtml}
            <span class="mono muted small" id="lb-dim-meta">${esc(pl.width)}×${esc(pl.height)} · ${esc(pl.orig_kb)}K</span>
            ${singleZoomBtns}
            ${matchedPair ? `<button type="button" class="btn-action" id="btn-lb-autopair" title="一键对标 ${esc(matchedPair.fig)}">对标 ${esc(matchedPair.fig)}</button>` : ""}
            <button type="button" class="btn-ghost-xs" id="btn-cmp-bg" title="切换画布底色以看清白底/透明底科研图">${backdropLabel(v.backdrop)}</button>
            ${isRoadmap ? "" : `<button type="button" class="btn-ghost-xs" id="btn-lb-pin">${isPinned ? "已钉选 A" : "钉选为 A"}</button>`}
            ${canCompareWithPinned ? `<button type="button" class="btn-action" id="btn-lb-cmp-pin">与 A 同屏对比</button>` : ""}
            ${store.canContext ? `<button type="button" class="btn-action" id="btn-lb-attach">↗ 交给对话分析</button>` : ""}
            <button type="button" class="btn-ghost-xs" id="btn-lb-close">关闭 (Esc)</button>
          </span>
        </div>
        <div class="lb-img-wrap">
          <div class="cmp-viewport${bgCls}" title="双击放大 2.5× · 滚轮/双指以光标为中心缩放 · 放大后拖拽平移"><div class="cmp-zoom-layer"><div class="lb-img-frame" style="--img-w:${iw};--img-h:${ih}"><img class="lb-base-img" src="${safeImgDataUri(pl.data_uri)}" alt="${esc(pl.filename)}" draggable="false"/><img class="lb-roi-tile" id="lb-roi-tile" alt="" draggable="false" hidden/></div></div></div>
        </div>
        ${buildFilmstripHtml(v)}
        <div class="lb-foot">
          <div class="mono muted small lb-path">${esc(pl.win_path)}</div>
          <button type="button" class="btn-ghost-xs" id="btn-lb-copy-path" title="${isGallery ? "复制画廊原图路径" : "复制模拟机原图路径"}">复制路径</button>
          <span class="lb-hint">双击 2.5× · 滚轮/+/-/0 缩放 · 拖拽平移 · ←/→ 切图</span>
        </div>
      </div>
    `;
    showDialogEl(dlg);
    bindZoomAndPan(dlg);
    applyZoomTransformDom();
    document.getElementById("btn-lb-close")?.addEventListener("click", closeLightbox);
    document.getElementById("btn-lb-copy-path")?.addEventListener("click", () => {
      void copyTextToClipboard(pl.win_path || pl.filename, isGallery ? "已复制画廊原图路径" : "已复制模拟机原图路径");
    });
    document.getElementById("btn-cmp-bg")?.addEventListener("click", () => {
      v.backdrop = cycleBackdrop(v.backdrop);
      renderViewer();
    });
    document.getElementById("btn-lb-prev")?.addEventListener("click", () => void stepViewerPlot(-1));
    document.getElementById("btn-lb-next")?.addEventListener("click", () => void stepViewerPlot(1));
    document.getElementById("btn-lb-autopair")?.addEventListener("click", () => {
      if (!matchedPair) return;
      const metaA = v.plotList.find((p) => p.name === matchedPair.ref) || { name: matchedPair.ref, role: "ref" };
      const metaB = v.plotList.find((p) => p.name === matchedPair.sim) || { name: matchedPair.sim, role: "sim" };
      void openCompareViewer(v.caseId, metaA, metaB, v.plotList, store.lightboxTriggerEl, `${matchedPair.fig} 论文原图 vs 实测`, v.onPinChange, v.plotPairs);
    });
    document.getElementById("btn-lb-pin")?.addEventListener("click", () => {
      const curMeta = v.plotList[v.index] || { name: pl.filename };
      store.pinnedPlot = { caseId: v.caseId, name: pl.filename, ver: plotVersion(curMeta), role: curMeta.role, source: curMeta.source };
      showToast(`已钉选左图 A：${pl.filename}`);
      v.onPinChange?.();
      renderViewer();
    });
    document.getElementById("btn-lb-cmp-pin")?.addEventListener("click", () => {
      const pin = store.pinnedPlot;
      if (!pin) return;
      const metaA = v.plotList.find((p) => p.name === pin.name) || { name: pin.name, ver: pin.ver, role: pin.role, source: pin.source };
      const metaB = v.plotList[v.index] || { name: pl.filename, source: isGallery ? "gallery" : undefined };
      void openCompareViewer(v.caseId, metaA, metaB, v.plotList, store.lightboxTriggerEl, "自定义 A/B 对比", v.onPinChange, v.plotPairs);
    });
    document.getElementById("btn-lb-attach")?.addEventListener("click", () => {
      const promptText = isGallery
        ? `[Itasca 永久视觉画廊审图]\n图件: ${pl.filename} (${pl.width}x${pl.height}, ${pl.orig_kb} KB)\n画廊原图路径: ${pl.win_path}\n请查阅该画廊原图并结合物理与排版标准分析。`
        : `[Itasca 驾驶舱审图]\n算例: ${pl.case_id}\n图件: ${pl.filename} (${pl.width}x${pl.height}, ${pl.orig_kb} KB)\n模拟机原图路径: ${pl.win_path}\n请从模拟机拉取该原图并按 5 项物理与排版门禁审图。`;
      void attachContext(promptText, pl.filename);
    });
    dlg.querySelectorAll<HTMLButtonElement>("[data-film-idx]").forEach((btn) => {
      btn.addEventListener("click", () => void selectViewerIndex(Number(btn.dataset.filmIdx)));
    });
    restoreLightboxFocus();
    return;
  }

  // Compare Mode (2-up / Blink / Onion / Swipe / Diff + Linked Zoom/Pan + Filmstrip)
  const a = v.imgA;
  const b = v.imgB;
  const modes: Array<[CompareMode, string, boolean]> = [
    ["side", "并排 2-up", true],
    ["blink", "瞬切 Blink", true],
    ["onion", "叠影 Onion", true],
    ["swipe", "卷帘 Swipe", true],
    ["diff", "差值 Diff", v.sameSize],
  ];
  const isLossy =
    v.mode === "diff" &&
    (a.lossless === false ||
      b.lossless === false ||
      String(a.data_uri || "").startsWith("data:image/jpeg") ||
      String(b.data_uri || "").startsWith("data:image/jpeg"));
  const arWarn =
    (v.mode === "onion" || v.mode === "swipe") && v.arDiffPct !== null && v.arDiffPct > 5
      ? `<div class="cmp-note small">两图纵横比相差 ${esc(v.arDiffPct)}%（${esc(a.width)}×${esc(a.height)} vs ${esc(b.width)}×${esc(b.height)}），非同构裁切建议优先用「并排」或「瞬切」。</div>`
      : isLossy
        ? `<div class="cmp-note small">预览图经有损 JPEG 压缩，像素差值可能含压缩微漂；精确逐像素核对请点「交给对话分析」拉取无损原图。</div>`
        : "";

  const bgCls = backdropClass(v.backdrop);
  const zoomBtns = `<span class="cmp-btn-group" title="点击缩放 · 滚轮缩放 · 拖拽平移 · 双击 2.5×/复位 · 快捷键 +/-/0">
    <button type="button" class="btn-ghost-xs" id="btn-zoom-out" title="缩小 (-)">−</button>
    <button type="button" class="btn-ghost-xs mono${Math.abs(v.zoom - 1) < 0.08 ? " active" : ""}${v.zoom > 1.001 ? " zoom-dirty" : ""}" id="btn-zoom-reset" title="点击复位 1× (快捷键 0)">${v.zoom.toFixed(v.zoom % 1 === 0 ? 0 : 1)}×</button>
    <button type="button" class="btn-ghost-xs" id="btn-zoom-in" title="放大 (+)">+</button>
    ${[1.5, 2, 3, 5].map((z) => `<button type="button" class="btn-ghost-xs${Math.abs(v.zoom - z) < 0.08 ? " active" : ""}" data-zoom-preset="${z}">${z}×</button>`).join("")}
  </span><button type="button" class="btn-ghost-xs" id="btn-cmp-bg" title="切换画布底色以看清白底/透明底科研图">${backdropLabel(v.backdrop)}</button>`;

  let stageHtml = "";
  let ctrlHtml = "";
  if (v.mode === "side") {
    stageHtml = `<div class="cmp-side">
      <figure class="cmp-pane">
        <figcaption class="mono small muted">A · ${esc(a.filename)} (${esc(a.width)}×${esc(a.height)})</figcaption>
        <div class="cmp-viewport${bgCls}"><div class="cmp-zoom-layer"><img src="${safeImgDataUri(a.data_uri)}" alt="${esc(a.filename)}" draggable="false"/></div></div>
      </figure>
      <figure class="cmp-pane">
        <figcaption class="mono small muted">B · ${esc(b.filename)} (${esc(b.width)}×${esc(b.height)})</figcaption>
        <div class="cmp-viewport${bgCls}"><div class="cmp-zoom-layer"><img src="${safeImgDataUri(b.data_uri)}" alt="${esc(b.filename)}" draggable="false"/></div></div>
      </figure>
    </div>`;
  } else if (v.mode === "blink") {
    const active = v.blinkShowB ? b : a;
    const tag = v.blinkShowB ? `B · ${slotRoleLabel(v.roleB, "B")}` : `A · ${slotRoleLabel(v.roleA, "A")}`;
    const badgeCls = v.blinkShowB ? "cmp-badge-b" : "cmp-badge-a";
    stageHtml = `<figure class="cmp-pane cmp-blink" id="cmp-blink-stage" title="点击或按 Space 在 A / B 之间瞬切">
      <figcaption class="cmp-badge ${badgeCls} mono small">${tag} · ${esc(active.filename)} (${esc(active.width)}×${esc(active.height)})</figcaption>
      <div class="cmp-viewport${bgCls}"><div class="cmp-zoom-layer"><img src="${safeImgDataUri(active.data_uri)}" alt="${esc(active.filename)}" draggable="false"/></div></div>
    </figure>`;
    ctrlHtml = `<button type="button" class="btn-primary" id="btn-cmp-blink">瞬切 ${v.blinkShowB ? "→ 看 A" : "→ 看 B"} (Space)</button>`;
  } else if (v.mode === "onion") {
    stageHtml = `<div class="cmp-viewport${bgCls}"><div class="cmp-zoom-layer"><div class="cmp-overlay">
      <img class="cmp-base" src="${safeImgDataUri(a.data_uri)}" alt="${esc(a.filename)}" draggable="false"/>
      <img class="cmp-top" id="cmp-onion-img" src="${safeImgDataUri(b.data_uri)}" alt="${esc(b.filename)}" draggable="false" style="opacity:${(v.onionPct / 100).toFixed(2)}"/>
    </div></div></div>`;
    ctrlHtml = `<label class="cmp-slider-lbl mono small">A 0% <input id="cmp-onion-range" type="range" min="0" max="100" value="${v.onionPct}"/> 100% B (<span id="cmp-onion-val">${v.onionPct}%</span>)</label>`;
  } else if (v.mode === "swipe") {
    stageHtml = `<div class="cmp-viewport${bgCls}"><div class="cmp-zoom-layer"><div class="cmp-overlay" id="cmp-swipe-overlay">
      <img class="cmp-base" src="${safeImgDataUri(a.data_uri)}" alt="${esc(a.filename)}" draggable="false"/>
      <img class="cmp-top" id="cmp-swipe-img" src="${safeImgDataUri(b.data_uri)}" alt="${esc(b.filename)}" draggable="false" style="clip-path:inset(0 ${100 - v.swipePct}% 0 0)"/>
      <div class="cmp-divider" id="cmp-swipe-line" style="transform:translate3d(${v.swipePct - 100}%,0,0)"><span class="cmp-swipe-knob" id="cmp-swipe-knob" title="左右拖动拉动卷帘；其余区域放大后可拖拽平移">⇆</span></div>
    </div></div></div>`;
    ctrlHtml = `<label class="cmp-slider-lbl mono small">卷帘分割 <input id="cmp-swipe-range" type="range" min="0" max="100" value="${v.swipePct}"/> <span id="cmp-swipe-val">${v.swipePct}%</span></label>`;
  } else {
    stageHtml = `<div class="cmp-viewport${bgCls}"><div class="cmp-zoom-layer"><div class="cmp-overlay cmp-diff">
      <img class="cmp-base" src="${safeImgDataUri(a.data_uri)}" alt="${esc(a.filename)}" draggable="false"/>
      <img class="cmp-top cmp-diff-top" src="${safeImgDataUri(b.data_uri)}" alt="${esc(b.filename)}" draggable="false"/>
    </div></div></div>`;
    ctrlHtml = `<span class="mono small muted">像素差值模式（黑色=完全一致，高亮=差异区域）</span>`;
  }

  dlg.innerHTML = `
    <div class="lb-box lb-compare">
      <div class="sec-row lb-head">
        <span class="mono lb-fn">${esc(v.titleHint || "双图同屏对比")} · ${esc(a.filename)} ↔ ${esc(b.filename)}</span>
        <span class="inline-pills lb-actions">
          ${v.plotList.length > 1 ? `<button type="button" class="btn-ghost-xs" id="btn-lb-prev" title="切右图 B (←)">B ←</button><button type="button" class="btn-ghost-xs" id="btn-lb-next" title="切右图 B (→)">B →</button>` : ""}
          <button type="button" class="btn-ghost-xs" id="btn-cmp-swap" title="互换 A / B">A↔B</button>
          ${store.canContext ? `<button type="button" class="btn-action" id="btn-lb-attach">↗ 交给对话分析</button>` : ""}
          <button type="button" class="btn-ghost-xs" id="btn-lb-close">关闭 (Esc)</button>
        </span>
      </div>
      <div class="sec-row cmp-toolbar">
        <div class="cmp-mode-group">
          ${modes
            .filter(([, , avail]) => avail)
            .map(([mKey, lbl]) => `<button type="button" class="chip ${v.mode === mKey ? "active" : ""}" data-cmp-mode="${mKey}">${lbl}</button>`)
            .join("")}
        </div>
        <div class="cmp-util-group">${zoomBtns}${ctrlHtml}</div>
      </div>
      ${arWarn}
      <div class="lb-img-wrap">${stageHtml}</div>
      ${buildFilmstripHtml(v)}
      <div class="lb-foot">
        <div class="mono muted small lb-path">A: ${esc(a.win_path)} | B: ${esc(b.win_path)}</div>
        <button type="button" class="btn-ghost-xs" id="btn-lb-copy-path" title="复制 A/B 原图路径">复制路径</button>
        <span class="lb-hint">滚轮/+/-/0 同步缩放 · 拖拽平移 · ←/→ 切右图B · 闪烁态空格切换</span>
      </div>
    </div>
  `;
  showDialogEl(dlg);
  bindZoomAndPan(dlg);
  applyZoomTransformDom();
  if (v.mode === "swipe") bindSwipeDirectDrag();

  document.getElementById("btn-lb-close")?.addEventListener("click", closeLightbox);
  document.getElementById("btn-lb-copy-path")?.addEventListener("click", () => {
    void copyTextToClipboard(`A: ${a.win_path}\nB: ${b.win_path}`, "已复制 A/B 原图路径");
  });
  document.getElementById("btn-cmp-bg")?.addEventListener("click", () => {
    v.backdrop = cycleBackdrop(v.backdrop);
    renderViewer();
  });
  document.getElementById("btn-lb-prev")?.addEventListener("click", () => void stepViewerPlot(-1));
  document.getElementById("btn-lb-next")?.addEventListener("click", () => void stepViewerPlot(1));
  document.getElementById("btn-cmp-swap")?.addEventListener("click", () => {
    // Invalidate any in-flight filmstrip/arrow request so it never overwrites the swapped A/B!
    store.lightboxReqSeq++;
    const tmp = v.imgA;
    v.imgA = v.imgB;
    v.imgB = tmp;
    const tmpRole = v.roleA;
    v.roleA = v.roleB;
    v.roleB = tmpRole;
    const newBIdx = v.plotList.findIndex((p) => p.name === v.imgB?.filename);
    if (newBIdx >= 0) {
      v.index = newBIdx;
      v.targetIndex = newBIdx;
    }
    renderViewer();
  });
  dlg.querySelectorAll<HTMLButtonElement>("[data-cmp-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      v.mode = (btn.dataset.cmpMode as CompareMode) || "side";
      renderViewer();
    });
  });
  document.getElementById("btn-cmp-blink")?.addEventListener("click", () => {
    v.blinkShowB = !v.blinkShowB;
    renderViewer();
  });
  document.getElementById("cmp-blink-stage")?.addEventListener("click", (e) => {
    if (v.zoom > 1.001) return; // Don't toggle blink while panning zoomed image
    if ((e.target as HTMLElement)?.closest("button")) return;
    v.blinkShowB = !v.blinkShowB;
    renderViewer();
  });
  document.getElementById("cmp-onion-range")?.addEventListener("input", (e) => {
    const val = Number((e.target as HTMLInputElement).value);
    v.onionPct = val;
    const img = document.getElementById("cmp-onion-img");
    if (img) img.style.opacity = (val / 100).toFixed(2);
    const lbl = document.getElementById("cmp-onion-val");
    if (lbl) lbl.textContent = `${val}%`;
  });
  document.getElementById("cmp-swipe-range")?.addEventListener("input", (e) => {
    const val = Number((e.target as HTMLInputElement).value);
    v.swipePct = val;
    const img = document.getElementById("cmp-swipe-img");
    if (img) img.style.clipPath = `inset(0 ${100 - val}% 0 0)`;
    const line = document.getElementById("cmp-swipe-line");
    if (line) line.style.transform = `translate3d(${val - 100}%,0,0)`;
    const lbl = document.getElementById("cmp-swipe-val");
    if (lbl) lbl.textContent = `${val}%`;
  });
  dlg.querySelectorAll<HTMLButtonElement>("[data-film-idx]").forEach((btn) => {
    btn.addEventListener("click", () => void selectViewerIndex(Number(btn.dataset.filmIdx)));
  });
  document.getElementById("btn-lb-attach")?.addEventListener("click", () => {
    const lblA = slotRoleLabel(v.roleA, "A");
    const lblB = slotRoleLabel(v.roleB, "B");
    void attachContext(
      `[Itasca 驾驶舱双图同屏对标]\n算例: ${v.caseId}\n图 A（${lblA}）: ${a.filename} (${a.width}x${a.height})\n路径 A: ${a.win_path}\n图 B（${lblB}）: ${b.filename} (${b.width}x${b.height})\n路径 B: ${b.win_path}\n请从模拟机拉取两张原图做逐项物理形态与误差对标分析。`,
      `双图对标 ${a.filename} ↔ ${b.filename}`,
    );
  });
  restoreLightboxFocus();
}

export function closeLightbox() {
  clearRoiOverlay();
  const dlg = document.getElementById("lightbox") as HTMLDialogElement | null;
  if (!dlg || !dlg.open || isClosing) return;
  isClosing = true;
  const myCloseSeq = ++closeSeq;
  renderGen++;
  cancelAllRafs();
  store.lightboxReqSeq++;
  const closingFile = store.lightboxPlot?.filename || "";
  store.lightboxPlot = null;
  viewer = null;
  clearComparePriority();
  dlg.classList.remove("open");
  const finish = () => {
    if (myCloseSeq !== closeSeq) return;
    isClosing = false;
    restoreToastToBody();
    if (!store.lightboxPlot && dlg.open) {
      dlg.close();
      dlg.innerHTML = "";
      let target: HTMLElement | null = store.lightboxTriggerEl?.isConnected ? store.lightboxTriggerEl : null;
      if (!target && closingFile) {
        target = document.querySelector<HTMLElement>(`#case-sub-body .plot-card[data-plot="${CSS.escape(closingFile)}"]`);
      }
      if (!target) {
        target = document.querySelector<HTMLElement>(`.tab-btn.active`);
      }
      target?.focus({ preventScroll: true });
      store.lightboxTriggerEl = null;
    }
  };
  if (reducedMotion()) {
    finish();
  } else {
    let done = false;
    const onEnd = (ev?: TransitionEvent) => {
      if (ev && ev.target !== dlg) return;
      if (!done) {
        done = true;
        dlg.removeEventListener("transitionend", onEnd as EventListener);
        finish();
      }
    };
    dlg.addEventListener("transitionend", onEnd as EventListener);
    window.setTimeout(() => onEnd(), 220);
  }
}
