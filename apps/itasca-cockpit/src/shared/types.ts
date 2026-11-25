export type TabId = "pulse" | "cases" | "parity" | "fts" | "links";
export const ALL_TABS: readonly TabId[] = ["pulse", "cases", "parity", "fts", "links"];
export type DetailSubTab = "overview" | "log" | "plots";
export type ParitySortKey =
  | "case_id"
  | "peak_mpa"
  | "e_gpa"
  | "tension_pct"
  | "max_err_pct"
  | "plots"
  | "mtime";

export type CircuitState = "closed" | "open" | "half_open";

export type ResourceState<T> =
  | { status: "idle" }
  | { status: "loading"; prev?: T; fetchedAt?: number; tsLabel?: string }
  | { status: "ready"; data: T; fetchedAt: number; tsLabel: string }
  | { status: "stale_error"; data: T; fetchedAt: number; tsLabel: string; error: string }
  | { status: "fatal_error"; error: string };

export function getResourceData<T>(r: ResourceState<T>): T | null {
  if (r.status === "ready" || r.status === "stale_error") return r.data;
  if (r.status === "loading" && r.prev !== undefined) return r.prev;
  return null;
}

export function getResourceError<T>(r: ResourceState<T>): string {
  if (r.status === "stale_error" || r.status === "fatal_error") return r.error;
  return "";
}

export function getResourceTsLabel<T>(r: ResourceState<T>): string {
  if (r.status === "ready" || r.status === "stale_error") return r.tsLabel;
  if (r.status === "loading" && r.tsLabel) return r.tsLabel;
  return "";
}

export function isResourceLoading<T>(r: ResourceState<T>): boolean {
  return r.status === "loading";
}

export function toLoading<T>(r: ResourceState<T>): ResourceState<T> {
  if (r.status === "ready" || r.status === "stale_error") {
    return { status: "loading", prev: r.data, fetchedAt: r.fetchedAt, tsLabel: r.tsLabel };
  }
  if (r.status === "loading") return r;
  return { status: "loading" };
}

export function toReady<T>(data: T, tsLabel?: string): ResourceState<T> {
  const now = Date.now();
  return {
    status: "ready",
    data,
    fetchedAt: now,
    tsLabel: tsLabel || formatClock(now),
  };
}

export function toError<T>(prev: ResourceState<T>, error: string): ResourceState<T> {
  const data = getResourceData(prev);
  if (data !== null) {
    const fetchedAt =
      prev.status === "ready" || prev.status === "stale_error"
        ? prev.fetchedAt
        : prev.status === "loading" && prev.fetchedAt
          ? prev.fetchedAt
          : Date.now();
    const tsLabel = getResourceTsLabel(prev) || formatClock(fetchedAt);
    return { status: "stale_error", data, fetchedAt, tsLabel, error };
  }
  return { status: "fatal_error", error };
}

export function formatClock(ms: number): string {
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}
