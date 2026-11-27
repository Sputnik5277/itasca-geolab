import { App } from "@modelcontextprotocol/ext-apps";
import { esc, showToast } from "./dom";
import { store } from "./store";

export const app = new App({ name: "Itasca Cockpit", version: "5.5.0" }, {});

// Global 4-slot priority semaphore enforcing Antigravity's max 4 in-flight tools/call cap
const MAX_IN_FLIGHT_RPC = 4;
const QUEUE_WAIT_TIMEOUT_MS = 15_000;
let inFlightRpc = 0;
const rpcWaiters: Array<{ priority: number; resolve: () => void; reject: (err: Error) => void }> = [];

function acquireRpcSlot(priority: number): Promise<void> {
  if (inFlightRpc < MAX_IN_FLIGHT_RPC) {
    inFlightRpc++;
    return Promise.resolve();
  }
  return new Promise((resolve, reject) => {
    const waiter = {
      priority,
      resolve: () => {
        clearTimeout(qTimer);
        resolve();
      },
      reject: (err: Error) => {
        clearTimeout(qTimer);
        reject(err);
      },
    };
    const qTimer = setTimeout(() => {
      const i = rpcWaiters.indexOf(waiter);
      if (i >= 0) rpcWaiters.splice(i, 1);
      reject(new Error(`RPC 排队超时 (${QUEUE_WAIT_TIMEOUT_MS / 1000}s)：底层宿主请求阻塞，建议关闭并重开 Itasca 驾驶舱标签页恢复`));
    }, QUEUE_WAIT_TIMEOUT_MS);
    const idx = rpcWaiters.findIndex((w) => w.priority > priority);
    if (idx < 0) rpcWaiters.push(waiter);
    else rpcWaiters.splice(idx, 0, waiter);
  });
}

function releaseRpcSlot() {
  const next = rpcWaiters.shift();
  if (next) {
    next.resolve();
  } else {
    inFlightRpc = Math.max(0, inFlightRpc - 1);
  }
}

export function parseToolResult(res: any): any {
  if (res?.structuredContent) return res.structuredContent;
  const txt = res?.content?.find((c: any) => c.type === "text")?.text;
  if (txt) {
    try {
      return JSON.parse(txt);
    } catch {
      return { ok: false, error: txt };
    }
  }
  return { ok: false, error: "Empty response" };
}

const RPC_TIMEOUT_MS = 30_000;

export async function callCockpitTool(name: string, args: Record<string, unknown> = {}): Promise<any> {
  const isLowPrioThumb = name === "cockpit_get_plot_thumbs" || (name === "cockpit_get_plot_image" && Number(args?.max_width || 1100) <= 500);
  await acquireRpcSlot(isLowPrioThumb ? 1 : 0);
  let timer: ReturnType<typeof setTimeout> | undefined;
  let slotReleased = false;
  const releaseOnce = () => {
    if (slotReleased) return;
    slotReleased = true;
    releaseRpcSlot();
  };
  const rpcPromise = Promise.resolve()
    .then(() => app.callServerTool({ name, arguments: args }))
    .finally(releaseOnce);
  // Prevent unhandled rejection if caller already timed out before underlying RPC settles
  rpcPromise.catch(() => {});
  try {
    const res = await Promise.race([
      rpcPromise,
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error(`RPC timeout (${RPC_TIMEOUT_MS / 1000}s): ${name}`)), RPC_TIMEOUT_MS);
      }),
    ]);
    return parseToolResult(res);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

export async function attachContext(text: string, label: string) {
  if (!store.canContext) return;
  try {
    await app.updateModelContext({ content: [{ type: "text", text }] });
    store.attachedLabel = label;
    renderAttachedBar();
    showToast(`已交给对话：${label}`);
  } catch (e: any) {
    showToast(`附加失败：${e?.message || e}`);
  }
}

export async function retractContext() {
  if (!store.canContext) return;
  try {
    await app.updateModelContext({ content: [] });
    store.attachedLabel = "";
    renderAttachedBar();
    showToast("已收回已附加的上下文");
  } catch (e: any) {
    showToast(`收回失败：${e?.message || e}`);
  }
}

export function renderAttachedBar() {
  const bar = document.getElementById("attached-bar");
  if (!bar) return;
  if (!store.attachedLabel || !store.canContext) {
    bar.hidden = true;
    bar.innerHTML = "";
    return;
  }
  bar.hidden = false;
  bar.innerHTML = `
    <span class="att-left"><span class="dot ok sm"></span><span class="truncate">已附给下条对话：<strong>${esc(store.attachedLabel)}</strong></span></span>
    <button type="button" class="btn-ghost-xs" id="btn-retract" title="撤回已附上下文">收回 ×</button>
  `;
  document.getElementById("btn-retract")?.addEventListener("click", () => void retractContext());
}
