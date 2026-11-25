import type { CircuitState } from "./types";

const BASE_INTERVAL_MS = 12_000;
const MAX_BACKOFF_MS = 48_000;
const FAILURE_THRESHOLD = 3;

export interface PollController {
  isEnabled(): boolean;
  isUserOverridden(): boolean;
  getCircuitState(): CircuitState;
  setEnabled(enabled: boolean, userAction?: boolean): void;
  recordOutcome(ok: boolean): void;
  resetCircuitForManualRetry(): void;
  attachVisibilityListener(): void;
}

export function createPollController(onTick: () => Promise<void>): PollController {
  let enabled = false;
  let userOverride = false;
  let timer = 0;
  let tickRunning = false;
  let consecutiveFailures = 0;
  let circuit: CircuitState = "closed";
  let nextDueAt = 0;
  let visBound = false;

  function clearTimer() {
    if (timer) {
      window.clearTimeout(timer);
      timer = 0;
    }
  }

  function nextDelayMs(): number {
    if (consecutiveFailures <= 0) return BASE_INTERVAL_MS;
    const raw = Math.min(MAX_BACKOFF_MS, BASE_INTERVAL_MS * Math.pow(2, consecutiveFailures));
    // ±15% jitter avoids synchronized retries on flaky networks
    const jitter = raw * (0.85 + Math.random() * 0.3);
    return Math.round(jitter);
  }

  function updatePollButton() {
    const btn = document.getElementById("btn-poll");
    if (!btn) return;
    if (circuit === "open") {
      btn.classList.remove("active", "warn");
      btn.classList.add("err");
      btn.textContent = "● 已熔断";
      btn.title = "连续探针失败已暂停自动轮询，点击立即重连";
      btn.setAttribute("aria-pressed", "false");
      return;
    }
    btn.classList.remove("err");
    const isDegraded = enabled && consecutiveFailures > 0;
    btn.classList.toggle("warn", isDegraded);
    btn.classList.toggle("active", enabled && !isDegraded);
    if (!enabled) {
      btn.textContent = "实时";
      btn.title = "切换 12s 自动实时刷新";
    } else if (consecutiveFailures > 0) {
      const sec = Math.round(Math.min(MAX_BACKOFF_MS, BASE_INTERVAL_MS * Math.pow(2, consecutiveFailures)) / 1000);
      btn.textContent = `● 退避 ${sec}s`;
      btn.title = `连续失败 ${consecutiveFailures} 次，已自动拉长轮询间隔`;
    } else {
      btn.textContent = "● 实时 12s";
      btn.title = "自动实时刷新中（页面隐藏时自动暂停）";
    }
    btn.setAttribute("aria-pressed", String(enabled));
  }

  function scheduleNext(delayOverride?: number) {
    clearTimer();
    if (!enabled || circuit === "open" || tickRunning) return;
    const delay = delayOverride !== undefined ? Math.max(0, delayOverride) : nextDelayMs();
    nextDueAt = Date.now() + delay;
    if (typeof document !== "undefined" && document.hidden) return;
    timer = window.setTimeout(() => {
      timer = 0;
      void runTick();
    }, delay);
  }

  async function runTick() {
    if (!enabled || circuit === "open" || tickRunning) return;
    if (typeof document !== "undefined" && document.hidden) return;
    tickRunning = true;
    try {
      await onTick();
    } finally {
      tickRunning = false;
      scheduleNext();
    }
  }

  function setEnabled(next: boolean, userAction = false) {
    if (userAction) userOverride = true;
    if (next && circuit === "open") {
      circuit = "half_open";
      consecutiveFailures = 0;
    }
    enabled = next;
    updatePollButton();
    if (enabled) {
      if (userAction && circuit === "half_open") {
        void runTick();
      } else {
        scheduleNext();
      }
    } else {
      clearTimer();
      nextDueAt = 0;
    }
  }

  function recordOutcome(ok: boolean) {
    if (ok) {
      const wasTripped = circuit !== "closed";
      consecutiveFailures = 0;
      circuit = "closed";
      updatePollButton();
      // Resume background scheduling after manual recovery from open/half_open
      if (enabled && !tickRunning && (wasTripped || !timer)) {
        scheduleNext(BASE_INTERVAL_MS);
      }
      return;
    }

    // Half-open probe failure immediately re-trips circuit breaker
    if (circuit === "half_open") {
      consecutiveFailures = FAILURE_THRESHOLD;
      circuit = "open";
      clearTimer();
      nextDueAt = 0;
      updatePollButton();
      return;
    }

    consecutiveFailures++;
    if (consecutiveFailures >= FAILURE_THRESHOLD) {
      circuit = "open";
      clearTimer();
      nextDueAt = 0;
    } else if (enabled && !tickRunning) {
      // Update backoff deadline even if failure came from a manual refresh
      scheduleNext();
    }
    updatePollButton();
  }

  function resetCircuitForManualRetry() {
    if (circuit === "open") {
      circuit = "half_open";
      consecutiveFailures = 0;
      updatePollButton();
    }
  }

  function attachVisibilityListener() {
    if (visBound || typeof document === "undefined") return;
    visBound = true;
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        clearTimer();
      } else if (enabled && circuit !== "open" && !tickRunning) {
        // Respect active backoff deadline instead of bypassing with fixed 12s
        const remaining = nextDueAt > 0 ? nextDueAt - Date.now() : 0;
        if (remaining <= 0) {
          void runTick();
        } else {
          scheduleNext(remaining);
        }
      }
    });
  }

  return {
    isEnabled: () => enabled,
    isUserOverridden: () => userOverride,
    getCircuitState: () => circuit,
    setEnabled,
    recordOutcome,
    resetCircuitForManualRetry,
    attachVisibilityListener,
  };
}
