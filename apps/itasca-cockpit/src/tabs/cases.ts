import {
  closeLightbox,
  openCompareViewer,
  openSingleViewer,
  plotVersion,
} from "../shared/compare-viewer";
import {
  buildFatalErrorCardHtml,
  buildStaleBarHtml,
  copyTextToClipboard,
  esc,
  jobStatusZh,
  moveSlider,
  safeImgDataUri,
  showToast,
  stageBadge,
} from "../shared/dom";
import { IC } from "../shared/icons";
import {
  THUMB_WIDTH,
  enqueueThumb,
  observeVisibleThumbs,
  plotCache,
  plotCacheKey,
  plotFailed,
  resetThumbQueueForCaseSwitch,
  setCasesFetchPriority,
} from "../shared/plot-cache";
import { attachContext, callCockpitTool } from "../shared/rpc";
import { store } from "../shared/store";
import {
  type AssetLineagePayload,
  type DetailSubTab,
  type ModuleLineageNode,
  getResourceData,
  getResourceError,
  getResourceTsLabel,
  toError,
  toLoading,
  toReady,
} from "../shared/types";

let showAllV2Jobs = false;

export { closeLightbox };

/* ==================== PERSISTENT CASES VIEW (SWR/SIE + BRUSHING & LINKING) ==================== */

function renderCasesStaleSlot() {
  const slot = document.getElementById("cases-stale-slot");
  if (!slot) return;
  const err = getResourceError(store.cases);
  if (!err || store.cases.status !== "stale_error") {
    slot.innerHTML = "";
    return;
  }
  slot.innerHTML = buildStaleBarHtml(err, getResourceTsLabel(store.cases), "btn-retry-cases-stale");
  document.getElementById("btn-retry-cases-stale")?.addEventListener("click", () => void fetchCases(undefined, false));
}

function ensureCasesShell(): boolean {
  const pane = document.getElementById("pane-cases");
  if (!pane) return false;
  const data = getResourceData(store.cases);
  if (!data) {
    pane.dataset.mounted = "0";
    if (store.cases.status === "fatal_error") {
      pane.innerHTML = buildFatalErrorCardHtml(store.cases.error, "btn-retry-cases");
      document.getElementById("btn-retry-cases")?.addEventListener("click", () => void fetchCases(undefined, false));
    } else {
      pane.innerHTML = `<div class="card"><div class="skel skel-h"></div><div class="skel skel-line"></div><div class="skel skel-line"></div></div>`;
    }
    return false;
  }
  if (pane.dataset.mounted === "1") return true;
  pane.dataset.mounted = "1";
  pane.innerHTML = `
    <div id="cases-stale-slot"></div>
    <div class="cases-layout">
      <div class="case-list" id="case-list-box">
        <button type="button" class="list-head-btn" id="btn-toggle-cases" title="展开或收起算例列表">
          <span id="case-list-title">算例</span>
          <span class="muted small" id="case-list-chevron">收起 ▴</span>
        </button>
        <div class="case-rows" id="case-rows"></div>
        <div class="v2-jobs-box" id="v2-jobs-box" hidden></div>
      </div>
      <div class="card detail-card" id="case-detail-card">
        <div class="pipeline" id="case-pipeline"></div>
        <div class="sec-row">
          <div class="seg" id="sub-seg">
            <span class="seg-thumb"></span>
            <button type="button" class="seg-btn" data-sub="overview">物理概览</button>
            <button type="button" class="seg-btn" data-sub="log" id="seg-btn-log">实时日志</button>
            <button type="button" class="seg-btn" data-sub="plots" id="seg-btn-plots">全部图件</button>
          </div>
          <button type="button" class="btn-ghost-xs" id="btn-copy-case" title="复制当前算例物性与血缘摘要">复制摘要</button>
        </div>
        <div class="sub-pane-body" id="case-sub-body"></div>
      </div>
    </div>
  `;
  document.getElementById("btn-toggle-cases")?.addEventListener("click", () => {
    store.caseListCollapsed = !store.caseListCollapsed;
    syncCaseListCollapse();
  });
  document.getElementById("btn-copy-case")?.addEventListener("click", () => {
    const det = getResourceData(store.cases)?.detail;
    if (!det?.case_id) {
      showToast("暂无可复制算例");
      return;
    }
    const al = det.asset_lineage;
    const groups: any[] = det.physics?.groups || [];
    const calLine = groups.length
      ? groups.slice(0, 6).map((g) => `${g.label}:${g.actual ?? "-"}/${g.target ?? "-"}(${g.err_pct != null ? `${g.err_pct > 0 ? "+" : ""}${g.err_pct}%` : "-"})`).join(" · ")
      : "暂无标定数据";
    const summary = [
      `[Itasca 算例摘要] ${det.case_id}`,
      `阶段: ${al?.active_module_label || det.stage || "-"} · 返工/回跳: ${al?.rework_count ?? 0}/${al?.backjump_total ?? 0} · 成图: ${(det.plots || []).length} 张`,
      `标定: ${calLine}`,
    ].join("\n");
    void copyTextToClipboard(summary, "已复制算例摘要");
  });
  document.getElementById("sub-seg")?.querySelectorAll<HTMLButtonElement>(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      store.userPickedSubTab = true;
      const next = (btn.dataset.sub as DetailSubTab) || "overview";
      if (next !== store.subTab) {
        store.subTab = next;
        onCasesViewStateChange?.();
        patchCaseDetail(true);
      }
    });
  });
  return true;
}

export function syncCaseListCollapse() {
  const box = document.getElementById("case-list-box");
  const layout = box?.closest(".cases-layout");
  const chev = document.getElementById("case-list-chevron");
  const ttl = document.getElementById("case-list-title");
  if (!box) return;
  const effectiveCollapsed = store.caseListCollapsed;
  box.classList.toggle("collapsed", effectiveCollapsed);
  layout?.classList.toggle("list-collapsed", effectiveCollapsed);
  if (chev) chev.textContent = effectiveCollapsed ? "展开 ▾" : "收起 ▴";
  const cases: any[] = getResourceData(store.cases)?.cases || [];
  const act = cases.find((c) => c.case_id === store.selectedCase);
  if (ttl) {
    ttl.innerHTML =
      effectiveCollapsed && act
        ? `算例 (${cases.length}) · <strong>${esc(act.case_id.split("_")[0])}</strong>`
        : `算例 (${cases.length})`;
  }
}

export function patchCasesView(animateSubPane: boolean) {
  if (!ensureCasesShell()) return;
  renderCasesStaleSlot();
  const casesData = getResourceData(store.cases);
  const cases: any[] = casesData?.cases || [];
  syncCaseListCollapse();

  const rowsWrap = document.getElementById("case-rows");
  if (rowsWrap) {
    const prevScroll = rowsWrap.scrollTop;
    const focusedCase = (document.activeElement as HTMLElement)?.dataset?.case || "";
    const sig = cases
      .map((c) => `${c.case_id}:${c.stage}:${c.plot_count}:${c.case_id === store.selectedCase}`)
      .join("|");
    if (rowsWrap.dataset.sig !== sig) {
      rowsWrap.dataset.sig = sig;
      rowsWrap.innerHTML = cases
        .map((c) => {
          const sel = c.case_id === store.selectedCase ? " active" : "";
          const shortName = c.case_id.length > 24 ? c.case_id.slice(0, 23) + "…" : c.case_id;
          return `<button type="button" class="case-row${sel}" data-case="${esc(c.case_id)}" title="${esc(c.case_id)} · 更新 ${esc(c.updated)}">
          <span class="case-name">${c.active_lock ? `<span class="dot live pulse sm"></span>` : ""}${esc(shortName)}</span>
          <span class="case-meta">
            ${stageBadge(c.stage)}
            ${c.plot_count ? `<span class="mono muted small">${esc(c.plot_count)}图</span>` : ""}
          </span>
        </button>`;
        })
        .join("");
      rowsWrap.querySelectorAll<HTMLButtonElement>(".case-row").forEach((btn) => {
        btn.addEventListener("click", () => {
          const cid = btn.dataset.case || "";
          const activeTarget = store.queuedCase?.caseId || store.selectedCase;
          if (cid && (cid !== activeTarget || store.casesInFlight)) {
            store.userPickedSubTab = false;
            if (window.innerWidth < 820) store.caseListCollapsed = true;
            void fetchCases(cid, false);
          }
        });
      });
      rowsWrap.scrollTop = prevScroll;
      if (focusedCase) {
        rowsWrap
          .querySelector<HTMLButtonElement>(`.case-row[data-case="${CSS.escape(focusedCase)}"]`)
          ?.focus({ preventScroll: true });
      }
    }
  }

  // Render read-only geolab_v2 WAL job ledger strip when available
  const v2Box = document.getElementById("v2-jobs-box");
  if (v2Box) {
    const v2Jobs: any[] = Array.isArray(casesData?.v2_jobs) ? casesData.v2_jobs : [];
    const v2Err = String(casesData?.v2_jobs_err || "");
    if (!v2Jobs.length && !v2Err) {
      v2Box.hidden = true;
      v2Box.innerHTML = "";
      delete v2Box.dataset.sig;
    } else {
      v2Box.hidden = false;
      const isFormalJob = (j: any): boolean => {
        if (typeof j.is_formal === "boolean") return j.is_formal;
        const tok = `${j.idempotency_key || ""} ${j.case_id || ""}`.trim().toLowerCase();
        if (!tok) return false;
        return !/(?:e2e|smoke|dryrun|dry-run|probe|selftest|test[-_])/i.test(tok);
      };
      const formalJobs = v2Jobs.filter(isFormalJob);
      const effFilter: "formal" | "all" = store.v2JobsFilter === "formal" && formalJobs.length > 0 ? "formal" : "all";
      const shownJobs = effFilter === "formal" ? formalJobs : v2Jobs;
      const selLow = (store.selectedCase || "").toLowerCase();
      const selShort = selLow.split("_")[0] || "";
      const v2Sig = `${effFilter}|${showAllV2Jobs}|${selLow}|${v2Err}|${v2Jobs.map((j) => `${j.job_id}:${j.case_id || ""}:${j.status}:${j.exit_code}:${j.updated_at}:${j.elapsed_min ?? ""}:${isFormalJob(j)}`).join("|")}`;
      if (v2Box.dataset.sig !== v2Sig) {
        v2Box.dataset.sig = v2Sig;
        const okCnt = shownJobs.filter((j) => j.status === "SUCCEEDED").length;
        const errRow = v2Err ? `<div class="small c-warn" style="padding:2px 4px">${esc(v2Err)}</div>` : "";
        const filterBtns = formalJobs.length > 0 && formalJobs.length < v2Jobs.length
          ? `<span class="inline-pills">
              <button type="button" class="v2-filter-btn${effFilter === "formal" ? " active" : ""}" data-v2-filter="formal">正式 ${formalJobs.length}</button>
              <button type="button" class="v2-filter-btn${effFilter === "all" ? " active" : ""}" data-v2-filter="all">全部 ${v2Jobs.length}</button>
            </span>`
          : `<span class="mono small muted">${shownJobs.length ? `${okCnt}/${shownJobs.length} 成功` : "只读跳过"}</span>`;
        const maxV2 = showAllV2Jobs ? 8 : 3;
        const visibleJobs = shownJobs.slice(0, maxV2);
        const hidJobs = Math.min(8, shownJobs.length) - visibleJobs.length;
        v2Box.innerHTML = `<div class="v2-jobs-hd">
            <span class="mono small">v2 作业账本</span>
            ${filterBtns}
          </div>
          ${errRow}
          <div class="v2-jobs-list">
            ${visibleJobs
              .map((j) => {
                const st = String(j.status || "").toUpperCase();
                const isRun = st === "RUNNING";
                const cls = st === "SUCCEEDED" ? "p-ok" : st === "FAILED" ? "p-err" : isRun ? "p-ok" : "p-warn";
                const sha = j.output_cas_sha ? String(j.output_cas_sha).slice(0, 7) : "";
                const rc = j.exit_code !== null && j.exit_code !== undefined ? `rc=${j.exit_code}` : "";
                const ik = String(j.idempotency_key || "").trim();
                const jCase = String(j.case_id || "").trim();
                const jCaseLow = jCase.toLowerCase();
                const isFormal = isFormalJob(j);
                const ikLow = ik.toLowerCase();
                const selFullEsc = selLow.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
                const selTokEsc = selShort.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
                const isMatch = jCaseLow
                  ? Boolean(selLow && jCaseLow === selLow)
                  : Boolean(
                      isFormal &&
                        selLow &&
                        ikLow.includes("compare") === selLow.includes("compare") &&
                        (new RegExp(`(?:^|[^a-z0-9_])${selFullEsc}(?:[^a-z0-9_]|$)`).test(ikLow) ||
                          (selShort.length >= 3 && !selLow.includes("_") && new RegExp(`(?:^|[^a-z0-9_])${selTokEsc}(?:[^a-z0-9_]|$)`).test(ikLow))),
                    );
                const rawLabel = ik || jCase;
                const lbl = isFormal && rawLabel
                  ? `<strong>${esc(rawLabel.length > 20 ? `${rawLabel.slice(0, 19)}…` : rawLabel)}</strong>`
                  : rawLabel
                    ? `<span class="muted">[测试]</span> <strong>${esc(rawLabel.length > 16 ? `${rawLabel.slice(0, 15)}…` : rawLabel)}</strong>`
                    : `<span class="muted">[调试]</span> <strong>${esc(j.product || "?")}</strong>·${esc(j.operation || "run")}`;
                const tsTxt = isRun && j.elapsed_min != null
                  ? `<span class="mono small c-ok">已跑 ${esc(j.elapsed_min)}m</span>`
                  : j.ts ? `<span class="mono small muted">${esc(j.ts)}</span>` : "";
                const trId = String(j.trace_id || "").trim();
                const trBtn = trId
                  ? `<button type="button" class="btn-ghost-xs" data-trace-id="${esc(trId)}" title="按需展开 trace ${esc(trId)}">${esc(trId.slice(0, 10))} ▾</button>`
                  : "";
                const tip = `Job ${j.job_id}${trId ? ` · Trace ${trId}` : ""}${j.threads_assigned ? ` · ${j.threads_assigned}核` : ""} · ${j.product || "?"} ${j.operation || ""} · ${j.driver || ""}${j.worker_pid ? ` · PID ${j.worker_pid}` : ""}${ik ? ` · Key: ${ik}` : " · 无名调试单"}${j.ts ? ` · ${j.ts}` : ""} · CAS ${j.output_cas_sha || "无"}${j.err_hint ? `\n错误: ${j.err_hint}` : ""}`;
                return `<div class="v2-job-row${isMatch ? " v2-job-match" : ""}" title="${esc(tip)}">
                  <span class="mono small truncate">${isRun ? `<span class="dot live pulse sm"></span>` : ""}${lbl} ${tsTxt}</span>
                  <span class="inline-pills">${trBtn}<span class="pill ${cls}">${esc(jobStatusZh(st))}</span>${rc ? `<span class="mono small muted">${esc(rc)}</span>` : ""}${sha ? `<span class="mono small muted">${esc(sha)}</span>` : ""}</span>
                </div>`;
              })
              .join("")}
          </div>
          <div id="v2-trace-drawer" hidden></div>${
            shownJobs.length > 3
              ? `<button type="button" class="parity-more-btn" id="btn-v2-jobs-fold">${showAllV2Jobs ? "收起作业账本（仅看最新 3 条）▴" : `展开其余 ${hidJobs} 条作业 ▾`}</button>`
              : ""
          }`;
        v2Box.querySelectorAll<HTMLButtonElement>("[data-v2-filter]").forEach((btn) => {
          btn.addEventListener("click", () => {
            store.v2JobsFilter = btn.dataset.v2Filter === "all" ? "all" : "formal";
            patchCasesView(false);
          });
        });
        v2Box.querySelectorAll<HTMLButtonElement>("[data-trace-id]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const tid = btn.dataset.traceId || "";
            const drawer = document.getElementById("v2-trace-drawer");
            if (tid && drawer) void loadTraceDetailInto(tid, drawer);
          });
        });
        document.getElementById("btn-v2-jobs-fold")?.addEventListener("click", () => {
          showAllV2Jobs = !showAllV2Jobs;
          patchCasesView(false);
        });
        restoreOpenTraceIfAny("v2-trace-drawer");
      }
    }
  }
  patchCaseDetail(animateSubPane);
}

/* ==================== VISUAL ENCODING HELPERS (BULLET GRAPH + SPARKLINE + BRUSH) ==================== */

let traceReqSeq = 0;
let activeOpenTrace: { hostId: string; caseId: string; traceId: string; html: string } | null = null;
let selectedLineageMod = "";

function renderAssetLineagePipeline(pipeEl: HTMLElement, det: any) {
  const al = det.asset_lineage as AssetLineagePayload | undefined;
  if (!al || !Array.isArray(al.modules) || al.modules.length !== 7) {
    pipeEl.dataset.lineageHash = "";
    pipeEl.className = "pipeline";
    const pp = det.pipeline || {};
    const steps: [string, boolean][] = [
      ["建样", pp.scripts],
      ["求解", pp.logs],
      ["汇总", pp.summary],
      ["督察", pp.verifier],
      ["结案", pp.closeout],
    ];
    pipeEl.innerHTML = steps
      .map(
        ([lbl, ok], i) =>
          `<div class="pipe-step ${ok ? "done" : ""}"><span class="pipe-num">${ok ? "✓" : i + 1}</span><span>${lbl}</span></div>`,
      )
      .join("");
    return;
  }

  pipeEl.className = "lineage-wrap";
  const mods = al.modules as ModuleLineageNode[];
  if (selectedLineageMod && !mods.some((m) => m.id === selectedLineageMod)) selectedLineageMod = "";

  const cc = al.causal_chain;
  const lHash = `${det.case_id || ""}|${al.active_module}|${al.rework_count}|${al.has_stale}|${al.lineage_source || ""}|${store.lineageDrawerOpen}|${selectedLineageMod}|${cc?.prov_used?.length || 0}:${cc?.loop_events?.length || 0}:${cc?.writeback_receipts?.length || 0}:${cc?.prov_was_derived_from?.length || 0}|${mods.map((m) => `${m.id}:${m.status}:${m.artifact_count}:${m.latest_mtime_ms}`).join(",")}|${al.active_agent?.state || ""}:${al.active_agent?.model_label || ""}`;
  if (pipeEl.dataset.lineageHash === lHash) {
    return;
  }
  pipeEl.dataset.lineageHash = lHash;

  const modZh: Record<string, string> = {
    prompt: "M1 指令",
    theory: "M2 理论",
    code: "M3 脚本",
    monitor: "M4 监控",
    plot: "M5 成图",
    history: "M6 经验",
    post_processing: "M7 收口",
  };
  const statusGlyph = (st: string) => {
    if (st === "done") return "✓";
    if (st === "active") return "●";
    if (st === "stale") return "⚠";
    if (st === "rework") return "↺";
    return "○";
  };
  const statusZh = (st: string) => {
    if (st === "done") return "就绪";
    if (st === "active") return "活跃";
    if (st === "stale") return "过期";
    if (st === "rework") return "返工";
    return "待命";
  };

  const agentModel = al.active_agent?.model_label
    || (al.active_agent?.model ? `${al.active_agent.model}${al.active_agent.effort ? ` (${al.active_agent.effort})` : ""}` : "");
  const agentTone = al.active_agent?.state === "running"
    ? "p-ok"
    : al.active_agent?.state === "scheduled"
      ? "p-warn"
      : "p-muted";
  const agentChip = al.active_agent
    ? `<span class="pill ${agentTone}">${esc(al.active_agent.role || "主代理")}${agentModel ? ` · ${esc(agentModel)}` : ""}</span>`
    : "";

  const reworkCount = Number(al.rework_count || 0);
  const edges = Array.isArray(al.rework_edges) ? al.rework_edges : [];
  const staleMods = mods.filter((m) => m.status === "stale");
  const edgeTxt = edges
    .slice(0, 2)
    .map((e) => `${modZh[e.from] || e.from}→${modZh[e.to] || e.to}`)
    .join(" · ");
  const firstStaleReason = staleMods[0]?.stale_reason ? ` · ${staleMods[0].stale_reason}` : "";
  const reworkBanner =
    reworkCount > 0 || al.has_stale
      ? `<div class="lineage-rework-banner small">
          <span class="pill p-warn">累计返工 ×${reworkCount}</span>
          <span>${edgeTxt ? `回边 ${esc(edgeTxt)}` : "含历史返工"}${staleMods.length > 0 ? ` · ${staleMods.length} 个下游已过期${esc(firstStaleReason)}` : al.has_stale ? " · 上游待重算" : " · 已重跑恢复"}</span>
        </div>`
      : "";

  const loops = Array.isArray(al.closed_loops) ? al.closed_loops : [];
  const loopsHtml = loops.length
    ? `<div class="lineage-loops small">${loops
        .map((lp) => {
          const cls = lp.status === "active" ? "p-warn" : lp.status === "done" ? "p-ok" : "p-muted";
          return `<span class="pill ${cls}" title="${esc(lp.detail || "")}">${esc(lp.id)} ${esc(lp.label)} · ${esc(lp.detail || lp.status)}</span>`;
        })
        .join("")}${al.files_truncated ? `<span class="pill p-muted" title="已优先保留关键目录，其余文件按最新 mtime 采样">大算例采样</span>` : ""}</div>`
    : "";

  const gridHtml = mods
    .map((m, i) => {
      const selCls = selectedLineageMod === m.id ? " selected" : "";
      const modTag = m.geolab_module || `M${i + 1}`;
      const subMeta = m.status === "active"
        ? "活跃"
        : m.status === "stale"
          ? "已过期"
          : m.status === "rework"
            ? "返工"
            : m.artifact_count > 0
              ? `${m.artifact_count}件`
              : statusZh(m.status);
      const tip = `${modTag} ${m.label} (${m.id}) · 状态=${statusZh(m.status)}${m.updated_hms ? ` · ${m.updated_hms}` : ""}${m.note ? `\n${m.note}` : ""}`;
      return `<button type="button" class="pipe-step ${esc(m.status)}${selCls}" data-lineage-mod="${esc(m.id)}" title="${esc(tip)}">
        <span class="pipe-num">${statusGlyph(m.status)}</span>
        <span class="pipe-lbl-col">
          <span class="pipe-lbl">${esc(modTag)} ${esc(m.label)}</span>
          <span class="pipe-sub mono">${esc(subMeta)}</span>
        </span>
      </button>`;
    })
    .join("");

  const picked = selectedLineageMod ? mods.find((m) => m.id === selectedLineageMod) : null;
  const detailHtml = picked
    ? `<div class="lineage-detail-box small">
        <div class="sec-row">
          <strong>${esc(picked.geolab_module || "")} ${esc(picked.label)} (${esc(picked.id)}) · ${esc(statusZh(picked.status))}</strong>
          <span class="mono muted">${picked.updated_hms ? `最新 ${esc(picked.updated_hms)}` : "暂无落盘产物"}${picked.agent_model ? ` · ${esc(picked.agent_role)} (${esc(picked.agent_model)}${picked.agent_effort ? `/${esc(picked.agent_effort)}` : ""})` : ""}</span>
        </div>
        ${picked.note ? `<div class="${picked.status === "stale" || picked.status === "rework" ? "c-warn" : "muted"}">${esc(picked.note)}</div>` : ""}
        ${picked.artifacts?.length ? `<div class="mono muted truncate">产物：${picked.artifacts.map((a) => `${esc(a.path)} (${a.kb}K)`).join(" · ")}</div>` : ""}
      </div>`
    : "";

  const srcBadge = al.lineage_source === "v2_events"
    ? `<span class="pill p-ok" title="基于 evidence/lineage-events.jsonl 7 类事件确定性回放">v2 事件流确定性回放</span>`
    : `<span class="pill p-muted" title="缺少 lineage-events.jsonl，仅基于文件 mtime 近似推断，不代表 0 返工">${esc(al.lineage_source_label || "v1 mtime 近似·待回填")}</span>`;
  const usedList = Array.isArray(cc?.prov_used) ? cc.prov_used : [];
  const loopList = Array.isArray(cc?.loop_events) ? cc.loop_events : [];
  const backjumpList = loopList.filter((ev) => ev.is_backjump);
  const backjumpTotal = typeof (cc as any)?.backjump_total === "number" ? Number((cc as any).backjump_total) : backjumpList.length;
  const backjumpLabel = backjumpTotal > backjumpList.length
    ? `${backjumpTotal} 次回跳（近 60 条含 ${backjumpList.length} 次）`
    : `${backjumpTotal} 次回跳`;
  const rcptList = Array.isArray(cc?.writeback_receipts) ? cc.writeback_receipts : [];
  const derivedList = Array.isArray(cc?.prov_was_derived_from) ? cc.prov_was_derived_from : [];
  const causalBtnLabel = store.lineageDrawerOpen
    ? "▾ 收起三段因果血缘与回执"
    : `▸ 展开三段因果血缘（吸收 ${usedList.length} 砖 → ${backjumpLabel} → ${rcptList.length} 行回执 / ${derivedList.length} 衍生）`;

  const causalDrawerHtml = store.lineageDrawerOpen
    ? `<div class="tri-causal-grid" id="case-causal-drawer">
        <div class="tri-causal-box">
          <div class="small" style="font-weight:600;margin-bottom:4px">左端 · prov:used 吸收旧砖 (${usedList.length})</div>
          <div class="inline-pills">${usedList.length ? usedList.slice(0, 16).map((u) => `<span class="pill p-accent">${esc(u)}</span>`).join("") : `<span class="small muted">无前置旧砖输入（独立起盘）</span>`}</div>
        </div>
        <div class="tri-causal-box">
          <div class="small" style="font-weight:600;margin-bottom:4px">中段 · 代理/模型/小循环回跳（近 ${loopList.length} 条 · ${backjumpLabel}）</div>
          ${agentChip ? `<div style="margin-bottom:4px">${agentChip}</div>` : ""}
          <div class="causal-ev-list">${loopList.length
            ? loopList.slice(-12).map((ev) => `<div class="small mono ${ev.is_backjump ? "c-err" : "muted"}">${ev.is_backjump ? "↺ " : "• "}${esc(ev.event_type)} [${esc(ev.from || "-")}→${esc(ev.to || "-")}] ${esc(ev.summary || "")}</div>`).join("")
            : `<div class="small muted">${al.lineage_source === "v2_events" ? "无事件回跳记录" : "v1 mtime 近似·待回填（无事件流）"}</div>`
          }</div>
        </div>
        <div class="tri-causal-box">
          <div class="small" style="font-weight:600;margin-bottom:4px">右端 · 离散 prov:wasDerivedFrom (${derivedList.length})</div>
          <div class="inline-pills">${derivedList.length ? derivedList.slice(0, 18).map((d) => `<span class="pill p-ok">${esc(d)}</span>`).join("") : `<span class="small muted">待结案生成衍生品</span>`}</div>
        </div>
        <div class="tri-causal-box tri-causal-wide">
          <div class="small" style="font-weight:600;margin-bottom:4px">M1–M7 WritebackReceipt 写回回执 (${rcptList.length} 行)</div>
          <div class="rcpt-list">${rcptList.length
            ? rcptList.map((r) => {
                const stUp = String(r.status || "").toUpperCase();
                const stCls = stUp.includes("SKIP") ? "p-muted" : stUp.includes("FAIL") || stUp.includes("ERR") ? "p-err" : stUp.includes("HELD") || stUp.includes("WATCH") ? "p-warn" : "p-ok";
                const recTxt = r.record_id || (Array.isArray(r.record_ids) && r.record_ids.length ? r.record_ids.join(",") : "-");
                const shaShort = r.sha256 ? String(r.sha256).slice(0, 8) : "-";
                const ftsTxt = r.fts_synced === true ? "FTS✓" : r.fts_synced === false ? "FTS×" : "FTS·-";
                return `<div class="rcpt-row mono small">
                  <span><strong>${esc(r.module_id || "-")}</strong> · ${esc(r.target_pool || r.substore || "-")}</span>
                  <span class="inline-pills">
                    <span class="pill ${stCls}">${esc(r.status || "-")}</span>
                    <span class="pill p-muted">${esc(shaShort)}</span>
                    <span class="pill ${r.fts_synced === true ? "p-ok" : "p-muted"}">${ftsTxt}</span>
                    ${r.skip_reason ? `<span class="pill p-muted">${esc(r.skip_reason)}</span>` : ""}
                  </span>
                  <span class="muted truncate" title="${esc(recTxt)}">${esc(recTxt)}</span>
                </div>`;
              }).join("")
            : `<div class="small muted">暂无 autoloop-closeout.json 写回回执</div>`
          }</div>
        </div>
      </div>`
    : "";

  const activeEl = document.activeElement as HTMLElement | null;
  let restoreFocusSel = "";
  if (activeEl && pipeEl.contains(activeEl)) {
    if (activeEl.id === "btn-toggle-causal-drawer") restoreFocusSel = "#btn-toggle-causal-drawer";
    else if (activeEl.dataset.lineageMod) restoreFocusSel = `[data-lineage-mod="${CSS.escape(activeEl.dataset.lineageMod)}"]`;
  }
  pipeEl.innerHTML = `
    <div class="lineage-head">
      <span class="mono small muted">GeoLab M1–M7 闭环链 · 当前：<strong>${esc(al.active_module_label || "M1 指令")}</strong></span>
      <span class="inline-pills">${srcBadge}${agentChip}</span>
    </div>
    <div class="lineage-legend muted">
      <span><i class="lg-dot done"></i>就绪</span>
      <span><i class="lg-dot active"></i>活跃</span>
      <span><i class="lg-dot stale"></i>上游已改待重算</span>
      <span><i class="lg-dot rework"></i>返工</span>
      <span>· 点节点查明细</span>
    </div>
    <div class="lineage-grid">${gridHtml}</div>
    ${loopsHtml}
    ${reworkBanner}
    <button type="button" class="drawer-toggle-btn" id="btn-toggle-causal-drawer">${esc(causalBtnLabel)}</button>
    ${causalDrawerHtml}
    ${detailHtml}
  `;
  if (restoreFocusSel) {
    try { pipeEl.querySelector<HTMLElement>(restoreFocusSel)?.focus({ preventScroll: true }); } catch {}
  }

  document.getElementById("btn-toggle-causal-drawer")?.addEventListener("click", () => {
    store.lineageDrawerOpen = !store.lineageDrawerOpen;
    pipeEl.dataset.lineageHash = "";
    renderAssetLineagePipeline(pipeEl, det);
  });

  pipeEl.querySelectorAll<HTMLButtonElement>("[data-lineage-mod]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.lineageMod || "";
      selectedLineageMod = selectedLineageMod === id ? "" : id;
      pipeEl.dataset.lineageHash = "";
      renderAssetLineagePipeline(pipeEl, det);
    });
  });
}

function restoreOpenTraceIfAny(hostId: string) {
  const el = document.getElementById(hostId);
  if (!el) return;
  if (activeOpenTrace && activeOpenTrace.hostId === hostId && activeOpenTrace.caseId === (store.selectedCase || "")) {
    el.hidden = false;
    el.dataset.openTrace = activeOpenTrace.traceId;
    el.innerHTML = activeOpenTrace.html;
    el.querySelector("[data-close-trace]")?.addEventListener("click", () => {
      activeOpenTrace = null;
      el.hidden = true;
      el.dataset.openTrace = "";
    });
  } else {
    if (activeOpenTrace && activeOpenTrace.caseId !== (store.selectedCase || "")) {
      activeOpenTrace = null;
    }
    el.hidden = true;
    el.dataset.openTrace = "";
    el.innerHTML = "";
  }
}

async function loadTraceDetailInto(traceId: string, hostEl: HTMLElement) {
  const hostId = hostEl.id || "v2-trace-drawer";
  const otherId = hostId === "v2-trace-drawer" ? "case-trace-drawer" : "v2-trace-drawer";
  const otherEl = document.getElementById(otherId);
  if (otherEl) {
    otherEl.hidden = true;
    otherEl.dataset.openTrace = "";
    otherEl.innerHTML = "";
  }
  const curCaseId = store.selectedCase || "";
  if (hostEl.dataset.openTrace === traceId && !hostEl.hidden) {
    activeOpenTrace = null;
    hostEl.hidden = true;
    hostEl.dataset.openTrace = "";
    return;
  }
  const reqSeq = ++traceReqSeq;
  hostEl.hidden = false;
  hostEl.dataset.openTrace = traceId;
  const loadHtml = `<div class="sub-card mono small muted">正在按需加载 ${esc(traceId)} 血缘与耗时详情…</div>`;
  hostEl.innerHTML = loadHtml;
  activeOpenTrace = { hostId, caseId: curCaseId, traceId, html: loadHtml };
  try {
    const res = await callCockpitTool("cockpit_list_cases", { trace_id: traceId });
    if (reqSeq !== traceReqSeq || curCaseId !== (store.selectedCase || "")) return;
    const targetEl = document.getElementById(hostId) || hostEl;
    const bindTraceClose = (el: HTMLElement) => {
      el.querySelector("[data-close-trace]")?.addEventListener("click", () => {
        activeOpenTrace = null;
        el.hidden = true;
        el.dataset.openTrace = "";
      });
    };
    if (res?.ok === false) {
      const errHtml = `<div class="sub-card sec-row small c-err"><span>展开 trace 失败：${esc(res.error || "未知服务端错误")}</span><button type="button" class="btn-ghost-xs" data-close-trace="1">收起 ×</button></div>`;
      targetEl.hidden = false;
      targetEl.innerHTML = errHtml;
      activeOpenTrace = { hostId, caseId: curCaseId, traceId, html: errHtml };
      bindTraceClose(targetEl);
      return;
    }
    const td = res?.trace_detail;
    if (!td) {
      const missHtml = `<div class="sub-card sec-row small c-warn"><span>未查到 ${esc(traceId)} 详情</span><button type="button" class="btn-ghost-xs" data-close-trace="1">收起 ×</button></div>`;
      targetEl.hidden = false;
      targetEl.innerHTML = missHtml;
      activeOpenTrace = { hostId, caseId: curCaseId, traceId, html: missHtml };
      bindTraceClose(targetEl);
      return;
    }
    const spans: any[] = Array.isArray(td.timing_spans) ? td.timing_spans : [];
    const decs: any[] = Array.isArray(td.decisions) ? td.decisions : [];
    const incs: any[] = Array.isArray(td.incidents) ? td.incidents : [];
    const job = td.job;
    const okHtml = `<div class="sub-card" style="margin-top:6px">
      <div class="sec-row" style="margin-bottom:4px">
        <span class="mono small"><strong>Trace ${esc(traceId)}</strong>${job ? ` · ${esc(job.product || "")} ${esc(job.status || "")}${job.threads_assigned ? ` · ${esc(job.threads_assigned)}核` : ""}` : ""}</span>
        <button type="button" class="btn-ghost-xs" data-close-trace="1">收起 ×</button>
      </div>
      <div class="small muted">阶段耗时 (${spans.length}): ${spans.length ? spans.map((s) => `${esc(s.phase)}=${esc((Number(s.duration_ms || 0) / 1000).toFixed(1))}s`).join(" · ") : "暂无 Span"}</div>
      <div class="small muted">准入决策 (${decs.length}): ${decs.length ? decs.map((d) => `${esc(d.verdict)}:${esc(d.rule_id)}`).join(" · ") : "暂无记录"}</div>
      ${incs.length ? `<div class="small muted">关联事故 (${incs.length}): ${incs.map((i) => `${esc(i.incident_id)}[${esc(i.status)}]`).join(" · ")}</div>` : ""}
    </div>`;
    targetEl.hidden = false;
    targetEl.dataset.openTrace = traceId;
    targetEl.innerHTML = okHtml;
    activeOpenTrace = { hostId, caseId: curCaseId, traceId, html: okHtml };
    bindTraceClose(targetEl);
  } catch (e: any) {
    if (reqSeq !== traceReqSeq || curCaseId !== (store.selectedCase || "")) return;
    const targetEl = document.getElementById(hostId) || hostEl;
    const excHtml = `<div class="sub-card sec-row small c-err"><span>展开 trace 失败：${esc(e?.message || e)}</span><button type="button" class="btn-ghost-xs" data-close-trace="1">收起 ×</button></div>`;
    targetEl.hidden = false;
    targetEl.innerHTML = excHtml;
    activeOpenTrace = { hostId, caseId: curCaseId, traceId, html: excHtml };
    targetEl.querySelector("[data-close-trace]")?.addEventListener("click", () => {
      activeOpenTrace = null;
      targetEl.hidden = true;
      targetEl.dataset.openTrace = "";
    });
  }
}

function renderTimingRollupCard(det: any): string {
  const tr = det?.timing_rollup;
  if (!tr || (Number(tr.span_count || 0) === 0 && tr.eta_p50_sec == null && !(tr.trace_ids || []).length)) return "";
  const bars: any[] = Array.isArray(tr.phase_bars) ? tr.phase_bars : [];
  const tids: string[] = Array.isArray(tr.trace_ids) ? tr.trace_ids : [];
  const effStr = tr.effective_solve_pct != null ? `${tr.effective_solve_pct}%` : "—";
  const etaStr = tr.eta_p50_sec != null ? `${tr.eta_p50_sec}s${tr.threads ? ` (@${tr.threads}核)` : ""}` : "—";
  const barsHtml = bars.length
    ? `<div class="trig-bars" style="margin-top:5px">${bars
        .map(
          (b) => `<div class="trig-row">
            <span class="mono small truncate" title="${esc(b.phase)}">${esc(b.phase)}</span>
            <div class="bar-track" style="flex:1"><div class="bar-fill-gpu bg-ok" style="transform:scaleX(${(Math.min(100, Number(b.pct || 0)) / 100).toFixed(3)})"></div></div>
            <span class="mono small muted" style="min-width:52px;text-align:right">${esc(b.sec)}s</span>
          </div>`,
        )
        .join("")}</div>`
    : "";
  const traceBtns = tids.length
    ? `<div class="inline-pills" style="margin-top:5px;flex-wrap:wrap">${tids
        .map((id) => `<button type="button" class="btn-ghost-xs" data-trace-id="${esc(id)}">↗ ${esc(id)}</button>`)
        .join("")}</div><div id="case-trace-drawer" hidden></div>`
    : "";
  return `<div class="sub-card">
    <div class="sec-row">
      <span class="sec-title">时间包线与有效算力比</span>
      <span class="inline-pills">
        <span class="pill p-ok">有效求解 ${esc(effStr)}</span>
        <span class="pill p-muted">总计 ${esc(tr.total_sec ?? 0)}s · 核时 ${esc(tr.normalized_core_sec ?? 0)}s</span>
        <span class="pill p-muted" title="按核数归一化的历史同类 P50 耗时基线">基线 P50 ${esc(etaStr)}</span>
      </span>
    </div>
    ${barsHtml}
    ${traceBtns}
  </div>`;
}

function evalQuasiStatic(ekPct: unknown, explicitOk: unknown): "ok" | "warn" | "unknown" {
  if (explicitOk === false) return "warn";
  if (typeof ekPct === "number" && Number.isFinite(ekPct)) {
    return ekPct >= 0 && ekPct < 1.0 ? "ok" : "warn";
  }
  if (explicitOk === true) return "ok";
  return "unknown";
}

function buildBulletSvg(actual: number | null, target: number | null, maxVal: number, errPct: number | null): string {
  const W = 92, H = 14, cy = 7;
  const safeMax = Number.isFinite(maxVal) && maxVal > 0 ? maxVal : 1;
  // Normalize before scaling so huge finite values (e.g. 1e308) cannot overflow maxVal * 1.12 to Infinity
  const norm = (v: number) => {
    const r = (v / safeMax) / 1.12;
    return Number.isFinite(r) ? Math.max(0, Math.min(1, r)) * W : 0;
  };
  if (actual !== null && (!Number.isFinite(actual) || actual < 0)) {
    return `<svg class="bullet-svg" viewBox="0 0 ${W} ${H}" aria-hidden="true">
      <rect x="0" y="2" width="${W}" height="10" rx="2" fill="color-mix(in srgb, var(--warn) 22%, var(--bg3))"/>
      <text x="${W / 2}" y="10" text-anchor="middle" fill="var(--warn)" font-size="9" font-weight="600" font-family="ui-monospace,monospace">异常值</text>
    </svg>`;
  }
  const ae = errPct !== null && Number.isFinite(errPct) ? Math.abs(errPct) : null;
  const fill = ae === null ? "var(--accent)" : ae <= 2.0 ? "var(--ok)" : ae <= 5.0 ? "var(--warn)" : "var(--err)";
  const hasTgt = target !== null && Number.isFinite(target) && target > 0;
  const xTgt = hasTgt ? norm(target) : 0;
  const band5 = hasTgt
    ? `<rect x="${(xTgt * 0.95).toFixed(1)}" y="2" width="${Math.max(2, xTgt * 0.1).toFixed(1)}" height="10" rx="1.5" fill="var(--warn)" opacity="0.22"/>`
    : "";
  const band2 = hasTgt
    ? `<rect x="${(xTgt * 0.98).toFixed(1)}" y="2" width="${Math.max(1.5, xTgt * 0.04).toFixed(1)}" height="10" rx="1" fill="var(--ok)" opacity="0.34"/>`
    : "";
  const bar =
    actual !== null && Number.isFinite(actual) && actual >= 0
      ? `<rect x="0" y="${cy - 2.5}" width="${norm(actual).toFixed(1)}" height="5" rx="2" fill="${fill}"/>`
      : "";
  const tick = hasTgt
    ? `<line x1="${xTgt.toFixed(1)}" y1="1" x2="${xTgt.toFixed(1)}" y2="13" stroke="currentColor" stroke-width="1.6"/>`
    : "";
  return `<svg class="bullet-svg" viewBox="0 0 ${W} ${H}" aria-hidden="true">
    <rect x="0" y="3" width="${W}" height="8" rx="2" fill="var(--bg3)"/>
    ${band5}${band2}${bar}${tick}
  </svg>`;
}

/** Axis-free inline Sparkline rendered ONLY when >= 3 groups share a numeric moisture gradient. */
function buildDecaySparkline(groups: any[]): string {
  const pts = groups
    .filter((g) => typeof g.water === "number" && Number.isFinite(g.water) && typeof g.actual === "number" && Number.isFinite(g.actual))
    .sort((a, b) => a.water - b.water);
  if (pts.length < 3) return "";
  const W = 68, H = 18, pad = 2.5;
  const minW = pts[0].water, maxW = pts[pts.length - 1].water;
  const vals = pts.map((p) => p.actual);
  const minV = Math.min(...vals), maxV = Math.max(...vals);
  // Half-span arithmetic prevents maxV - minV overflow on extreme finite numbers (-1e308..1e308)
  const halfSpanW = maxW / 2 - minW / 2;
  const halfSpanV = maxV / 2 - minV / 2;
  const xAt = (w: number) => {
    const t = halfSpanW > 0 && Number.isFinite(halfSpanW) ? (w / 2 - minW / 2) / halfSpanW : 0.5;
    const clamped = Number.isFinite(t) ? Math.max(0, Math.min(1, t)) : 0.5;
    return pad + clamped * (W - pad * 2);
  };
  const yAt = (v: number) => {
    const t = halfSpanV > 0 && Number.isFinite(halfSpanV) ? (v / 2 - minV / 2) / halfSpanV : 0.5;
    const clamped = Number.isFinite(t) ? Math.max(0, Math.min(1, t)) : 0.5;
    return H - pad - clamped * (H - pad * 2);
  };
  const poly = pts.map((p) => `${xAt(p.water).toFixed(1)},${yAt(p.actual).toFixed(1)}`).join(" ");
  const dots = pts
    .map((p) => `<circle cx="${xAt(p.water).toFixed(1)}" cy="${yAt(p.actual).toFixed(1)}" r="1.9" fill="var(--accent)"/>`)
    .join("");
  return `<svg class="spark-svg" viewBox="0 0 ${W} ${H}" title="强度随含水率梯度衰减趋势 (${pts.length} 工况)">
    <polyline points="${poly}" fill="none" stroke="var(--accent)" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round"/>
    ${dots}
  </svg>`;
}

function plotMatchesBrushedGroup(plotName: string, brushed: string): boolean {
  if (!brushed) return false;
  const low = plotName.toLowerCase();
  const tok = brushed.toLowerCase().trim();
  if (!tok) return false;
  if (low.includes(tok)) return true;
  if (tok.startsWith("sat") && low.includes("sat")) return true;
  if (tok.startsWith("nat") && low.includes("nat")) return true;
  const prefix = tok.split(/[_\s-]/)[0];
  return prefix.length >= 2 && low.includes(prefix);
}

function renderPairsStrip(det: any): string {
  const pairs: any[] = det.plot_pairs || [];
  if (!pairs.length) return "";
  return `<div class="sub-card">
    <div class="sec-row" style="margin-bottom:6px">
      <span class="sec-title">${IC.compare}论文原图 ↔ 本机复现对标组（一键双图同屏）</span>
      <span class="mono small muted">${pairs.length} 组自动配对</span>
    </div>
    <div class="pair-strip">${pairs
      .map(
        (pr, idx) => `<button type="button" class="pair-btn" data-pair-idx="${idx}" title="左图 A: ${esc(pr.ref)} ↔ 右图 B: ${esc(pr.sim)}">
        <span class="pill p-ok">${esc(pr.fig)}</span>
        <span class="mono small truncate">${esc(pr.ref)} ↔ ${esc(pr.sim)}</span>
        <span class="mono small muted">${pr.same_size ? "同尺寸" : pr.ar_diff_pct != null ? `ARΔ${esc(pr.ar_diff_pct)}%` : "对比"}</span>
      </button>`,
      )
      .join("")}</div>
  </div>`;
}

function renderPhysicsOverview(det: any): string {
  const phy = det.physics;
  const kpis: any[] = phy?.kpis || [];
  const groups: any[] = phy?.groups || [];
  const plots: any[] = det.plots || [];
  const activeGrp = store.brushedGroup ? groups.find((g) => g.label === store.brushedGroup) : null;
  const cracks = activeGrp?.cracks || phy?.cracks;
  const energy = phy?.energy;

  const kpiHtml = kpis.length
    ? `<div class="phy-kpis">${kpis
        .slice(0, 6)
        .map(
          (k) =>
            `<div class="mini-kpi"><div class="small muted">${esc(k.label)}</div><div class="mono mini-val">${esc(k.value)}<span class="unit"> ${esc(k.unit)}</span></div></div>`,
        )
        .join("")}</div>`
    : "";

  // Card 2: Cracks + Brushing & Linking + Equal-Scale Small Multiples
  const crackGroups = groups.filter((g) => g.cracks && g.cracks.total > 0);
  const smCracksHtml =
    crackGroups.length >= 2
      ? `<div class="sm-cracks">${crackGroups
          .map((g) => {
            const isSel = store.brushedGroup === g.label;
            return `<button type="button" class="sm-row${isSel ? " active" : ""}" data-brush-group="${esc(g.label)}" title="点击筛选/联动 ${esc(g.label)} 工况">
              <span class="mono small truncate">${esc(g.label)}</span>
              <span class="stack-bar sm-bar"><span style="width:${esc(g.cracks.tension_pct)}%;background:var(--chart-a)"></span><span style="width:${esc(g.cracks.shear_pct)}%;background:var(--chart-b)"></span></span>
              <span class="mono small muted r">${esc(Number(g.cracks.total || 0).toLocaleString())}</span>
            </button>`;
          })
          .join("")}</div>`
      : "";

  const crackHtml = cracks
    ? `<div class="sub-card">
        <div class="sec-row" style="margin-bottom:5px">
          <span class="sec-title">${IC.crack}裂纹类型分布${activeGrp?.cracks ? ` · <span class="c-ok">${esc(activeGrp.label)}</span>` : ""}</span>
          <span class="inline-pills">
            ${activeGrp?.cracks ? `<button type="button" class="btn-ghost-xs" data-clear-brush="1">清除 ×</button>` : ""}
            <span class="mono small">${esc(Number(cracks.total || 0).toLocaleString())} 条</span>
          </span>
        </div>
        <div class="stack-bar"><div style="width:${esc(cracks.tension_pct ?? 0)}%;background:var(--chart-a)"></div><div style="width:${esc(cracks.shear_pct ?? 0)}%;background:var(--chart-b)"></div></div>
        <div class="sec-row mono small" style="margin-top:5px">
          <span style="color:var(--chart-a)">■ 张拉 ${esc(cracks.tension_pct ?? 0)}% (${esc(Number(cracks.tension || 0).toLocaleString())})</span>
          <span style="color:var(--chart-b)">■ 剪切 ${esc(cracks.shear_pct ?? 0)}% (${esc(Number(cracks.shear || 0).toLocaleString())})</span>
        </div>
        ${smCracksHtml}
      </div>`
    : "";

  // Card 3: Energy + Per-Group Quasi-Static & AE b-value Pills (unified honest quasi-static verdict!)
  const qsGroups = groups.filter((g) => g.ek_eb_pct !== undefined || g.quasistatic_ok !== undefined || g.ae_aki_b !== undefined);
  const qsPillsHtml = qsGroups.length
    ? `<div class="qs-pills">${qsGroups
        .map((g) => {
          const isSel = store.brushedGroup === g.label;
          const qsState = evalQuasiStatic(g.ek_eb_pct, g.quasistatic_ok);
          const dotCls = qsState === "ok" ? "c-ok" : qsState === "warn" ? "c-warn" : "muted";
          const ekTxt = g.ek_eb_pct !== undefined ? `${g.ek_eb_pct}%` : (qsState === "unknown" ? "Ek未知" : "");
          const bTxt = g.ae_aki_b !== undefined ? ` b=${g.ae_aki_b}` : "";
          return `<button type="button" class="chip ${isSel ? "active" : ""}" data-brush-group="${esc(g.label)}" title="点击联动 ${esc(g.label)} 工况（准静态门禁 <1%）">
            <span class="${dotCls}">●</span> ${esc(g.label)} ${esc(ekTxt)}${esc(bTxt)}
          </button>`;
        })
        .join("")}</div>`
    : "";

  const activeEk = activeGrp ? activeGrp.ek_eb_pct : energy?.ek_eb_pct;
  const activeQsExplicit = activeGrp ? activeGrp.quasistatic_ok : undefined;
  const energyQsState = evalQuasiStatic(activeEk, activeQsExplicit);
  const energyPillCls = energyQsState === "ok" ? "p-ok" : energyQsState === "warn" ? "p-warn" : "p-muted";
  const energyPillLabel =
    energyQsState === "ok"
      ? `准静态达标${activeEk !== undefined ? ` · ${esc(activeEk)}%` : ""}`
      : energyQsState === "warn"
        ? `准静态告警${activeEk !== undefined ? ` · ${esc(activeEk)}%` : ""}`
        : "准静态未知";
  const eStrain = Number(energy?.strain_pct || 0);
  const eSlip = Number(energy?.slip_pct || 0);
  const eDamp = Number(energy?.damp_pct || 0);
  const eOther = Math.max(0, Number((100 - eStrain - eSlip - eDamp).toFixed(1)));
  const energyHtml = energy
    ? `<div class="sub-card">
        <div class="sec-row" style="margin-bottom:5px">
          <span class="sec-title">${IC.energy}机械能分配${activeGrp ? ` · <span class="c-ok">${esc(activeGrp.label)}</span>` : ""}</span>
          <span class="pill ${energyPillCls}" title="动能/边界功比值 <1% 且未标定失败才满足准静态门禁">${energyPillLabel}</span>
        </div>
        <div class="stack-bar">
          <div style="width:${esc(energy.strain_pct)}%;background:var(--ok)"></div>
          <div style="width:${esc(energy.slip_pct)}%;background:var(--chart-b)"></div>
          <div style="width:${esc(energy.damp_pct)}%;background:var(--chart-ref)"></div>
        </div>
        <div class="legend-grid mono small" style="margin-top:5px">
          <span><i class="lg-dot" style="background:var(--ok)"></i>应变 ${esc(energy.strain_pct)}%</span>
          <span><i class="lg-dot" style="background:var(--chart-b)"></i>滑移 ${esc(energy.slip_pct)}%</span>
          <span><i class="lg-dot" style="background:var(--chart-ref)"></i>阻尼 ${esc(energy.damp_pct)}%</span>
          ${eOther > 0.5 ? `<span class="muted"><i class="lg-dot" style="background:var(--chart-idle)"></i>其他 ${eOther}%</span>` : ""}
        </div>
        ${qsPillsHtml}
      </div>`
    : "";

  // Card 1: Multi-Condition Calibration Bullet Graph + Decay Sparkline + Keyboard-Accessible Brush
  const positiveVals = groups
    .flatMap((g) => [Number(g.actual), Number(g.target)])
    .filter((v) => Number.isFinite(v) && v > 0);
  const maxCalibVal = positiveVals.length ? Math.max(...positiveVals) : 1;
  const sparkHtml = buildDecaySparkline(groups);
  const groupHtml = groups.length
    ? `<div class="sub-card">
        <div class="sec-row" style="margin-bottom:5px">
          <span class="sec-title" title="点击工况行可联动裂纹分布与图件">${IC.calib}多工况标定对标</span>
          <span class="inline-pills">
            ${sparkHtml}
            ${store.brushedGroup ? `<button type="button" class="btn-ghost-xs" data-clear-brush="1" title="点击或按 Esc 清除筛选">已选 ${esc(store.brushedGroup)} · Esc 清除 ×</button>` : `<span class="small muted">点行联动筛图 · ≤2% 达标</span>`}
          </span>
        </div>
        <div class="tbl-scroll"><table class="tbl mono"><thead><tr><th>工况</th><th class="r">目标</th><th class="r">实测</th><th class="r">子弹图 / 误差</th></tr></thead><tbody>
          ${groups
            .map((g) => {
              const ae = g.err_pct !== null && Number.isFinite(g.err_pct) ? Math.abs(g.err_pct) : null;
              const isPass = typeof g.err_pass === "boolean" ? g.err_pass : (ae !== null && ae <= 2.0);
              const cls = ae === null ? "muted" : isPass ? "c-ok" : ae <= 5.0 ? "c-warn" : "c-err";
              const isBrushed = store.brushedGroup === g.label;
              const bullet = buildBulletSvg(g.actual, g.target, maxCalibVal, g.err_pct);
              return `<tr class="click-row group-row${isBrushed ? " brushed" : ""}" data-brush-group="${esc(g.label)}" title="点击联动 ${esc(g.label)} 工况（再点取消）">
              <td><button type="button" class="tbl-link-btn" data-brush-btn="${esc(g.label)}" aria-pressed="${isBrushed}">${esc(g.label)}${g.water !== null && g.water !== undefined ? ` <span class="muted">(${esc(g.water)}%)</span>` : ""}</button></td>
              <td class="r muted">${esc(g.target ?? "-")}</td>
              <td class="r">${esc(g.actual ?? "-")}</td>
              <td class="r ${cls}"><span class="bullet-cell">${bullet}<span>${g.err_pct !== null ? `${esc(g.err_pct > 0 ? "+" : "")}${esc(g.err_pct)}%` : "-"}</span></span></td>
            </tr>`;
            })
            .join("")}
        </tbody></table></div>
      </div>`
    : "";

  // Sort plots so brushed-group matches float first when active
  const matchedPlotCount = store.brushedGroup
    ? plots.filter((p) => plotMatchesBrushedGroup(p.name, store.brushedGroup)).length
    : 0;
  const sortedOverviewPlots = store.brushedGroup
    ? [...plots].sort((a, b) => Number(plotMatchesBrushedGroup(b.name, store.brushedGroup)) - Number(plotMatchesBrushedGroup(a.name, store.brushedGroup)))
    : plots;

  const pinBadge =
    store.pinnedPlot && store.pinnedPlot.caseId === det.case_id
      ? `<button type="button" class="btn-ghost-xs" id="btn-clear-pin-overview" title="收回已钉选的左图 A">已钉 A: ${esc(store.pinnedPlot.name.slice(0, 16))} ×</button>`
      : "";
  const brushPlotHint =
    store.brushedGroup && matchedPlotCount === 0 && sortedOverviewPlots.length > 0
      ? `<div class="small muted" style="margin-bottom:5px">当前 ${sortedOverviewPlots.length} 图中无含 “${esc(store.brushedGroup)}” 命名匹配，已保持全量展示</div>`
      : "";
  const stripHtml = sortedOverviewPlots.length
    ? `<div class="sub-card">
        <div class="sec-row" style="margin-bottom:6px">
          <span class="sec-title" title="点击预览大图，钉选 A 后可与任意图同屏对比">${IC.plot}最新成图</span>
          <span class="inline-pills">${pinBadge}<span class="mono small muted">共 ${sortedOverviewPlots.length} 张</span></span>
        </div>
        ${brushPlotHint}
        <div class="plot-strip">${sortedOverviewPlots.slice(0, 4).map((p) => renderPlotButton(det.case_id, p, true)).join("")}</div>
      </div>`
    : "";

  const liveGroups: any[] = Array.isArray(det.live_groups) ? det.live_groups : [];
  const stepLabels = ["建样", "胶结", "标定", "求解", "落盘"];
  const runningLgCnt = liveGroups.filter((g) => String(g.status || "") === "running").length;
  const lgHeaderTxt = runningLgCnt > 0
    ? `工况进度（${runningLgCnt} 运行中 / 共 ${liveGroups.length} 组）`
    : `工况进度（共 ${liveGroups.length} 组）`;
  const liveGroupsBoard = liveGroups.length
    ? `<div class="sub-card live-groups-board">
        <div class="sec-row" style="margin-bottom:7px">
          <span class="sec-title">${runningLgCnt > 0 ? `<span class="dot live sm"></span>` : ""}${lgHeaderTxt}</span>
          <button type="button" class="btn-ghost-xs" id="btn-overview-jump-log">查看原始日志 →</button>
        </div>
        <div class="lg-grid">
          ${liveGroups
            .map((g) => {
              const st = String(g.status || "stopped");
              const isRun = st === "running";
              const isDone = st === "done";
              const isFail = st === "failed";
              const sIdx = Math.max(0, Math.min(5, Number(g.stage_idx || 0)));
              const pillCls = isDone ? "p-ok" : isFail ? "p-err" : isRun ? "p-ok" : "p-muted";
              const runStageTxt = sIdx >= 3 ? "求解中" : sIdx === 2 ? "准备求解" : sIdx === 1 ? "胶结中" : "建样中";
              const pillTxt = isDone
                ? "已完成 ✓"
                : isFail
                  ? "已失败/取消"
                  : isRun
                    ? `${runStageTxt}${g.elapsed_min != null ? ` · 已跑 ${g.elapsed_min}m` : ""}`
                    : "已停止";
              const stepsHtml = stepLabels
                .map((sl, i) => {
                  const n = i + 1;
                  const done = isDone || n <= sIdx;
                  const curr = isRun && n === Math.min(5, sIdx + 1);
                  const cls = done ? "done" : curr ? "curr" : "";
                  const sym = done ? "✓" : curr ? "●" : "○";
                  return `<span class="lg-step ${cls}">${sym} ${sl}</span>`;
                })
                .join("");
              return `<div class="lg-card tone-${isFail ? "fault" : isRun || isDone ? "ok" : "muted"}">
                <div class="sec-row">
                  <span class="mono small"><strong>${isRun ? `<span class="dot live pulse sm"></span>` : ""}${esc(g.group)}</strong>${g.worker_pid ? ` <span class="muted">PID ${esc(g.worker_pid)}</span>` : ""}</span>
                  <span class="pill ${pillCls}">${esc(pillTxt)}</span>
                </div>
                <div class="lg-steps">${stepsHtml}</div>
                <div class="lg-action">${esc(g.action_zh)}</div>
                <div class="mono small muted truncate" title="${esc(g.metrics_zh)}">${esc(g.metrics_zh)}</div>
              </div>`;
            })
            .join("")}
        </div>
      </div>`
    : "";

  const lockedLogBanner = !liveGroups.length && det.locked_log
    ? `<div class="locked-log-banner mono small">
        <span class="dot live pulse sm"></span>
        <span>主日志 <strong>${esc(det.locked_log.name)}</strong> (${esc(det.locked_log.kb)} KB · ${esc(det.locked_log.updated)}) 正被求解器独占写入${det.log_name ? `，已自动回退显示 ${esc(det.log_name)}` : ""}</span>
      </div>`
    : "";
  const liveProgressCard =
    !liveGroups.length && !kpis.length && !plots.length && (det.log_lines?.length || det.locked_log)
      ? `<div class="sub-card">
          <div class="sec-row" style="margin-bottom:6px">
            <span class="sec-title"><span class="dot live pulse sm"></span>计算运行进展（尚无物性汇总）</span>
            <button type="button" class="btn-ghost-xs" id="btn-overview-jump-log">查看实时日志 →</button>
          </div>
          ${lockedLogBanner}
          ${
            det.log_lines?.length
              ? `<div class="log-box mono" style="max-height:180px">${det.log_lines
                  .slice(-8)
                  .map((l: any) => `<div class="log-ln ${l.err ? "log-err" : ""}"><span class="ln-no">${l.n}</span><span>${esc(l.t)}</span></div>`)
                  .join("")}</div>`
              : `<div class="small muted">求解器正在写入独占日志，待释放或产出 trace 后自动展示。</div>`
          }
        </div>`
      : "";
  const rm = det.roadmap;
  const rmItems: any[] = rm && rm.available
    ? (Array.isArray(rm.items) && rm.items.length > 0
        ? rm.items
        : rm.png
          ? [{
              source: "roadmap",
              kind: rm.archetype || "FLOW-ADAPTIVE",
              label: "自适应拓展路线图",
              png: rm.png,
              ver: rm.ver || rm.ir_hash || "",
              svg: rm.svg || "",
              crossings: rm.crossings ?? 0,
              overlaps: rm.overlaps ?? 0,
              generated_at: rm.generated_at || "",
            }]
          : [])
    : [];
  const roadmapHtml = rmItems.length > 0
    ? (() => {
        const totalOv = rmItems.reduce((s, it) => s + Number(it.overlaps || 0), 0) + Number(rm?.overlaps || 0);
        const totalCr = rmItems.reduce((s, it) => s + Number(it.crossings || 0), 0) + Number(rm?.crossings || 0);
        const hasGeomIssue = totalOv > 0 || totalCr > 0;
        const hasAdaptive = rmItems.some((it) => it.source === "roadmap");
        const hasBaseFlows = rmItems.some((it) => it.kind === "FLOW-01" || it.kind === "FLOW-02");
        const badgeTxt = hasGeomIssue
          ? `待复核 · 交叉${totalCr} 重叠${totalOv}`
          : hasAdaptive && hasBaseFlows
            ? "双母版 + 自适应 · 零交叉"
            : hasAdaptive
              ? "标准拓展 · 零重叠零交叉"
              : `标准方法母版 ${rmItems.length} 张`;
        const cardsHtml = rmItems
          .map((it, idx) => {
            const itSrc = it.source === "roadmap" ? "roadmap" : "case";
            const itVer = String(it.ver || rm?.ir_hash || "");
            const slotKey = `${det.case_id}/${it.png}`;
            const ck = plotCacheKey(det.case_id, it.png, THUMB_WIDTH, itVer, itSrc);
            const cached = plotCache.get(ck);
            const failed = plotFailed.has(ck);
            const thumbInner = cached?.ok && cached.data_uri
              ? `<img class="thumb-img loaded" src="${safeImgDataUri(cached.data_uri)}" alt="${esc(it.label || it.png)}"/>`
              : failed
                ? `<span class="thumb-err">加载失败 · 点此重试</span>`
                : `<div class="skel skel-fill"></div>`;
            const subLine = it.generated_at
              ? `生成于 ${it.generated_at}${it.svg ? " · 含 SVG" : ""}`
              : it.updated
                ? `${it.updated}${it.kb ? ` · ${it.kb} KB` : ""}`
                : "点击放大核查";
            return `<div class="roadmap-item">
              <button type="button" class="roadmap-thumb-btn" data-roadmap-plot="${esc(it.png)}" data-ver="${esc(itVer)}" data-source="${esc(itSrc)}" data-rm-idx="${idx}">
                <div class="plot-thumb sm" data-slot="${esc(slotKey)}" data-ver="${esc(itVer)}" data-source="${esc(itSrc)}">${thumbInner}</div>
              </button>
              <div class="roadmap-item-cap">
                <div class="roadmap-item-title truncate" title="${esc(it.label || it.png)}">${esc(it.label || it.png)}</div>
                <div class="small muted truncate" title="${esc(it.png)}">${esc(subLine)}</div>
              </div>
            </div>`;
          })
          .join("");
        return `<div class="sub-card" id="case-roadmap-card">
          <div class="sec-row" style="margin-bottom:8px">
            <span class="sec-title">技术路线图与方法流程</span>
            <span class="inline-pills">
              <span class="pill p-muted">共 ${rmItems.length} 张</span>
              <span class="pill ${hasGeomIssue ? "p-err" : "p-ok"}">${esc(badgeTxt)}</span>
            </span>
          </div>
          <div class="roadmap-grid">${cardsHtml}</div>
        </div>`;
      })()
    : "";

  const fallbackKv =
    !kpis.length && !groups.length && det.summary_kv.length
      ? `<div class="tbl-scroll"><table class="tbl kv"><tbody>${det.summary_kv.map((r: any) => `<tr><td class="muted">${esc(r.k)}</td><td class="mono">${esc(r.v)}</td></tr>`).join("")}</tbody></table></div>`
      : !kpis.length && !plots.length && !liveGroupsBoard && !liveProgressCard && !roadmapHtml
        ? `<div class="empty-soft">计算尚未生成物性汇总，可切「实时日志」跟踪进度</div>`
        : "";

  const renderTransparentCardsHtml = (): string => {
    const tc = det.transparent_cards;
    if (!tc || typeof tc !== "object") return "";
    const th = tc.theory || { available: false };
    const asm = tc.assembly || { available: false };
    const prb = tc.probes || { available: false };
    const pp = tc.plot_plan || { available: false };
    const anyAvail = Boolean(th.available || asm.available || prb.available || pp.available);
    if (!anyAvail) {
      return `<div class="sub-card" id="case-transparent-cards">
        <div class="sec-row">
          <span class="sec-title">第 2/3 棒透明卡片</span>
          <span class="pill p-muted">0/4 待物化</span>
        </div>
        <div class="small muted" style="margin-top:4px">当前算例尚未产出 <code>outputs/theory/</code>、<code>assembly_manifest.json</code>、<code>probe_manifest.json</code> 或 <code>plot_plan.json</code>，物化后自动点亮。</div>
      </div>`;
    }

    const thPlots: any[] = Array.isArray(th.theory_plots) ? th.theory_plots : [];
    const thPlotsHtml = thPlots.length
      ? `<div class="roadmap-grid" style="margin-top:6px">${thPlots.map((tp, idx) => {
          const slotKey = `${det.case_id}/${tp.name}`;
          const ver = String(tp.ver || "");
          const ck = plotCacheKey(det.case_id, tp.name, THUMB_WIDTH, ver, "theory");
          const cached = plotCache.get(ck);
          const failed = plotFailed.has(ck);
          const inner = cached?.ok && cached.data_uri
            ? `<img class="thumb-img loaded" src="${safeImgDataUri(cached.data_uri)}" alt="${esc(tp.name)}"/>`
            : failed
              ? `<span class="thumb-err">加载失败 · 点此重试</span>`
              : `<div class="skel skel-fill"></div>`;
          return `<div class="roadmap-item">
            <button type="button" class="theory-thumb-btn" data-theory-plot="${esc(tp.name)}" data-ver="${esc(ver)}" data-th-idx="${idx}">
              <div class="plot-thumb sm" data-slot="${esc(slotKey)}" data-ver="${esc(ver)}" data-source="theory">${inner}</div>
            </button>
            <div class="roadmap-item-cap">
              <div class="roadmap-item-title truncate">${esc(tp.name)}</div>
              <div class="small muted mono">${tp.kb ? `${tp.kb} KB` : "理论图"}</div>
            </div>
          </div>`;
        }).join("")}</div>`
      : "";

    const ppMode = String(pp.plot_mode || "").toLowerCase();
    const ppBadge = pp.available
      ? `<span class="pill ${ppMode === "reproduce" ? "p-accent" : "p-ok"}">${ppMode === "reproduce" ? "reproduce · 顶刊复现双轨" : ppMode === "original" ? "original · 原创制图轨" : esc(pp.plot_mode || "已路由")}</span>`
      : `<span class="pill p-muted">plot_plan 未物化</span>`;

    return `<div class="sub-card" id="case-transparent-cards">
      <div class="sec-row" style="margin-bottom:6px">
        <span class="sec-title">第 2/3 棒透明卡片</span>
        <span class="inline-pills">
          <span class="pill ${th.available ? "p-ok" : "p-muted"}">M2 理论${th.available ? "✓" : "·待物化"}</span>
          <span class="pill ${asm.available ? "p-ok" : "p-muted"}">M3 乐高${asm.available ? "✓" : "·待物化"}</span>
          <span class="pill ${prb.available ? "p-ok" : "p-muted"}">M4 探针${prb.available ? "✓" : "·待物化"}</span>
          ${ppBadge}
        </span>
      </div>
      <div class="tc-grid">
        <div class="tc-box">
          <div class="small" style="font-weight:600;margin-bottom:4px">M2 理论推导与交接 (${th.available ? esc(th.paper_id || th.title || "就绪") : "未产出"})</div>
          ${th.available ? `
            <div class="inline-pills" style="margin-bottom:4px">
              ${(th.eq_ids || []).slice(0, 6).map((e: string) => `<span class="pill p-accent">${esc(e)}</span>`).join("")}
              ${(th.errata_ids || []).slice(0, 4).map((e: string) => `<span class="pill p-warn">${esc(e)}</span>`).join("")}
              ${(th.pending_c_tier || []).slice(0, 4).map((c: string) => `<span class="pill p-muted">C:${esc(c)}</span>`).join("")}
            </div>
            ${(th.handoff_slots || []).length ? `<div class="mono small muted">槽位映射：${th.handoff_slots.slice(0, 6).map((s: string) => esc(s)).join(" · ")}</div>` : ""}
            ${(th.required_monitor_probes || []).length ? `<div class="mono small muted">所需探针：${th.required_monitor_probes.slice(0, 6).map((p: string) => esc(p)).join(", ")}</div>` : ""}
            ${th.derivation_summary ? `<pre class="tc-pre small muted">${esc(th.derivation_summary.slice(0, 500))}</pre>` : ""}
            ${thPlotsHtml}
          ` : `<div class="small muted">待产出 outputs/theory/{derivation_card.md, theory_spec.json, theory_to_sim_handoff.json}</div>`}
        </div>
        <div class="tc-box">
          <div class="small" style="font-weight:600;margin-bottom:4px">M3/M4 乐高装配与三钩子探针配方</div>
          ${asm.available ? `
            <div class="mono small">骨架：<strong>${esc(asm.backbone_id || "-")}</strong> · ${esc(asm.engine || "")} · ${esc(asm.loading_mode || "")} ${asm.gate_passed ? `<span class="pill p-ok">门禁✓</span>` : ""}</div>
            <div class="inline-pills" style="margin:4px 0">${(asm.s3_plugin_ids || []).map((p: string) => `<span class="pill p-accent">[S3] ${esc(p)}</span>`).join("") || `<span class="small muted">无 [S3] 插件</span>`}</div>
            ${(asm.spans || []).length ? `<div class="tc-spans mono small">${asm.spans.slice(0, 8).map((sp: any) => `<div>[${esc(sp.slot)}] ${esc(sp.brick_id)} · L${sp.line_start}–${sp.line_end}</div>`).join("")}</div>` : ""}
          ` : `<div class="small muted">M3 assembly_manifest.json 待物化</div>`}
          ${prb.available ? `
            <div class="mono small" style="margin-top:6px">探针 (${(prb.probe_ids || []).length}) · 实采量 (${(prb.available_quantities || []).length}) ${prb.gate_passed ? `<span class="pill p-ok">守卫✓</span>` : ""}</div>
            <div class="inline-pills" style="margin-top:3px">${(prb.probe_ids || []).slice(0, 8).map((p: string) => `<span class="pill p-ok">${esc(p)}</span>`).join("")}</div>
            ${(prb.available_quantities || []).length ? `<div class="mono small muted" style="margin-top:3px">实采变量：${prb.available_quantities.slice(0, 10).map((q: string) => esc(q)).join(", ")}</div>` : ""}
            ${(prb.unfulfilled_quantities || []).length ? `<div class="mono small c-warn">缺失量：${prb.unfulfilled_quantities.join(", ")}</div>` : ""}
          ` : `<div class="small muted" style="margin-top:4px">M4 probe_manifest.json 待物化</div>`}
          ${pp.available && Array.isArray(pp.figures) && pp.figures.length ? `
            <div class="mono small" style="margin-top:6px">M5 路由规划 (${pp.figures.length} 图 · ${ppMode || "auto"})</div>
            <div class="inline-pills" style="margin-top:3px">${pp.figures.slice(0, 6).map((fg: any) => `<span class="pill ${fg.plot_mode === "reproduce" ? "p-accent" : "p-ok"}">${esc(fg.fig_id)}:${esc(fg.plot_mode || ppMode)}</span>`).join("")}</div>
          ` : ""}
        </div>
      </div>
    </div>`;
  };

  const transparentCardsHtml = renderTransparentCardsHtml();

  const secondaryBlocks = [renderTimingRollupCard(det), roadmapHtml, transparentCardsHtml, liveProgressCard, fallbackKv].filter(Boolean);
  return `
    ${liveGroupsBoard}
    ${phy?.title ? `<div class="case-title">${esc(phy.title)}</div>` : ""}
    ${kpiHtml}
    ${groupHtml}
    ${renderPairsStrip(det)}
    ${stripHtml}
    ${crackHtml || energyHtml ? `<div class="two-col">${crackHtml}${energyHtml}</div>` : ""}
    ${secondaryBlocks.length ? `<div class="zone-divider">过程与方法档案</div>${secondaryBlocks.join("")}` : ""}
  `;
}

function renderPlotButton(caseId: string, p: any, compact: boolean): string {
  const slotKey = `${caseId}/${p.name}`;
  const ver = plotVersion(p);
  const ck = plotCacheKey(caseId, p.name, THUMB_WIDTH, ver);
  const cached = plotCache.get(ck);
  const failed = plotFailed.has(ck);
  const isPinned = store.pinnedPlot?.caseId === caseId && store.pinnedPlot?.name === p.name;
  const hasOtherPin = Boolean(store.pinnedPlot && store.pinnedPlot.caseId === caseId && store.pinnedPlot.name !== p.name);
  const isMatched = plotMatchesBrushedGroup(p.name, store.brushedGroup);
  const roleTag = p.role === "ref" ? `<span class="plot-role-tag">原图</span>` : "";
  const safeThumbUri = safeImgDataUri(cached?.data_uri);
  const thumbInner = safeThumbUri
    ? `<img class="thumb-img loaded" src="${safeThumbUri}" alt="${esc(p.name)}"/>`
    : failed
      ? `<span class="thumb-err">加载失败 · 点此重试</span>`
      : `<div class="skel skel-fill"></div>`;
  const pinLabel = isPinned ? "已钉A" : hasOtherPin ? "对比A" : "钉选A";
  const pinAction = isPinned ? "unpin" : hasOtherPin ? "compare" : "pin";
  return `<div class="plot-tile${isMatched ? " plot-match" : ""}${isPinned ? " plot-pinned" : ""}">
    <button type="button" class="plot-card" data-plot="${esc(p.name)}" data-ver="${esc(ver)}">
      <div class="plot-thumb${compact ? " sm" : ""}" data-slot="${esc(slotKey)}" data-ver="${esc(ver)}">${thumbInner}${roleTag}</div>
      <div class="plot-cap">
        <span class="plot-fn" title="${esc(p.name)}">${esc(p.name)}</span>
      </div>
    </button>
    <div class="plot-foot">
      <span class="mono small muted">${p.kb != null ? `${esc(p.kb)}K` : ""}</span>
      <button type="button" class="plot-pin-btn${hasOtherPin ? " cmp-ready" : ""}" data-pin-act="${pinAction}" data-plot="${esc(p.name)}" data-ver="${esc(ver)}" title="${hasOtherPin ? "与已钉选左图 A 同屏对比" : isPinned ? "取消钉选" : "钉选为左图 A，再点其他图即可同屏对比"}">${pinLabel}</button>
    </div>
  </div>`;
}

export function patchCaseDetail(animateEntrance: boolean, forceRebuild = false) {
  const det = getResourceData(store.cases)?.detail;
  const pipeEl = document.getElementById("case-pipeline");
  const subBody = document.getElementById("case-sub-body");
  if (!det) {
    activeOpenTrace = null;
    for (const did of ["case-trace-drawer", "v2-trace-drawer"]) {
      const dEl = document.getElementById(did);
      if (dEl) {
        dEl.hidden = true;
        dEl.dataset.openTrace = "";
        dEl.innerHTML = "";
      }
    }
    return;
  }
  if (!pipeEl || !subBody) return;

  renderAssetLineagePipeline(pipeEl, det);

  const logBtn = document.getElementById("seg-btn-log");
  const plotBtn = document.getElementById("seg-btn-plots");
  if (logBtn) logBtn.innerHTML = `实时日志${det.err_count ? ` <span class="badge-err">${det.err_count}</span>` : ""}`;
  if (plotBtn) plotBtn.textContent = `全部图件${det.plots.length ? ` (${det.plots.length})` : ""}`;

  const subSeg = document.getElementById("sub-seg");
  let activeSubEl: HTMLElement | null = null;
  subSeg?.querySelectorAll<HTMLButtonElement>(".seg-btn").forEach((b) => {
    const isAct = b.dataset.sub === store.subTab;
    b.classList.toggle("active", isAct);
    if (isAct) activeSubEl = b;
  });
  requestAnimationFrame(() => moveSlider(subSeg, activeSubEl));

  const preVer = det.pre_run?.ver || "";
  const hasLogs = det.log_lines.length > 0 || Boolean(det.locked_log);
  const logViewKey = `log:${det.case_id}:${det.log_name || ""}:${det.locked_log?.name || ""}:${det.locked_log?.kb || 0}:${hasLogs ? 1 : 0}:${hasLogs ? "" : preVer}`;
  if (!animateEntrance && !forceRebuild && store.subTab === "log" && subBody.dataset.viewKey === logViewKey) {
    if (!hasLogs && det.pre_run) {
      return;
    }
    const logBox = det.log_lines.length > 0 ? subBody.querySelector<HTMLElement>(".log-box") : null;
    if (logBox) {
      const wasBottom = logBox.scrollHeight - logBox.scrollTop - logBox.clientHeight < 24;
      let anchorLineNo = -1;
      let anchorOffset = 0;
      if (!wasBottom) {
        const boxTop = logBox.getBoundingClientRect().top;
        for (const row of Array.from(logBox.querySelectorAll<HTMLElement>(".log-ln"))) {
          const rTop = row.getBoundingClientRect().top;
          if (rTop >= boxTop - 4) {
            anchorLineNo = Number(row.dataset.line || -1);
            anchorOffset = rTop - boxTop;
            break;
          }
        }
      }
      logBox.innerHTML = det.log_lines.length
        ? det.log_lines
            .map((l: any) => `<div class="log-ln ${l.err ? "log-err" : ""}" data-line="${l.n}"><span class="ln-no">${l.n}</span><span>${esc(l.t)}</span></div>`)
            .join("")
        : `<span class="muted">暂无日志输出</span>`;
      if (wasBottom) logBox.scrollTop = logBox.scrollHeight;
      else if (anchorLineNo >= 0) {
        const target = logBox.querySelector<HTMLElement>(`.log-ln[data-line="${anchorLineNo}"]`);
        if (target) logBox.scrollTop = Math.max(0, target.offsetTop - anchorOffset);
      }
      return;
    }
  }

  const pinSig = store.pinnedPlot?.caseId === det.case_id ? store.pinnedPlot.name : "";
  const pairSig = (det.plot_pairs || []).map((pr: any) => `${pr.fig}:${pr.ref}:${pr.sim}`).join(",");
  const allPlotsSig = det.plots.map((p: any) => `${p.name}:${p.ver ?? `${p.kb}:${p.updated ?? ""}`}`).join(",");
  const viewKey = store.subTab === "log" ? logViewKey : `${store.subTab}:${det.case_id}`;
  const contentHash =
    store.subTab === "plots"
      ? `${viewKey}:${pinSig}:${store.brushedGroup}:${pairSig}:${allPlotsSig}`
      : store.subTab === "overview"
        ? `${viewKey}:${pinSig}:${store.brushedGroup}:${pairSig}:${allPlotsSig}:${det.log_name || ""}:${det.log_lines?.length || 0}:${det.log_lines?.length ? `${det.log_lines[det.log_lines.length - 1].n}:${det.log_lines[det.log_lines.length - 1].t}` : ""}:${det.locked_log?.name || ""}:${det.locked_log?.kb || 0}:${det.locked_log?.updated || ""}:${JSON.stringify({ pp: det.pipeline, al: det.asset_lineage ? { am: det.asset_lineage.active_module, rc: det.asset_lineage.rework_count, hs: det.asset_lineage.has_stale, ls: det.asset_lineage.lineage_source, ms: det.asset_lineage.modules?.map((m: any) => `${m.id}:${m.status}:${m.latest_mtime_ms}`) } : null, tc: det.transparent_cards ? { th: det.transparent_cards.theory?.available, asm: det.transparent_cards.assembly?.available, prb: det.transparent_cards.probes?.available, pp: det.transparent_cards.plot_plan?.available, tp: (det.transparent_cards.theory?.theory_plots || []).map((x: any) => `${x.name}:${x.ver}`) } : null, rm: det.roadmap?.available ? { png: det.roadmap.png, ver: det.roadmap.ver || det.roadmap.ir_hash, tpl: det.roadmap.template || det.roadmap.archetype || "", nodes: det.roadmap.nodes || 0, edges: det.roadmap.edges || 0, be: det.roadmap.back_edges || 0, cr: det.roadmap.crossings || 0, ov: det.roadmap.overlaps || 0, ga: det.roadmap.generated_at || "", items: (det.roadmap.items || []).map((it: any) => `${it.kind}:${it.png}:${it.ver}:${it.crossings ?? 0}:${it.overlaps ?? 0}`) } : "", phy: det.physics, lg: det.live_groups, kv: det.summary_kv, tr: det.timing_rollup })}`
        : "";
  if (!animateEntrance && !forceRebuild && contentHash && subBody.dataset.contentHash === contentHash) {
    return;
  }

  subBody.dataset.viewKey = viewKey;
  subBody.dataset.contentHash = contentHash;
  if (animateEntrance) {
    subBody.classList.remove("fade-in");
    void subBody.offsetWidth;
    subBody.classList.add("fade-in");
  } else {
    subBody.classList.remove("fade-in");
  }

  if (store.subTab === "overview") {
    subBody.innerHTML = renderPhysicsOverview(det);
    document.getElementById("btn-overview-jump-log")?.addEventListener("click", () => {
      store.userPickedSubTab = true;
      store.subTab = "log";
      patchCaseDetail(true);
    });
    subBody.querySelectorAll<HTMLButtonElement>("[data-trace-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tid = btn.dataset.traceId || "";
        const drawer = document.getElementById("case-trace-drawer");
        if (tid && drawer) void loadTraceDetailInto(tid, drawer);
      });
    });
    restoreOpenTraceIfAny("case-trace-drawer");
  } else if (store.subTab === "log") {
    const preRun = det.pre_run;
    const hasPreRun =
      !det.log_lines.length &&
      !det.locked_log &&
      Boolean(preRun && (preRun.verifier_lines?.length || preRun.recent_files?.length));
    if (hasPreRun) {
      const filesHtml = Array.isArray(preRun.recent_files) && preRun.recent_files.length
        ? `<div class="prerun-files">${preRun.recent_files
            .map(
              (f: any) =>
                `<div class="prerun-file"><span class="mono small truncate" title="${esc(f.name)}">${esc(f.name)}</span><span class="mono muted small">${esc(f.kb)}K · ${esc(f.updated)}</span></div>`,
            )
            .join("")}</div>`
        : "";
      const verLinesHtml = Array.isArray(preRun.verifier_lines) && preRun.verifier_lines.length
        ? `<div class="sec-row" style="margin-top:8px">
             <span class="small" style="font-weight:600">sim_verifier 督察日志 (evidence/verifier-audit.md)</span>
             <span class="mono muted small">${esc(preRun.verifier_kb)} KB · ${esc(preRun.verifier_updated)}</span>
           </div>
           <div class="prerun-box mono">${preRun.verifier_lines
             .map((ln: string) => `<div class="prerun-ln">${esc(ln)}</div>`)
             .join("")}</div>`
        : `<div class="small muted" style="margin-top:8px">尚无 verifier-audit.md，待督察或求解开始后自动显示。</div>`;
      const casesRes = getResourceData(store.cases);
      const curCase = Array.isArray(casesRes?.cases) ? casesRes.cases.find((c: any) => c.case_id === det.case_id) : null;
      const isClosedOrV2 = curCase?.stage === "closed" || Boolean(det.pipeline?.closeout) || Boolean(det.pipeline?.summary && Array.isArray(casesRes?.v2_jobs) && casesRes.v2_jobs.length > 0);
      const preRunMsg = isClosedOrV2
        ? `该算例已由 <code>geolab_v2</code> 闭环执行（本地无旧版 <code>.log</code>），以下展示最新落盘产物与 <code>sim_verifier</code> 督察实况`
        : `求解器尚未产出 <code>.log</code>，以下展示算例目录最新落盘产物与 <code>sim_verifier</code> 督察实况（开跑后自动切换实时求解日志）`;
      subBody.innerHTML = `
        <div class="prerun-wrap">
          <div class="prerun-banner small">
            <span class="dot ${isClosedOrV2 ? "ok" : "warn"} sm"></span>
            <span>${preRunMsg}</span>
          </div>
          ${filesHtml}
          ${verLinesHtml}
        </div>`;
    } else {
      const ctxBtn =
        store.canContext && det.log_lines.length
          ? `<button type="button" class="btn-action" id="btn-attach-log" title="把这段日志附加到下一条对话让 AI 诊断">↗ 交给对话分析</button>`
          : "";
      const v2LogPill = det.log_source === "v2_job" ? `<span class="pill p-accent">geolab_v2 作业日志</span>` : "";
      const lockedBanner = det.locked_log
        ? `<div class="locked-log-banner mono small">
            <span class="dot live pulse sm"></span>
            <span>主日志 <strong>${esc(det.locked_log.name)}</strong> (${esc(det.locked_log.kb)} KB · ${esc(det.locked_log.updated)}) 正被求解器独占写入${det.log_name ? `，已自动回退显示 ${esc(det.log_name)}` : ""}</span>
          </div>`
        : "";
      subBody.innerHTML = `
        ${lockedBanner}
        <div class="sec-row">
          <span class="inline-pills" style="min-width:0">
            ${v2LogPill}
            <span class="mono muted small truncate" title="${esc(det.log_name)}">${esc(det.log_name || (det.locked_log ? `${det.locked_log.name}（独占写入中）` : "暂无日志文件"))}</span>
          </span>
          ${ctxBtn}
        </div>
        <div class="log-box mono">${
          det.log_lines.length
            ? det.log_lines
                .map((l: any) => `<div class="log-ln ${l.err ? "log-err" : ""}" data-line="${l.n}"><span class="ln-no">${l.n}</span><span>${esc(l.t)}</span></div>`)
                .join("")
            : `<span class="muted">${det.locked_log ? "主日志正被 Windows 求解器独占写入，释放后自动展示完整输出" : "暂无日志输出"}</span>`
        }</div>`;
      document.getElementById("btn-attach-log")?.addEventListener("click", () => {
        const d = getResourceData(store.cases)?.detail;
        if (!d) return;
        const excerpt = (d.log_lines || []).map((l: any) => `${l.n}: ${l.t}`).join("\n");
        void attachContext(
          `[Itasca 驾驶舱日志诊断]\n算例: ${d.case_id}\n日志: ${d.log_name} (异常行: ${d.err_count})\n\`\`\`text\n${excerpt}\n\`\`\``,
          `${d.case_id.split("_")[0]} 日志`,
        );
      });
    }
  } else {
    const pinBar =
      store.pinnedPlot && store.pinnedPlot.caseId === det.case_id
        ? `<div class="sec-row" style="margin-bottom:4px">
             <span class="small">已钉选左图 A：<strong class="mono">${esc(store.pinnedPlot.name)}</strong>（点任意图的「对比A」同屏对标）</span>
             <button type="button" class="btn-ghost-xs" id="btn-clear-pin">取消钉选 ×</button>
           </div>`
        : det.plots.length
          ? `<div class="small muted" style="margin-bottom:4px">点图全屏放大 · 点「钉选A」后再点任一图「对比A」即可同屏卷帘对比</div>`
          : "";
    const matchedAllCount = store.brushedGroup
      ? det.plots.filter((p: any) => plotMatchesBrushedGroup(p.name, store.brushedGroup)).length
      : 0;
    const orderedPlots = store.brushedGroup
      ? [...det.plots].sort((a: any, b: any) => Number(plotMatchesBrushedGroup(b.name, store.brushedGroup)) - Number(plotMatchesBrushedGroup(a.name, store.brushedGroup)))
      : det.plots;
    const brushBar = store.brushedGroup
      ? `<div class="brush-banner">
           <span>已按工况筛选：<strong>${esc(store.brushedGroup)}</strong>（${matchedAllCount > 0 ? `匹配 ${matchedAllCount}/${det.plots.length} 张已前置高亮` : "当前无命名匹配，保持全量展示"}）</span>
           <button type="button" class="btn-ghost-xs" data-clear-brush="1">清除筛选 (Esc) ×</button>
         </div>`
      : "";
    subBody.innerHTML = `
      ${brushBar}
      ${renderPairsStrip(det)}
      ${pinBar}
      ${
        orderedPlots.length
          ? `<div class="plot-grid">${orderedPlots.map((p: any) => renderPlotButton(det.case_id, p, false)).join("")}</div>`
          : `<div class="empty-soft">该算例 outputs/plots/ 暂无成图</div>`
      }`;
    document.getElementById("btn-clear-pin")?.addEventListener("click", () => {
      const pane = document.getElementById("pane-cases");
      const prevScroll = pane?.scrollTop ?? 0;
      store.pinnedPlot = null;
      patchCaseDetail(false, true);
      if (pane) pane.scrollTop = prevScroll;
    });
  }

  // Bind Brushing & Linking handlers across Calibration, Cracks, and Energy cards (preserve scrollTop!)
  const toggleBrush = (g: string) => {
    const pane = document.getElementById("pane-cases");
    const prevScroll = pane?.scrollTop ?? 0;
    store.brushedGroup = store.brushedGroup === g ? "" : g;
    patchCaseDetail(false, true);
    if (pane) pane.scrollTop = prevScroll;
  };
  subBody.querySelectorAll<HTMLElement>("[data-brush-group]").forEach((el) => {
    el.addEventListener("click", () => toggleBrush(el.dataset.brushGroup || ""));
  });
  subBody.querySelectorAll<HTMLButtonElement>("[data-brush-btn]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleBrush(btn.dataset.brushBtn || "");
    });
  });
  subBody.querySelectorAll<HTMLElement>("[data-clear-brush]").forEach((el) => {
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleBrush("");
    });
  });
  document.getElementById("btn-clear-pin-overview")?.addEventListener("click", () => {
    const pane = document.getElementById("pane-cases");
    const prevScroll = pane?.scrollTop ?? 0;
    store.pinnedPlot = null;
    patchCaseDetail(false, true);
    if (pane) pane.scrollTop = prevScroll;
  });

  // Bind Auto-Paired Paper Reference ↔ Sim Plot buttons
  subBody.querySelectorAll<HTMLButtonElement>("[data-pair-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const pr = det.plot_pairs?.[Number(btn.dataset.pairIdx)];
      if (!pr) return;
      const metaA = det.plots.find((p: any) => p.name === pr.ref) || { name: pr.ref, role: "ref" };
      const metaB = det.plots.find((p: any) => p.name === pr.sim) || { name: pr.sim, role: "sim" };
      void openCompareViewer(
        det.case_id,
        metaA,
        metaB,
        det.plots,
        btn,
        `${pr.fig} 论文原图 vs 实测`,
        () => patchCaseDetail(false, true),
        det.plot_pairs || [],
      );
    });
  });

  // Bind Pin / Compare-with-A buttons
  subBody.querySelectorAll<HTMLButtonElement>(".plot-pin-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const act = btn.dataset.pinAct;
      const fname = btn.dataset.plot || "";
      const ver = btn.dataset.ver || "";
      const meta = det.plots.find((p: any) => p.name === fname) || { name: fname };
      if (act === "unpin") {
        const pane = document.getElementById("pane-cases");
        const prevScroll = pane?.scrollTop ?? 0;
        store.pinnedPlot = null;
        patchCaseDetail(false, true);
        if (pane) pane.scrollTop = prevScroll;
      } else if (act === "pin") {
        const pane = document.getElementById("pane-cases");
        const prevScroll = pane?.scrollTop ?? 0;
        store.pinnedPlot = { caseId: det.case_id, name: fname, ver, role: meta.role };
        showToast(`已钉选左图 A：${fname}，再点其他图「对比A」同屏对比`);
        patchCaseDetail(false, true);
        if (pane) pane.scrollTop = prevScroll;
      } else if (act === "compare" && store.pinnedPlot) {
        const metaA = det.plots.find((p: any) => p.name === store.pinnedPlot!.name) || { name: store.pinnedPlot.name };
        void openCompareViewer(
          det.case_id,
          metaA,
          meta,
          det.plots,
          btn,
          "同屏 A/B 对比",
          () => patchCaseDetail(false, true),
          det.plot_pairs || [],
        );
      }
    });
  });

  // Bind Plot Preview / Thumbnail Retry buttons
  subBody.querySelectorAll<HTMLButtonElement>(".plot-card").forEach((card) => {
    card.addEventListener("click", () => {
      const fname = card.dataset.plot || "";
      const ver = card.dataset.ver || "";
      const cid = getResourceData(store.cases)?.detail?.case_id || "";
      if (!fname || !cid) return;
      const thumbSlot = card.querySelector<HTMLElement>(".plot-thumb");
      const thumbKey = plotCacheKey(cid, fname, THUMB_WIDTH, ver);
      if (plotFailed.has(thumbKey) && thumbSlot) {
        plotFailed.delete(thumbKey);
        const roleTag = thumbSlot.querySelector(".plot-role-tag");
        thumbSlot.innerHTML = `<div class="skel skel-fill"></div>`;
        if (roleTag) thumbSlot.appendChild(roleTag);
        enqueueThumb(cid, fname, ver);
        return;
      }
      const idx = Math.max(0, det.plots.findIndex((p: any) => p.name === fname));
      void openSingleViewer(cid, det.plots, idx, card, () => patchCaseDetail(false, true), det.plot_pairs || []);
    });
  });

  // Bind Roadmap preview click / retry (supports multiple FLOW-01/02 + adaptive diagrams with Prev/Next)
  subBody.querySelectorAll<HTMLButtonElement>(".roadmap-thumb-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const fname = btn.dataset.roadmapPlot || "";
      const ver = btn.dataset.ver || "";
      const srcKind: "case" | "roadmap" = btn.dataset.source === "roadmap" ? "roadmap" : "case";
      const curDet = getResourceData(store.cases)?.detail;
      const cid = curDet?.case_id || "";
      if (!fname || !cid) return;
      const thumbSlot = btn.querySelector<HTMLElement>(".plot-thumb");
      const thumbKey = plotCacheKey(cid, fname, THUMB_WIDTH, ver, srcKind);
      if (plotFailed.has(thumbKey) && thumbSlot) {
        plotFailed.delete(thumbKey);
        thumbSlot.innerHTML = `<div class="skel skel-fill"></div>`;
        enqueueThumb(cid, fname, ver, srcKind);
        return;
      }
      const rmObj = curDet?.roadmap;
      const rmItems: any[] = Array.isArray(rmObj?.items) && rmObj.items.length > 0
        ? rmObj.items
        : [{ name: fname, png: fname, ver, source: srcKind }];
      const plotList = rmItems.map((it) => ({
        name: String(it.png || it.name || fname),
        ver: String(it.ver || rmObj?.ir_hash || ""),
        source: (it.source === "roadmap" ? "roadmap" : "case") as "case" | "roadmap",
        kb: it.kb,
        updated: it.updated,
      }));
      const clickedIdx = Math.max(0, Number(btn.dataset.rmIdx || 0));
      void openSingleViewer(cid, plotList, Math.min(clickedIdx, plotList.length - 1), btn, undefined, []);
    });
  });

  // Bind M2 Theory plots preview click / retry (source="theory")
  subBody.querySelectorAll<HTMLButtonElement>(".theory-thumb-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const fname = btn.dataset.theoryPlot || "";
      const ver = btn.dataset.ver || "";
      const curDet = getResourceData(store.cases)?.detail;
      const cid = curDet?.case_id || "";
      if (!fname || !cid) return;
      const thumbSlot = btn.querySelector<HTMLElement>(".plot-thumb");
      const thumbKey = plotCacheKey(cid, fname, THUMB_WIDTH, ver, "theory");
      if (plotFailed.has(thumbKey) && thumbSlot) {
        plotFailed.delete(thumbKey);
        thumbSlot.innerHTML = `<div class="skel skel-fill"></div>`;
        enqueueThumb(cid, fname, ver, "theory");
        return;
      }
      const thPlots: any[] = Array.isArray(curDet?.transparent_cards?.theory?.theory_plots)
        ? curDet.transparent_cards.theory.theory_plots
        : [{ name: fname, ver, source: "theory" }];
      const plotList = thPlots.map((it) => ({
        name: String(it.name || fname),
        ver: String(it.ver || ""),
        source: "theory" as const,
        kb: it.kb,
      }));
      const clickedIdx = Math.max(0, Number(btn.dataset.thIdx || 0));
      void openSingleViewer(cid, plotList, Math.min(clickedIdx, plotList.length - 1), btn, undefined, []);
    });
  });

  if (store.subTab === "overview" || store.subTab === "plots") {
    observeVisibleThumbs(subBody);
  }
}

let onCasesViewStateChange: (() => void) | null = null;
export function bindCasesViewStateChange(cb: () => void) {
  onCasesViewStateChange = cb;
}

export function clearCasesBrush(): boolean {
  if (!store.brushedGroup) return false;
  const pane = document.getElementById("pane-cases");
  const prevScroll = pane?.scrollTop ?? 0;
  store.brushedGroup = "";
  patchCaseDetail(false, true);
  if (pane) pane.scrollTop = prevScroll;
  return true;
}

export function stepCaseSelection(delta: -1 | 1): boolean {
  const cases: any[] = getResourceData(store.cases)?.cases || [];
  if (cases.length < 2) return false;
  const curIdx = cases.findIndex((c) => c.case_id === store.selectedCase);
  const nextIdx = curIdx < 0 ? 0 : (curIdx + delta + cases.length) % cases.length;
  const target = cases[nextIdx];
  if (!target?.case_id || target.case_id === store.selectedCase) return false;
  store.userPickedSubTab = false;
  if (store.casesInFlight) store.caseReqSeq++;
  void fetchCases(target.case_id, false);
  return true;
}

export function openCasePlotByName(plotName: string): boolean {
  const det = getResourceData(store.cases)?.detail;
  const plots: any[] = det?.plots || [];
  if (!det?.case_id || !plots.length) return false;
  const idx = plots.findIndex((p) => p.name === plotName);
  if (idx < 0) return false;
  void openSingleViewer(
    det.case_id,
    plots,
    idx,
    null,
    () => patchCaseDetail(false, true),
    det.plot_pairs || [],
  );
  return true;
}

export function onCasesTabActivated() {
  const data = getResourceData(store.cases);
  if (!data) {
    patchCasesView(false);
    if (!store.casesInFlight) void fetchCases(undefined, false);
    return;
  }
  patchCasesView(false);
  requestAnimationFrame(() => {
    const subSeg = document.getElementById("sub-seg");
    moveSlider(subSeg, subSeg?.querySelector<HTMLElement>(".seg-btn.active") || null);
  });
  const subBody = document.getElementById("case-sub-body");
  if (subBody && (store.subTab === "overview" || store.subTab === "plots")) {
    observeVisibleThumbs(subBody);
  }
}

export async function fetchCases(caseId?: string, silent = false) {
  const explicit = caseId !== undefined;
  const wanted = explicit ? caseId : store.selectedCase;
  if (store.casesInFlight) {
    // Explicit user case switch always takes precedence over background/manual refresh
    if (!explicit && store.queuedCase?.explicit) return;
    if (silent && store.queuedCase && !store.queuedCase.silent) return;
    store.queuedCase = {
      caseId: explicit ? wanted : "",
      silent: explicit ? silent : silent && (store.queuedCase?.silent ?? true),
      explicit,
    };
    return;
  }
  store.casesInFlight = true;
  setCasesFetchPriority(true);
  const seq = ++store.caseReqSeq;
  const isCaseSwitch = Boolean(caseId && caseId !== store.selectedCase);
  if (isCaseSwitch) {
    resetThumbQueueForCaseSwitch();
  }
  store.cases = toLoading(store.cases);
  if (!getResourceData(store.cases) && store.tab === "cases") {
    patchCasesView(false);
  }
  try {
    const data = await callCockpitTool("cockpit_list_cases", wanted ? { case_id: wanted } : {});
    if (seq !== store.caseReqSeq) return;
    if (data?.ok) {
      const prevSelected = store.selectedCase;
      const prevDetailCase = String(getResourceData(store.cases)?.detail?.case_id || "");
      store.cases = toReady(data);
      store.selectedCase = data.selected || wanted || "";
      if (store.selectedCase !== prevSelected || (prevDetailCase && prevDetailCase !== store.selectedCase)) {
        store.brushedGroup = "";
        activeOpenTrace = null;
        selectedLineageMod = "";
        if (store.pinnedPlot && store.pinnedPlot.caseId !== store.selectedCase) store.pinnedPlot = null;
      }
      if (!store.userPickedSubTab) {
        const det = data.detail;
        // Prefer human-readable live progress board on overview whenever live_groups are present
        if (det && !det.pipeline?.summary && det.pipeline?.logs && !(det.live_groups?.length > 0)) store.subTab = "log";
        else store.subTab = "overview";
      }
      patchCasesView(!silent || isCaseSwitch);
      onCasesViewStateChange?.();
    } else {
      const msg = data?.error || "算例读取失败";
      store.cases = toError(store.cases, msg);
      patchCasesView(false);
      if (!silent) showToast(msg);
    }
  } catch (e: any) {
    if (seq !== store.caseReqSeq) return;
    const msg = e?.message || "算例探针失败";
    store.cases = toError(store.cases, msg);
    patchCasesView(false);
    if (!silent) showToast(msg);
  } finally {
    store.casesInFlight = false;
    setCasesFetchPriority(false);
    const next = store.queuedCase;
    store.queuedCase = null;
    if (next) void fetchCases(next.explicit ? next.caseId : undefined, next.silent);
  }
}
