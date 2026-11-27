import type { DetailSubTab, ParitySortKey, ResourceState, TabId } from "./types";

export interface PinnedPlotRef {
  caseId: string;
  name: string;
  ver: string;
  role?: string;
  source?: "case" | "roadmap" | "theory" | "gallery";
}

export const store = {
  tab: "pulse" as TabId,
  canContext: false,
  attachedLabel: "",

  // Tab 1: Pulse
  host: { status: "idle" } as ResourceState<any>,
  cpuHistory: [] as number[],
  ramHistory: [] as number[],
  hostInFlight: false,
  selectedAgentRootId: "",
  traceTimeline: { status: "idle" } as ResourceState<any>,
  traceExpanded: false,
  traceSummaryAutoFetched: false,
  traceZoom: 1 as 1 | 2 | 4,
  traceViewMode: "story" as "story" | "gantt",
  traceStoryDetail: true,
  traceSelectedKey: "",
  traceRootId: "",
  traceInFlight: false,

  // Tab 2: Cases
  cases: { status: "idle" } as ResourceState<any>,
  selectedCase: "",
  subTab: "overview" as DetailSubTab,
  userPickedSubTab: false,
  caseListCollapsed: false,
  lineageDrawerOpen: false,
  cardsDrawerOpen: false,
  v2JobsFilter: "formal" as "formal" | "all",
  casesInFlight: false,
  queuedCase: null as { caseId: string; silent: boolean; explicit: boolean } | null,
  caseReqSeq: 0,
  brushedGroup: "",
  pinnedPlot: null as PinnedPlotRef | null,
  lightboxPlot: null as any,
  lightboxReqSeq: 0,
  lightboxTriggerEl: null as HTMLElement | null,

  // Tab 3: Parity
  parity: { status: "idle" } as ResourceState<any>,
  parityInFlight: false,
  paritySortKey: "mtime" as ParitySortKey,
  paritySortAsc: false,

  // Tab 4: FTS & 7-Pool Resting Catalog
  fts: { status: "idle" } as ResourceState<any>,
  ftsInFlight: false,
  ftsQuery: "",
  ftsSw: "",
  ftsVf: "",
  queuedFts: false,
  ftsReqSeq: 0,
  selectedAssetPool: "",
  poolDetailCache: {} as Record<string, any>,
  poolDetailInFlight: false,

  // Tab 5: Links Topology (survives SSH failure & independent of Pulse fatal_error)
  link: null as any,
  linkUpdatedAt: 0,
  selectedLinkNode: "",
  linkScenario: "all" as "all" | "v2" | "ssh" | "bridge",
};
