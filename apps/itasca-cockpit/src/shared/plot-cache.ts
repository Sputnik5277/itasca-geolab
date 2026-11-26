import { safeImgDataUri } from "./dom";
import { callCockpitTool } from "./rpc";

const MAX_PLOT_ITEMS = 48;
const MAX_PLOT_BYTES = 10 * 1024 * 1024; // 10 MB bounded LRU cap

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
const comparePriorityTokens = new Set<number>();
const thumbQueue: Array<{ caseId: string; filename: string; slotKey: string; ver: string; source: string; epoch: number }> = [];

export type PlotSourceKind = "case" | "roadmap" | "theory";

function normalizeSourceKind(source?: string): PlotSourceKind {
  if (source === "roadmap") return "roadmap";
  if (source === "theory") return "theory";
  return "case";
}

export function plotCacheKey(caseId: string, filename: string, maxWidth: number, ver = "", source = "case"): string {
  return `${source || "case"}:${caseId}/${filename}@${maxWidth}#${ver}`;
}

/** Singleflight deduplicated plot fetcher backed by versioned bounded LRU cache. */
export async function loadPlotImage(
  caseId: string,
  filename: string,
  maxWidth = 640,
  ver = "",
  source: PlotSourceKind = "case",
): Promise<any> {
  const srcKind = normalizeSourceKind(source);
  const prefix = `${srcKind}:${caseId}/${filename}@${maxWidth}#`;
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

export function enqueueThumb(caseId: string, filename: string, ver = "", source: PlotSourceKind = "case") {
  const srcKind = normalizeSourceKind(source);
  const slotKey = `${caseId}/${filename}`;
  const cacheKey = plotCacheKey(caseId, filename, 480, ver, srcKind);
  const cached = plotCache.get(cacheKey);
  if (cached?.ok && cached.data_uri) {
    renderThumbIntoSlots(slotKey, ver, filename, cached.data_uri, ver, srcKind);
    return;
  }
  if (pendingThumbs.has(cacheKey)) return;
  pendingThumbs.add(cacheKey);
  thumbQueue.push({ caseId, filename, slotKey, ver, source: srcKind, epoch: thumbEpoch });
  drainThumbQueue();
}

function drainThumbQueue() {
  // Yield thumbnail slots while primary case list/detail or any A/B compare RPC is in flight
  if (casesFetchActive || comparePriorityTokens.size > 0) return;
  // Respect Antigravity 4-in-flight cap: keep thumbnails at <= 2 concurrent
  while (activeThumbLoads < 2 && thumbQueue.length > 0) {
    const job = thumbQueue.shift()!;
    const srcKind = normalizeSourceKind(job.source);
    const cacheKey = plotCacheKey(job.caseId, job.filename, 480, job.ver, srcKind);
    if (job.epoch !== thumbEpoch) {
      pendingThumbs.delete(cacheKey);
      continue;
    }
    activeThumbLoads++;
    void loadPlotImage(job.caseId, job.filename, 480, job.ver, srcKind)
      .then((data) => {
        if (job.epoch !== thumbEpoch) return;
        if (data?.ok && data.data_uri) {
          const resolvedVer = String(data.ver || job.ver);
          renderThumbIntoSlots(job.slotKey, resolvedVer, job.filename, data.data_uri, job.ver, srcKind);
        } else {
          plotFailed.add(cacheKey);
          renderThumbError(job.slotKey, job.ver, job.caseId, job.filename, srcKind);
        }
      })
      .catch(() => {
        if (job.epoch !== thumbEpoch) return;
        plotFailed.add(cacheKey);
        renderThumbError(job.slotKey, job.ver, job.caseId, job.filename, srcKind);
      })
      .finally(() => {
        pendingThumbs.delete(cacheKey);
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

export function observeVisibleThumbs(root: HTMLElement) {
  if (plotObserver) plotObserver.disconnect();
  const slots = root.querySelectorAll<HTMLElement>(".plot-thumb[data-slot]");
  if (!slots.length) return;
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
          const ck = plotCacheKey(cid, fn, 480, ver, source);
          if (!plotFailed.has(ck)) enqueueThumb(cid, fn, ver, source);
        }
        plotObserver?.unobserve(el);
      }
    },
    { root: document.getElementById("pane-cases"), rootMargin: "80px" },
  );
  slots.forEach((s) => {
    if (!s.querySelector("img")) plotObserver?.observe(s);
  });
}
