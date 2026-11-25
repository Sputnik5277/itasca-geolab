export const MODULE_ORDER = [
  "prompt",
  "theory",
  "code",
  "monitor",
  "history",
  "post_processing",
  "plot",
];

export const MODULE_LABELS = {
  prompt: "指令",
  theory: "理论",
  code: "脚本",
  monitor: "监控",
  history: "时程",
  post_processing: "后处理",
  plot: "成图",
};

const MTIME_TOLERANCE_MS = 2000;

export function classifyCaseArtifact(relPath) {
  const rel = String(relPath || "").replace(/\\/g, "/").trim();
  if (!rel) return null;
  const low = rel.toLowerCase();
  const base = low.split("/").pop() || "";

  // Ignore backup / temporary / archival sidecars and methodology flow/roadmap schematics
  if (low.includes("/_backup") || base.startsWith(".") || base.endsWith(".tmp")) return null;
  if (base === "ro-crate-metadata.json" || base === "metrics_lock.json") return null;
  if (base.includes("flow") || base.includes("roadmap")) return null;

  // 1. Prompt / kickoff docs
  if (low.startsWith("evidence/") && (base.includes("prompt") || base.includes("kickoff"))) {
    return "prompt";
  }

  // 2. Theory & paper extraction specs
  if (
    base === "paper_extraction.json" ||
    base.includes("paper_extract") ||
    (low.startsWith("evidence/") && base.includes("theory"))
  ) {
    return "theory";
  }

  // 3. Plot artifacts & render scripts (excluding ref_* paper figures and flow schematics)
  if (
    base === "render-review.json" ||
    (low.startsWith("scripts/") && (base.includes("render") || base.includes("plot")) && base.endsWith(".py")) ||
    (low.startsWith("outputs/plots/") &&
      !base.startsWith("ref_") &&
      /\.(png|jpg|jpeg|p3prj|f3prj|p2prj|3dprj|svg)$/i.test(base))
  ) {
    return "plot";
  }

  // 4. Post-processing, evaluation, verification & closeout
  if (
    base === "results_summary.json" ||
    base === "verifier-audit.md" ||
    base === "autoloop-closeout.json" ||
    /^checkpoint.*summary\.json$/i.test(base) ||
    (low.startsWith("scripts/") && (base.includes("eval") || base.includes("post") || base.includes("summary")) && base.endsWith(".py"))
  ) {
    return "post_processing";
  }

  // 5. Monitor logs, ledgers, manifests, job progress
  if (
    base === "timing-ledger.jsonl" ||
    base === "v2_manifest.json" ||
    /^itasca-job-[^/]+\/progress\.json$/i.test(low) ||
    low.endsWith(".log")
  ) {
    return "monitor";
  }

  // 6. History & physical time-series / endstate / sav data
  if (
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
    return "history";
  }

  // 7. Solver scripts (.py / Itasca .p3dat/.f3dat/.3ddat/.udat/.fis)
  if (
    low.startsWith("scripts/") &&
    /\.(py|p3dat|f3dat|p2dat|3ddat|udat|dat|fis)$/i.test(base)
  ) {
    return "code";
  }

  return null;
}

export function isHelperScriptArtifact(relPath) {
  const low = String(relPath || "").replace(/\\/g, "/").trim().toLowerCase();
  const base = low.split("/").pop() || "";
  return (
    low.startsWith("scripts/") &&
    base.endsWith(".py") &&
    (base.includes("render") || base.includes("plot") || base.includes("eval") || base.includes("post") || base.includes("summary"))
  );
}

function fmtShortTime(ms) {
  if (!ms || !Number.isFinite(ms)) return "";
  const d = new Date(ms);
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function computeAssetLineage({ caseId = "", facts = {}, localAgentContext = null, events = [] }) {
  const files = Array.isArray(facts?.files) ? facts.files : [];
  const buckets = new Map(
    MODULE_ORDER.map((id, idx) => [
      id,
      {
        id,
        idx,
        label: MODULE_LABELS[id],
        artifacts: [],
        latest_mtime_ms: 0,
        artifact_count: 0,
      },
    ]),
  );

  for (const f of files) {
    const modId = classifyCaseArtifact(f?.path);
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

  for (const b of buckets.values()) {
    b.artifacts.sort((a, b2) => b2.mtime_ms - a.mtime_ms);
    b.artifacts = b.artifacts.slice(0, 5);
  }

  // Prompt synthetic signal from local Antigravity DB or existence of downstream work
  const promptBucket = buckets.get("prompt");
  const promptTs = Number(localAgentContext?.prompt_ts_ms || 0);
  if (promptTs > promptBucket.latest_mtime_ms) {
    promptBucket.latest_mtime_ms = promptTs;
  }

  const runningJobs = Number(facts?.running_jobs || 0);
  const failedJobs = Number(facts?.failed_jobs || 0);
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
    const fIdx = MODULE_ORDER.indexOf(ev?.from);
    const tIdx = MODULE_ORDER.indexOf(ev?.to);
    if (fIdx > tIdx && tIdx >= 0) {
      addEdge(ev.from, ev.to, String(ev.reason || "事件触发返工"), Number(ev.at_ms || Date.now()));
    }
  }

  // Check upstream -> downstream mtime inversion (skip synthetic prompt unless real prompt artifacts exist)
  for (let u = 1; u < MODULE_ORDER.length; u++) {
    const uId = MODULE_ORDER[u];
    const uB = buckets.get(uId);
    if (uB.latest_mtime_ms <= 0) continue;

    let invalidatedAnyDownstream = false;
    let bestSourceDownstream = "";
    let bestSourceScore = -1;
    for (let d = u + 1; d < MODULE_ORDER.length; d++) {
      const dId = MODULE_ORDER[d];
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
            reason: `上游「${MODULE_LABELS[uId]}」于 ${fmtShortTime(uB.latest_mtime_ms)} 更新，晚于本模块产物 (${fmtShortTime(dB.latest_mtime_ms)})`,
          });
        }
      }
    }
    if (invalidatedAnyDownstream && !staleByMap.has(uId)) {
      const fromId = bestSourceDownstream || MODULE_ORDER[Math.min(u + 1, MODULE_ORDER.length - 1)];
      addEdge(
        fromId,
        uId,
        `${MODULE_LABELS[fromId]}已有旧产物 (${fmtShortTime(buckets.get(fromId).latest_mtime_ms)})，回退更新「${MODULE_LABELS[uId]}」`,
        uB.latest_mtime_ms,
      );
    }
  }

  // Also detect blocking fail inside post_processing (verifier-audit BLOCKING FAIL)
  if (verifierBlockingFail && !staleByMap.has("post_processing")) {
    addEdge("post_processing", "code", "verifier-audit.md 报告 BLOCKING FAIL", buckets.get("post_processing").latest_mtime_ms || Date.now());
  }

  const agentState = String(localAgentContext?.state || "idle");
  const inferredMod = String(localAgentContext?.inferred_module || "");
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
      note = "verifier-audit.md 存在 BLOCKING FAIL";
    } else if (b.artifact_count > 0) {
      status = "done";
    }

    const isRework = Boolean(reworkInfo) || (status === "rework");
    const isAgentBound = status === "active" || (inferredMod === id && agentState === "running");

    return {
      id,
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

  // Rework count: edges + failed solver runs that preceded a newer code/monitor attempt
  const reworkCount = Math.max(reworkEdges.length, failedJobs > 0 && (buckets.get("code").artifact_count > 1 || reworkEdges.length > 0) ? reworkEdges.length + (reworkEdges.length === 0 ? 1 : 0) : reworkEdges.length);

  return {
    case_id: String(caseId || ""),
    active_module: activeModNode?.id || "prompt",
    active_module_label: activeModNode?.label || "指令",
    active_agent: activeAgent,
    rework_count: reworkCount,
    has_stale: staleByMap.size > 0,
    rework_edges: reworkEdges,
    modules,
  };
}
