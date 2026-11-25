export const MODULE_ORDER = [
  "prompt",
  "theory",
  "code",
  "monitor",
  "plot",
  "history",
  "post_processing",
];

export const MODULE_LABELS = {
  prompt: "指令",
  theory: "理论",
  code: "脚本",
  monitor: "监控",
  plot: "成图",
  history: "经验",
  post_processing: "收口",
};

export const MODULE_CODES = {
  prompt: "M1",
  theory: "M2",
  code: "M3",
  monitor: "M4",
  plot: "M5",
  history: "M6",
  post_processing: "M7",
};

const MTIME_TOLERANCE_MS = 2000;
const HELPER_PY_RE = /(?:render|plot|eval|post|summary|closeout)/i;
const SCRIPT_EXT_RE = /\.(py|p3dat|f3dat|p2dat|3ddat|udat|dat|fis)$/i;

export function normalizeStageId(raw) {
  if (!raw) return "";
  const s = String(raw).trim();
  if (!s) return "";
  const low = s.toLowerCase();
  if (MODULE_ORDER.includes(low)) return low;
  const map = {
    m1: "prompt",
    prompts: "prompt",
    m2: "theory",
    m3: "code",
    verify: "code",
    m4: "monitor",
    solve: "monitor",
    d1: "monitor",
    m5: "plot",
    render: "plot",
    m6: "history",
    rsi: "history",
    m7: "post_processing",
    "post-processing": "post_processing",
    closeout: "post_processing",
  };
  return map[low] || "";
}

export function classifyCaseArtifact(relPath, { hasModuleSpanTimes = false } = {}) {
  const rel = String(relPath || "").replace(/\\/g, "/").trim();
  if (!rel) return null;
  const low = rel.toLowerCase();
  const base = low.split("/").pop() || "";
  const inRoot = !low.includes("/");

  // Ignore backup / temporary / archival sidecars and methodology flow/roadmap schematics
  if (low.includes("/_backup") || base.startsWith(".") || base.endsWith(".tmp")) return null;
  if (base === "ro-crate-metadata.json" || base === "metrics_lock.json") return null;
  if (base.includes("flow") || base.includes("roadmap")) return null;

  // M1. Prompt / kickoff docs
  if (low.startsWith("evidence/") && (base.includes("prompt") || base.includes("kickoff"))) {
    return "prompt";
  }

  // M2. Theory & paper extraction specs
  if (
    base === "paper_extraction.json" ||
    base.includes("paper_extract") ||
    (low.startsWith("evidence/") && base.includes("theory"))
  ) {
    return "theory";
  }

  // M5. Plot artifacts & render scripts (excluding ref_* paper figures and flow schematics)
  if (
    base === "render-review.json" ||
    ((low.startsWith("scripts/") || inRoot) && (base.includes("render") || base.includes("plot")) && base.endsWith(".py")) ||
    ((low.startsWith("outputs/plots/") || low.startsWith("outputs/plots_")) &&
      !base.startsWith("ref_") &&
      /\.(png|jpg|jpeg|p3prj|f3prj|p2prj|3dprj|svg)$/i.test(base))
  ) {
    return "plot";
  }

  // M7. Post-processing, evaluation, verification & closeout
  if (
    base === "results_summary.json" ||
    base === "verifier-audit.md" ||
    base === "autoloop-closeout.json" ||
    /^checkpoint.*summary\.json$/i.test(base) ||
    ((low.startsWith("scripts/") || inRoot) && (base.includes("eval") || base.includes("post") || base.includes("summary") || base.includes("closeout")) && base.endsWith(".py"))
  ) {
    return "post_processing";
  }

  // M6. History: RSI failure clusters, fuse ledger & experience evolution
  if (
    base === "fuse_ledger.tsv" ||
    (low.startsWith("evidence/") &&
      (base.includes("failure") || base.includes("experience") || base.includes("rsi") || base.includes("evolution")))
  ) {
    return "history";
  }

  // M4. Monitor: job manifests, logs, sim histories/endstate/sav outputs, and timing-ledger (only if span times absent)
  if (
    (!hasModuleSpanTimes && base === "timing-ledger.jsonl") ||
    base === "v2_manifest.json" ||
    /^itasca-job-[^/]+\/progress\.json$/i.test(low) ||
    low.endsWith(".log") ||
    low.startsWith("outputs/sim/histories/") ||
    low.startsWith("outputs/sim/gui_tables/") ||
    (low.startsWith("outputs/sim/") &&
      (base.includes("stress") ||
        base.includes("energy") ||
        base.includes("profile") ||
        base.includes("section") ||
        base.startsWith("endstate_") ||
        base.startsWith("metrics_") ||
        /\.(sav|csv|tab|his)$/i.test(base)))
  ) {
    return "monitor";
  }

  // M3. Solver scripts (scripts/ or case root, excluding helper scripts handled above)
  if ((low.startsWith("scripts/") || inRoot) && SCRIPT_EXT_RE.test(base)) {
    return "code";
  }

  return null;
}

export function isHelperScriptArtifact(relPath) {
  const low = String(relPath || "").replace(/\\/g, "/").trim().toLowerCase();
  const base = low.split("/").pop() || "";
  const inRootOrScripts = low.startsWith("scripts/") || !low.includes("/");
  return inRootOrScripts && base.endsWith(".py") && HELPER_PY_RE.test(base);
}

function fmtShortTime(ms) {
  if (!ms || !Number.isFinite(ms)) return "";
  const d = new Date(ms);
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function computeAssetLineage({
  caseId = "",
  facts = {},
  localAgentContext = null,
  events = [],
  clockOffsetMs = null,
}) {
  const files = Array.isArray(facts?.files) ? facts.files : [];
  const rawSpanTimes = facts?.module_span_mtime_ms && typeof facts.module_span_mtime_ms === "object"
    ? facts.module_span_mtime_ms
    : {};
  const hasModuleSpanTimes = Object.values(rawSpanTimes).some((v) => Number(v) > 0);

  const buckets = new Map(
    MODULE_ORDER.map((id, idx) => [
      id,
      {
        id,
        geolab_module: MODULE_CODES[id],
        idx,
        label: MODULE_LABELS[id],
        artifacts: [],
        latest_mtime_ms: 0,
        artifact_count: 0,
      },
    ]),
  );

  for (const f of files) {
    const modId = classifyCaseArtifact(f?.path, { hasModuleSpanTimes });
    if (!modId) continue;
    const b = buckets.get(modId);
    const mt = Number(f.mtime_ms || 0);
    const isHelper = (modId === "plot" || modId === "post_processing") && isHelperScriptArtifact(f?.path);
    if (!isHelper) {
      b.artifact_count += 1;
      if (mt > b.latest_mtime_ms) b.latest_mtime_ms = mt;
    }
    b.artifacts.push({
      path: String(f.path),
      mtime_ms: mt,
      kb: Number(f.kb || 0),
    });
  }

  for (const [k, v] of Object.entries(rawSpanTimes)) {
    const sid = normalizeStageId(k);
    const mt = Number(v || 0);
    if (!sid || !Number.isFinite(mt) || mt <= 0) continue;
    const b = buckets.get(sid);
    if (mt > b.latest_mtime_ms) b.latest_mtime_ms = mt;
    if (b.artifact_count === 0) b.artifact_count = 1;
  }

  const rsiEvents = Array.isArray(facts?.rsi_case_events) ? facts.rsi_case_events : [];
  if (rsiEvents.length > 0) {
    const hb = buckets.get("history");
    for (const re of rsiEvents) {
      const mt = Number(re?.at_ms || 0);
      hb.artifact_count += 1;
      if (mt > hb.latest_mtime_ms) hb.latest_mtime_ms = mt;
      hb.artifacts.push({
        path: String(re?.summary || re?.kind || "rsi_event"),
        mtime_ms: mt,
        kb: 0,
      });
    }
  }

  for (const b of buckets.values()) {
    b.artifacts.sort((a, b2) => b2.mtime_ms - a.mtime_ms);
    b.artifacts = b.artifacts.slice(0, 5);
  }

  // Prompt synthetic signal from local Antigravity DB (calibrated by Mac<->Win clockOffsetMs if available)
  const promptBucket = buckets.get("prompt");
  const rawPromptTs = Number(localAgentContext?.prompt_ts_ms || 0);
  const offMs = clockOffsetMs !== null && clockOffsetMs !== undefined && Number.isFinite(Number(clockOffsetMs))
    ? Number(clockOffsetMs)
    : 0;
  const promptTs = rawPromptTs > 0 ? Math.round(rawPromptTs + offMs) : 0;
  if (promptTs > promptBucket.latest_mtime_ms) {
    promptBucket.latest_mtime_ms = promptTs;
  }

  const runningJobs = Number(facts?.running_jobs || 0);
  const failedJobs = facts?.unrecovered_failed_jobs !== undefined
    ? Number(facts.unrecovered_failed_jobs || 0)
    : Number(facts?.failed_jobs || 0);
  const isLocked = Boolean(facts?.is_locked);
  const verifierBlockingFail = Boolean(facts?.verifier_blocking_fail);

  const hasAnyDownstream = MODULE_ORDER.slice(1).some((id) => buckets.get(id).artifact_count > 0 || (id === "monitor" && (runningJobs > 0 || isLocked)));

  // Detect rework edges and stale downstream modules via causal ordering + mtime partial order
  const staleByMap = new Map(); // modId -> { by, reason }
  const reworkTargets = new Map(); // modId -> { from, reason, at_ms }
  const reworkEdges = [];
  const seenEdgeKey = new Set();

  const addEdge = (fromId, toId, reason, atMs) => {
    const k = `${fromId}->${toId}`;
    if (!seenEdgeKey.has(k)) {
      seenEdgeKey.add(k);
      reworkEdges.push({ from: fromId, to: toId, reason, at_ms: atMs });
    }
    const prev = reworkTargets.get(toId);
    if (!prev || atMs >= prev.at_ms) {
      reworkTargets.set(toId, { from: fromId, reason, at_ms: atMs });
    }
  };

  for (const ev of Array.isArray(events) ? events : []) {
    const fromId = normalizeStageId(ev?.from);
    const toId = normalizeStageId(ev?.to);
    const fIdx = MODULE_ORDER.indexOf(fromId);
    const tIdx = MODULE_ORDER.indexOf(toId);
    if (fIdx > tIdx && tIdx >= 0) {
      const evAtMs = Number(ev?.at_ms || Date.now());
      const reason = String(ev?.reason || "事件触发返工");
      addEdge(fromId, toId, reason, evAtMs);
      for (let d = tIdx + 1; d < MODULE_ORDER.length; d++) {
        const dId = MODULE_ORDER[d];
        const dB = buckets.get(dId);
        if (dB.artifact_count > 0 && (dB.latest_mtime_ms <= 0 || dB.latest_mtime_ms <= evAtMs + MTIME_TOLERANCE_MS)) {
          if (!staleByMap.has(dId)) {
            staleByMap.set(dId, {
              by: toId,
              reason: `上游「${MODULE_CODES[toId]} ${MODULE_LABELS[toId]}」触发事件返工 (${reason})`,
            });
          }
        }
      }
    }
  }

  // Check upstream -> downstream mtime inversion (skip synthetic prompt unless real prompt artifacts exist;
  // M6 history is an async RSI/experience sidecar ledger, not a downstream derived output of M5 plot)
  for (let u = 1; u < MODULE_ORDER.length; u++) {
    const uId = MODULE_ORDER[u];
    if (uId === "history") continue;
    const uB = buckets.get(uId);
    if (uB.latest_mtime_ms <= 0) continue;

    let invalidatedAnyDownstream = false;
    let bestSourceDownstream = "";
    let bestSourceScore = -1;
    for (let d = u + 1; d < MODULE_ORDER.length; d++) {
      const dId = MODULE_ORDER[d];
      if (dId === "history" && uId === "plot") continue;
      const dB = buckets.get(dId);
      if (dB.latest_mtime_ms <= 0) continue;
      if (uB.latest_mtime_ms > dB.latest_mtime_ms + MTIME_TOLERANCE_MS) {
        invalidatedAnyDownstream = true;
        const score = dB.latest_mtime_ms * 10 + d;
        if (score > bestSourceScore) {
          bestSourceScore = score;
          bestSourceDownstream = dId;
        }
        if (!staleByMap.has(dId)) {
          staleByMap.set(dId, {
            by: uId,
            reason: `上游「${MODULE_CODES[uId]} ${MODULE_LABELS[uId]}」于 ${fmtShortTime(uB.latest_mtime_ms)} 更新，晚于本模块产物 (${fmtShortTime(dB.latest_mtime_ms)})`,
          });
        }
      }
    }
    if (invalidatedAnyDownstream && !staleByMap.has(uId)) {
      const fromId = bestSourceDownstream || MODULE_ORDER[Math.min(u + 1, MODULE_ORDER.length - 1)];
      addEdge(
        fromId,
        uId,
        `${MODULE_CODES[fromId]} ${MODULE_LABELS[fromId]}已有旧产物 (${fmtShortTime(buckets.get(fromId).latest_mtime_ms)})，回退更新「${MODULE_CODES[uId]} ${MODULE_LABELS[uId]}」`,
        uB.latest_mtime_ms,
      );
    }
  }

  // Also detect blocking fail inside post_processing (verifier-audit BLOCKING FAIL)
  if (verifierBlockingFail && !staleByMap.has("post_processing")) {
    addEdge("post_processing", "code", "verifier-audit.md 最新终审存在 BLOCKING FAIL", buckets.get("post_processing").latest_mtime_ms || Date.now());
  }

  const agentState = String(localAgentContext?.state || "idle");
  const inferredMod = normalizeStageId(localAgentContext?.inferred_module) || "";
  const monitorActive = runningJobs > 0 || isLocked;

  const modules = MODULE_ORDER.map((id) => {
    const b = buckets.get(id);
    const staleInfo = staleByMap.get(id) || null;
    const reworkInfo = reworkTargets.get(id) || null;
    let status = "idle";
    let note = "";

    if (id === "prompt") {
      if (!hasAnyDownstream && (promptTs > 0 || b.artifact_count > 0)) {
        status = "active";
        note = "指令已下达，等待理论/脚本落盘";
      } else if (hasAnyDownstream || promptTs > 0 || b.artifact_count > 0) {
        status = "done";
      }
    } else if (staleInfo) {
      status = "stale";
      note = staleInfo.reason;
    } else if (id === "monitor" && monitorActive) {
      status = "active";
      note = runningJobs > 0 ? `${runningJobs} 个求解作业运行中` : "L1 写入锁持有中";
    } else if (agentState === "running" && inferredMod === id) {
      status = "active";
      note = localAgentContext?.focus || "代理正在处理当前模块";
    } else if (reworkInfo) {
      status = "rework";
      note = reworkInfo.reason;
    } else if (id === "post_processing" && verifierBlockingFail) {
      status = "rework";
      note = "verifier-audit.md 最新终审存在 BLOCKING FAIL";
    } else if (b.artifact_count > 0) {
      status = "done";
    }

    const isRework = Boolean(reworkInfo) || (status === "rework");
    const isAgentBound = status === "active" || (inferredMod === id && agentState === "running");

    return {
      id,
      geolab_module: MODULE_CODES[id],
      label: b.label,
      status,
      is_rework: isRework,
      latest_mtime_ms: b.latest_mtime_ms,
      updated_hms: fmtShortTime(b.latest_mtime_ms),
      artifact_count: b.artifact_count,
      artifacts: b.artifacts,
      stale_by: staleInfo?.by || "",
      stale_reason: staleInfo?.reason || "",
      note,
      agent_role: isAgentBound ? String(localAgentContext?.role || "") : "",
      agent_model: isAgentBound ? String(localAgentContext?.current_model || "") : "",
      agent_effort: isAgentBound ? String(localAgentContext?.current_effort || "") : "",
    };
  });

  // Determine active_module
  const activeModNode =
    [...modules].reverse().find((m) => m.status === "active") ||
    [...modules].reverse().find((m) => m.status === "rework") ||
    [...modules].reverse().find((m) => m.status === "done") ||
    modules[0];

  const activeAgent = localAgentContext
    ? {
        role: String(localAgentContext.role || "主代理"),
        state: agentState,
        model: String(localAgentContext.current_model || ""),
        effort: String(localAgentContext.current_effort || ""),
        model_label: String(localAgentContext.current_model_label || ""),
        inferred_module: inferredMod || activeModNode?.id || "prompt",
      }
    : null;

  // Rework count: edges + unrecovered failed solver runs
  const reworkCount = Math.max(
    reworkEdges.length,
    failedJobs > 0 && (buckets.get("code").artifact_count > 1 || reworkEdges.length > 0)
      ? reworkEdges.length + (reworkEdges.length === 0 ? 1 : 0)
      : reworkEdges.length,
  );

  // Two canonical closed loops: D1->M6->M3 (RSI feedback) and M7->M2 (Paper<->Theory writeback)
  const d1ToM3Rework = reworkEdges.some((e) => (e.from === "monitor" || e.from === "history") && e.to === "code");
  const m6Count = buckets.get("history").artifact_count;
  const rsiLoopStatus = d1ToM3Rework
    ? "active"
    : m6Count > 0 || rsiEvents.length > 0
      ? "done"
      : "idle";
  const m7ToM2Edge = reworkEdges.some((e) => e.from === "post_processing" && e.to === "theory");
  const writebackDetected = Boolean(facts?.writeback_detected);
  const m7LoopStatus = m7ToM2Edge
    ? "active"
    : writebackDetected
      ? "done"
      : "idle";

  const closedLoops = [
    {
      id: "D1->M6->M3",
      label: "RSI 失败聚类反哺",
      status: rsiLoopStatus,
      count: rsiEvents.length || m6Count,
      detail: d1ToM3Rework ? "正在反哺脚本修正" : m6Count > 0 ? `已记录 ${m6Count} 项经验/熔断` : "暂无触发",
    },
    {
      id: "M7->M2",
      label: "论文↔Theory 回写",
      status: m7LoopStatus,
      count: writebackDetected || m7ToM2Edge ? 1 : 0,
      detail: m7ToM2Edge ? "触发 M2 理论修正" : writebackDetected ? "已回写结案指标" : "待结案回写",
    },
  ];

  return {
    case_id: String(caseId || ""),
    active_module: activeModNode?.id || "prompt",
    active_module_label: activeModNode ? `${activeModNode.geolab_module} ${activeModNode.label}` : "M1 指令",
    active_agent: activeAgent,
    rework_count: reworkCount,
    has_stale: staleByMap.size > 0,
    files_truncated: Boolean(facts?.files_truncated),
    rework_edges: reworkEdges,
    closed_loops: closedLoops,
    modules,
  };
}
