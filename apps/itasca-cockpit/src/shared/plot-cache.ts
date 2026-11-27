import { safeImgDataUri } from "./dom";
import { callCockpitTool } from "./rpc";

export const THUMB_WIDTH = 480;
const MAX_PLOT_ITEMS = 96;
const MAX_PLOT_BYTES = 16 * 1024 * 1024; // 16 MB bounded LRU cap
const THUMB_BATCH_SIZE = 8;
const THUMB_BATCH_DELAY_MS = 10;

interface CacheEntry {
  data: any;
  bytes: number;
}

class BoundedPlotLru {
  private map = new Map<string, CacheEntry>();
  private totalBytes = 0;

  has(key: string): boolean {
    return this.map.has(key);
  }

  get(key: string): any | undefined {
    const hit = this.map.get(key);
    if (!hit) return undefined;
    // Promote to most-recently-used
    this.map.delete(key);
    this.map.set(key, hit);
    return hit.data;
  }

  set(key: string, data: any) {
    const bytes = typeof data?.data_uri === "string" ? data.data_uri.length : 1024;
    const prev = this.map.get(key);
    if (prev) {
      this.totalBytes -= prev.bytes;
      this.map.delete(key);
    }
    this.map.set(key, { data, bytes });
    this.totalBytes += bytes;
    this.evict();
  }

  /** Evict older cached versions of the same case/filename/width when file version changes. */
  evictPrefixExcept(prefix: string, keepKey: string) {
    for (const k of Array.from(this.map.keys())) {
      if (k.startsWith(prefix) && k !== keepKey) {
        const old = this.map.get(k);
        this.map.delete(k);
        if (old) this.totalBytes -= old.bytes;
      }
    }
  }

  private evict() {
    while (this.map.size > MAX_PLOT_ITEMS || (this.totalBytes > MAX_PLOT_BYTES && this.map.size > 1)) {
      const oldestKey = this.map.keys().next().value;
      if (!oldestKey) break;
      const oldest = this.map.get(oldestKey);
      this.map.delete(oldestKey);
      if (oldest) this.totalBytes -= oldest.bytes;
    }
  }

  stats() {
    return { items: this.map.size, bytes: this.totalBytes };
  }
}

export const plotCache = new BoundedPlotLru();
export const plotFailed = new Set<string>();

const inFlightPlots = new Map<string, Promise<any>>();
const latestPlotKeyByPrefix = new Map<string, string>();
let plotObserver: IntersectionObserver | null = null;
const pendingThumbs = new Set<string>();
let activeThumbLoads = 0;
let thumbEpoch = 0;
let casesFetchActive = false;
let batchFlushTimer: ReturnType<typeof setTimeout> | null = null;
let batchToolSupported = true;
const comparePriorityTokens = new Set<number>();
const thumbQueue: Array<{ caseId: string; filename: string; slotKey: string; ver: string; source: PlotSourceKind; epoch: number }> = [];

export type PlotSourceKind = "case" | "roadmap" | "theory" | "gallery";

function normalizeSourceKind(source?: string): PlotSourceKind {
  if (source === "roadmap") return "roadmap";
  if (source === "theory") return "theory";
  if (source === "gallery") return "gallery";
  return "case";
}

export function plotCacheKey(caseId: string, filename: string, maxWidth: number, ver = "", source = "case"): string {
  return `${source || "case"}:${caseId}/${filename}@${maxWidth}#${ver}`;
}

/** Return the best already-cached resolution for instant lightbox preview (2600 -> 1600 -> 1100 -> THUMB_WIDTH -> 480). */
export function getCachedPlotFallback(
  caseId: string,
  filename: string,
  ver = "",
  source: PlotSourceKind = "case",
): { data: any; width: number } | null {
  const srcKind = normalizeSourceKind(source);
  for (const w of [2600, 1600, 1100, THUMB_WIDTH, 480]) {
    const hit = plotCache.get(plotCacheKey(caseId, filename, w, ver, srcKind));
    if (hit?.ok && hit.data_uri) return { data: hit, width: w };
  }
  return null;
}

function storeLoadedPlot(
  caseId: string,
  filename: string,
  maxWidth: number,
  ver: string,
  srcKind: PlotSourceKind,
  data: any,
) {
  if (!data?.ok) return;
  const prefix = `${srcKind}:${caseId}/${filename}@${maxWidth}#`;
  const key = `${prefix}${ver}`;
  const actualKey = data.ver ? `${prefix}${data.ver}` : key;
  const curLatest = latestPlotKeyByPrefix.get(prefix);
  if (!curLatest || curLatest === key || curLatest === actualKey) {
    latestPlotKeyByPrefix.set(prefix, actualKey);
    plotCache.evictPrefixExcept(prefix, actualKey);
    plotCache.set(actualKey, data);
    if (actualKey !== key) plotCache.set(key, data);
    plotFailed.delete(actualKey);
    plotFailed.delete(key);
    if (actualKey !== key && data.ver) {
      const slotKey = `${caseId}/${filename}`;
      document.querySelectorAll<HTMLElement>(`.plot-thumb[data-slot="${CSS.escape(slotKey)}"]`).forEach((slot) => {
        if ((slot.dataset.source || "case") === srcKind) {
          slot.dataset.ver = String(data.ver);
        }
      });
    }
  }
}

export interface PlotCropRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Singleflight deduplicated plot fetcher backed by versioned bounded LRU cache. */
export async function loadPlotImage(
  caseId: string,
  filename: string,
  maxWidth = 640,
  ver = "",
  source: PlotSourceKind = "case",
  crop?: PlotCropRect | null,
): Promise<any> {
  const srcKind = normalizeSourceKind(source);
  const normCrop = crop
    ? {
        x: Math.round(Math.max(0, Math.min(0.99, crop.x)) * 1000) / 1000,
        y: Math.round(Math.max(0, Math.min(0.99, crop.y)) * 1000) / 1000,
        w: Math.round(Math.max(0.02, Math.min(1, crop.w)) * 1000) / 1000,
        h: Math.round(Math.max(0.02, Math.min(1, crop.h)) * 1000) / 1000,
      }
    : null;
  const cropSuffix = normCrop ? `|c=${normCrop.x},${normCrop.y},${normCrop.w},${normCrop.h}` : "";
  const prefix = `${srcKind}:${caseId}/${filename}${cropSuffix}@${maxWidth}#`;
  const key = `${prefix}${ver}`;
  const cached = plotCache.get(key);
  if (cached) return cached;

  const existing = inFlightPlots.get(key);
  if (existing) return existing;

  latestPlotKeyByPrefix.set(prefix, key);
  const req = callCockpitTool("cockpit_get_plot_image", {
    case_id: caseId,
    filename,
    max_width: maxWidth,
    ...(ver ? { ver } : {}),
    ...(srcKind !== "case" ? { source: srcKind } : {}),
    ...(normCrop ? { crop: normCrop } : {}),
  })
    .then((data) => {
      if (data?.ok) {
        const actualKey = data.ver ? `${prefix}${data.ver}` : key;
        const curLatest = latestPlotKeyByPrefix.get(prefix);
        if (curLatest === key || curLatest === actualKey) {
          latestPlotKeyByPrefix.set(prefix, actualKey);
          plotCache.evictPrefixExcept(prefix, actualKey);
          plotCache.set(actualKey, data);
          if (actualKey !== key) plotCache.set(key, data);
          plotFailed.delete(actualKey);
          plotFailed.delete(key);
          if (actualKey !== key && data.ver) {
            const slotKey = `${caseId}/${filename}`;
            document.querySelectorAll<HTMLElement>(`.plot-thumb[data-slot="${CSS.escape(slotKey)}"]`).forEach((slot) => {
              if ((slot.dataset.source || "case") === srcKind) {
                slot.dataset.ver = String(data.ver);
              }
            });
          }
        }
      }
      return data;
    })
    .finally(() => {
      if (inFlightPlots.get(key) === req) inFlightPlots.delete(key);
    });

  inFlightPlots.set(key, req);
  return req;
}

export function resetThumbQueueForCaseSwitch() {
  thumbEpoch++;
  thumbQueue.length = 0;
  pendingThumbs.clear();
  if (batchFlushTimer !== null) {
    clearTimeout(batchFlushTimer);
    batchFlushTimer = null;
  }
}

export function setCasesFetchPriority(active: boolean) {
  casesFetchActive = active;
  if (!active) drainThumbQueue();
}

export function acquireComparePriority(token: number) {
  comparePriorityTokens.add(token);
}

export function releaseComparePriority(token: number) {
  comparePriorityTokens.delete(token);
  if (comparePriorityTokens.size === 0) drainThumbQueue();
}

export function clearComparePriority() {
  comparePriorityTokens.clear();
  drainThumbQueue();
}

function scheduleDrainThumbQueue() {
  if (casesFetchActive || comparePriorityTokens.size > 0) return;
  if (thumbQueue.length >= THUMB_BATCH_SIZE) {
    if (batchFlushTimer !== null) {
      clearTimeout(batchFlushTimer);
      batchFlushTimer = null;
    }
    drainThumbQueue();
    return;
  }
  if (batchFlushTimer === null) {
    batchFlushTimer = setTimeout(() => {
      batchFlushTimer = null;
      drainThumbQueue();
    }, THUMB_BATCH_DELAY_MS);
  }
}

export function enqueueThumb(caseId: string, filename: string, ver = "", source: PlotSourceKind = "case") {
  const srcKind = normalizeSourceKind(source);
  const slotKey = `${caseId}/${filename}`;
  const cacheKey = plotCacheKey(caseId, filename, THUMB_WIDTH, ver, srcKind);
  const cached = plotCache.get(cacheKey);
  if (cached?.ok && cached.data_uri) {
    renderThumbIntoSlots(slotKey, ver, filename, cached.data_uri, ver, srcKind);
    return;
  }
  if (pendingThumbs.has(cacheKey)) return;
  pendingThumbs.add(cacheKey);
  thumbQueue.push({ caseId, filename, slotKey, ver, source: srcKind, epoch: thumbEpoch });
  scheduleDrainThumbQueue();
}

function runSingleThumbJob(job: { caseId: string; filename: string; slotKey: string; ver: string; source: PlotSourceKind; epoch: number }) {
  const cacheKey = plotCacheKey(job.caseId, job.filename, THUMB_WIDTH, job.ver, job.source);
  activeThumbLoads++;
  void loadPlotImage(job.caseId, job.filename, THUMB_WIDTH, job.ver, job.source)
    .then((data) => {
      if (job.epoch !== thumbEpoch) return;
      if (data?.ok && data.data_uri) {
        const resolvedVer = String(data.ver || job.ver);
        renderThumbIntoSlots(job.slotKey, resolvedVer, job.filename, data.data_uri, job.ver, job.source);
      } else {
        plotFailed.add(cacheKey);
        renderThumbError(job.slotKey, job.ver, job.caseId, job.filename, job.source);
      }
    })
    .catch(() => {
      if (job.epoch !== thumbEpoch) return;
      plotFailed.add(cacheKey);
      renderThumbError(job.slotKey, job.ver, job.caseId, job.filename, job.source);
    })
    .finally(() => {
      pendingThumbs.delete(cacheKey);
      activeThumbLoads--;
      drainThumbQueue();
    });
}

function drainThumbQueue() {
  // Yield thumbnail slots while primary case list/detail or any A/B compare RPC is in flight
  if (casesFetchActive || comparePriorityTokens.size > 0) return;
  // Respect Antigravity 4-in-flight cap: keep thumbnail batches at <= 2 concurrent RPCs
  while (activeThumbLoads < 2 && thumbQueue.length > 0) {
    const first = thumbQueue.shift()!;
    const firstKey = plotCacheKey(first.caseId, first.filename, THUMB_WIDTH, first.ver, first.source);
    if (first.epoch !== thumbEpoch) {
      pendingThumbs.delete(firstKey);
      continue;
    }
    if (!batchToolSupported) {
      runSingleThumbJob(first);
      continue;
    }
    // Collect up to THUMB_BATCH_SIZE jobs for the same caseId & epoch into one SSH round-trip
    const batch = [first];
    for (let i = 0; i < thumbQueue.length && batch.length < THUMB_BATCH_SIZE; ) {
      const cand = thumbQueue[i];
      if (cand.epoch !== thumbEpoch) {
        pendingThumbs.delete(plotCacheKey(cand.caseId, cand.filename, THUMB_WIDTH, cand.ver, cand.source));
        thumbQueue.splice(i, 1);
        continue;
      }
      if (cand.caseId === first.caseId) {
        batch.push(cand);
        thumbQueue.splice(i, 1);
      } else {
        i++;
      }
    }
    if (batch.length === 1) {
      runSingleThumbJob(first);
      continue;
    }
    activeThumbLoads++;
    const batchCaseId = first.caseId;
    const batchEpoch = first.epoch;
    void callCockpitTool("cockpit_get_plot_thumbs", {
      case_id: batchCaseId,
      max_width: THUMB_WIDTH,
      items: batch.map((j) => ({
        filename: j.filename,
        ...(j.ver ? { ver: j.ver } : {}),
        ...(j.source !== "case" ? { source: j.source } : {}),
      })),
    })
      .then((resp) => {
        if (batchEpoch !== thumbEpoch) return;
        const items: any[] = Array.isArray(resp?.items) ? resp.items : [];
        if (!resp?.ok || items.length !== batch.length) {
          // Graceful fallback to individual plot tool if batch tool is unsupported by older host/mock
          batchToolSupported = false;
          for (const j of batch) {
            const ck = plotCacheKey(j.caseId, j.filename, THUMB_WIDTH, j.ver, j.source);
            pendingThumbs.delete(ck);
            enqueueThumb(j.caseId, j.filename, j.ver, j.source);
          }
          return;
        }
        for (let k = 0; k < batch.length; k++) {
          const j = batch[k];
          const item = items[k];
          const ck = plotCacheKey(j.caseId, j.filename, THUMB_WIDTH, j.ver, j.source);
          if (item?.ok && item.data_uri) {
            storeLoadedPlot(j.caseId, j.filename, THUMB_WIDTH, j.ver, j.source, item);
            const resolvedVer = String(item.ver || j.ver);
            renderThumbIntoSlots(j.slotKey, resolvedVer, j.filename, item.data_uri, j.ver, j.source);
          } else if (item?.deferred) {
            // Budget spill: re-queue cleanly for next batch
            pendingThumbs.delete(ck);
            thumbQueue.push(j);
            pendingThumbs.add(ck);
          } else {
            plotFailed.add(ck);
            renderThumbError(j.slotKey, j.ver, j.caseId, j.filename, j.source);
          }
        }
      })
      .catch((err) => {
        if (batchEpoch !== thumbEpoch) return;
        const msg = String(err?.message || err || "");
        if (/unknown tool|not found|unsupported|mock/i.test(msg)) {
          batchToolSupported = false;
          for (const j of batch) {
            const ck = plotCacheKey(j.caseId, j.filename, THUMB_WIDTH, j.ver, j.source);
            pendingThumbs.delete(ck);
            enqueueThumb(j.caseId, j.filename, j.ver, j.source);
          }
          return;
        }
        for (const j of batch) {
          const ck = plotCacheKey(j.caseId, j.filename, THUMB_WIDTH, j.ver, j.source);
          plotFailed.add(ck);
          renderThumbError(j.slotKey, j.ver, j.caseId, j.filename, j.source);
        }
      })
      .finally(() => {
        for (const j of batch) {
          const ck = plotCacheKey(j.caseId, j.filename, THUMB_WIDTH, j.ver, j.source);
          const stillQueued = thumbQueue.some(
            (q) => plotCacheKey(q.caseId, q.filename, THUMB_WIDTH, q.ver, q.source) === ck,
          );
          if (!stillQueued) pendingThumbs.delete(ck);
        }
        activeThumbLoads--;
        drainThumbQueue();
      });
  }
}

function renderThumbIntoSlots(slotKey: string, ver: string, filename: string, dataUri: string, fallbackVer = ver, source = "case") {
  const safeUri = safeImgDataUri(dataUri);
  if (!safeUri) return;
  document.querySelectorAll<HTMLElement>(`.plot-thumb[data-slot="${CSS.escape(slotKey)}"]`).forEach((slot) => {
    if ((slot.dataset.source || "case") !== source) return;
    const sv = slot.dataset.ver || "";
    if (sv !== ver && sv !== fallbackVer) return;
    if (slot.querySelector("img")) return;
    const roleTag = slot.querySelector(".plot-role-tag");
    const img = document.createElement("img");
    img.src = safeUri;
    img.alt = filename;
    img.className = "thumb-img";
    img.onload = () => img.classList.add("loaded");
    slot.innerHTML = "";
    slot.appendChild(img);
    if (roleTag) slot.appendChild(roleTag);
  });
}

function renderThumbError(slotKey: string, ver: string, caseId: string, filename: string, source = "case") {
  document.querySelectorAll<HTMLElement>(`.plot-thumb[data-slot="${CSS.escape(slotKey)}"]`).forEach((slot) => {
    if ((slot.dataset.source || "case") !== source) return;
    if ((slot.dataset.ver || "") !== ver) return;
    const roleTag = slot.querySelector(".plot-role-tag");
    slot.innerHTML = `<span class="thumb-err">加载失败 · 点此重试</span>`;
    if (roleTag) slot.appendChild(roleTag);
    slot.dataset.retryCase = caseId;
    slot.dataset.retryFile = filename;
  });
}

export function observeVisibleThumbs(root: HTMLElement, scrollRoot?: Element | null) {
  if (plotObserver) plotObserver.disconnect();
  const slots = root.querySelectorAll<HTMLElement>(".plot-thumb[data-slot]");
  if (!slots.length) return;
  const effectiveRoot =
    scrollRoot !== undefined
      ? scrollRoot
      : root.closest(".pool-items-list") || root.closest(".tab-pane") || document.getElementById("pane-cases") || null;
  plotObserver = new IntersectionObserver(
    (entries) => {
      for (const e of entries) {
        if (!e.isIntersecting) continue;
        const el = e.target as HTMLElement;
        const slotKey = el.dataset.slot || "";
        const ver = el.dataset.ver || "";
        const source = normalizeSourceKind(el.dataset.source);
        const slash = slotKey.indexOf("/");
        if (slash > 0) {
          const cid = slotKey.slice(0, slash);
          const fn = slotKey.slice(slash + 1);
          const ck = plotCacheKey(cid, fn, THUMB_WIDTH, ver, source);
          if (!plotFailed.has(ck)) enqueueThumb(cid, fn, ver, source);
        }
        plotObserver?.unobserve(el);
      }
    },
    { root: effectiveRoot, rootMargin: "240px" },
  );
  slots.forEach((s) => {
    if (!s.querySelector("img")) plotObserver?.observe(s);
  });
}
