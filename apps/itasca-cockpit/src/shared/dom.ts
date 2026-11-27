let toastTimer = 0;

export const reducedMotion = (): boolean =>
  typeof window !== "undefined" &&
  Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);

export function esc(s: unknown): string {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const SAFE_IMG_DATA_URI_RE = /^data:image\/(?:png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=]+$/i;
export function safeImgDataUri(uri: unknown): string {
  const s = String(uri ?? "").trim();
  return SAFE_IMG_DATA_URI_RE.test(s) ? esc(s) : "";
}

export function restoreToastToBody() {
  const el = document.getElementById("toast");
  if (el && el.parentElement !== document.body) {
    document.body.appendChild(el);
  }
}

export function showToast(msg: string) {
  const el = document.getElementById("toast");
  if (!el) return;
  const openDialogs = document.querySelectorAll<HTMLDialogElement>("dialog[open]");
  const openDlg = openDialogs.length > 0 ? openDialogs[openDialogs.length - 1] : null;
  if (openDlg) {
    if (el.parentElement !== openDlg) openDlg.appendChild(el);
  } else if (el.parentElement !== document.body) {
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.classList.toggle("show", Boolean(msg));
  if (toastTimer) window.clearTimeout(toastTimer);
  if (msg) {
    toastTimer = window.setTimeout(() => {
      el.classList.remove("show");
    }, 2400);
  }
}

export function hideToast() {
  const el = document.getElementById("toast");
  if (toastTimer) {
    window.clearTimeout(toastTimer);
    toastTimer = 0;
  }
  if (el) el.classList.remove("show");
}

/** GPU-only distortion-free sliding pill via clip-path inset (zero border-radius squashing, zero reflow). */
export function moveSlider(container: HTMLElement | null, activeBtn: HTMLElement | null) {
  if (!container || !activeBtn) return;
  const thumb = container.querySelector<HTMLElement>(".seg-thumb");
  if (!thumb) return;
  const cW = container.clientWidth;
  const bW = activeBtn.offsetWidth;
  if (cW <= 0 || bW <= 0) return;
  const leftPx = activeBtn.offsetLeft;
  const rightPx = Math.max(0, cW - leftPx - bW);
  thumb.style.clipPath = `inset(2px ${rightPx.toFixed(1)}px 2px ${leftPx.toFixed(1)}px round 5px)`;
  thumb.style.opacity = "1";
}

export function setScaleBar(el: HTMLElement | null, pct: number) {
  if (!el) return;
  const safe = Number.isFinite(pct) ? pct : 0;
  const s = Math.max(0, Math.min(100, safe)) / 100;
  el.style.transform = `scaleX(${s.toFixed(4)})`;
}

export function stageBadge(stage: string): string {
  if (stage === "running") return `<span class="st-pill st-live">运行中</span>`;
  if (stage === "blocked") return `<span class="st-pill st-err">督察否决</span>`;
  if (stage === "closed") return `<span class="st-pill st-ok">已结案</span>`;
  if (stage === "verified") return `<span class="st-pill st-ok">已督察</span>`;
  if (stage === "summary") return `<span class="st-pill st-info">已汇总</span>`;
  if (stage === "draft") return `<span class="st-pill st-muted">草稿</span>`;
  return `<span class="st-pill st-muted">未知</span>`;
}

export function jobStatusZh(status: string): string {
  const s = String(status || "").toUpperCase();
  if (s === "RUNNING") return "运行中";
  if (s === "SUCCEEDED") return "已完成";
  if (s === "FAILED") return "失败";
  if (s === "ADMITTED") return "排队中";
  if (s === "CANCELLED") return "已取消";
  return s || "未知";
}

export function buildStaleBarHtml(msg: string, tsLabel: string, btnId: string): string {
  const stale = tsLabel ? `（上次成功 ${tsLabel}）` : "";
  return `<div class="stale-bar" role="status">
    <span class="err-left"><span class="dot warn sm"></span><span class="truncate" title="${esc(msg)}">${esc(msg)}${esc(stale)}</span></span>
    <button type="button" class="btn-ghost-xs" id="${esc(btnId)}">重试</button>
  </div>`;
}

export function buildFatalErrorCardHtml(msg: string, btnId: string): string {
  return `<div class="card sec-row fatal-err-card" role="alert">
    <span class="err-left"><span class="dot err sm"></span><span class="c-err small truncate" title="${esc(msg)}">${esc(msg)}</span></span>
    <button type="button" class="btn-ghost-xs" id="${esc(btnId)}">重试</button>
  </div>`;
}

export async function copyTextToClipboard(text: string, okMsg = "已复制到剪贴板"): Promise<boolean> {
  const value = String(text ?? "");
  if (!value) {
    showToast("无可复制内容");
    return false;
  }
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(value);
      showToast(okMsg);
      return true;
    }
  } catch {}
  try {
    // Append inside an open modal <dialog> when present, because document.body is inert under showModal()
    const host = document.querySelector<HTMLElement>("dialog[open]") || document.body;
    const ta = document.createElement("textarea");
    ta.value = value;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;left:-9999px;top:0;opacity:0;";
    host.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = typeof document.execCommand === "function" && document.execCommand("copy");
    host.removeChild(ta);
    showToast(ok ? okMsg : "复制受限，请手动选中复制");
    return ok;
  } catch {
    showToast("复制受限，请手动选中复制");
    return false;
  }
}
