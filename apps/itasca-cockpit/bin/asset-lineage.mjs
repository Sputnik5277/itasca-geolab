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

  // Ignore backup / temporary / archival / pycache sidecars and methodology flow/roadmap schematics
  if (low.includes("/_backup") || low.includes("/__pycache__/") || base.startsWith(".") || base.endsWith(".tmp") || base.endsWith(".pyc")) return null;
  if (base === "metrics_lock.json") return null;
  if (base.includes("flow") || base.includes("roadmap")) return null;

  // M1. Prompt / kickoff docs
  if (low.startsWith("evidence/") && (base.includes("prompt") || base.includes("kickoff"))) {
    return "prompt";
  }

  // M2. Theory & paper extraction specs (including Baton 2 outputs/theory/*)
  if (
    base === "paper_extraction.json" ||
    base.includes("paper_extract") ||
    low.startsWith("outputs/theory/") ||
    (low.startsWith("evidence/") && base.includes("theory"))
  ) {
    return "theory";
  }

  const inCodeDir =
    inRoot ||
    low.startsWith("scripts/") ||
    low.startsWith("outputs/code/") ||
    low.startsWith("outputs/scripts/") ||
    low.startsWith("code/") ||
    low.startsWith("src/") ||
    low.startsWith("models/");

  // M5. Plot artifacts, plot_plan.json & render scripts (excluding ref_* paper figures and flow schematics)
  if (
    base === "render-review.json" ||
    low === "outputs/plot_plan.json" ||
    (inCodeDir &&
      (base.includes("render") || base.includes("plot") || base.includes("figure")) &&
      base.endsWith(".py")) ||
    ((low.startsWith("outputs/plots/") || low.startsWith("outputs/plots_")) &&
      !base.startsWith("ref_") &&
      /\.(png|jpg|jpeg|p3prj|f3prj|p2prj|3dprj|svg)$/i.test(base))
  ) {
    return "plot";
  }

  // M7. Post-processing, evaluation, verification, ro-crate & closeout
  if (
    base === "results_summary.json" ||
    base === "verifier-audit.md" ||
    base === "autoloop-closeout.json" ||
    base === "ro-crate-metadata.json" ||
    /^checkpoint.*summary\.json$/i.test(base) ||
    (inCodeDir &&
      (base.includes("eval") || base.includes("post") || base.includes("summary") || base.includes("closeout")) &&
      base.endsWith(".py"))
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

  // M4. Monitor: job manifests, logs, probe_manifest, sim outputs, and timing-ledger (only if span times absent)
  if (
    (!hasModuleSpanTimes && base === "timing-ledger.jsonl") ||
    base === "v2_manifest.json" ||
    low === "outputs/monitor/probe_manifest.json" ||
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

  // M3. Solver scripts & Baton 3 assembly_manifest (scripts/, outputs/code/, code/, src/, models/, or case root; helper scripts handled above)
  if (
    low === "outputs/code/assembly_manifest.json" ||
    (inCodeDir && SCRIPT_EXT_RE.test(base))
  ) {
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

function normalizeEpochMs(ts) {
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return 0;
  return n < 1e12 ? Math.round(n * 1000) : Math.round(n);
}

function normalizeLineageEventList(rawEvents = []) {
  const out = [];
  for (const ev of Array.isArray(rawEvents) ? rawEvents : []) {
    if (!ev || typeof ev !== "object") continue;
    const et = String(ev.event_type || ev.type || "").trim().toUpperCase();
    if (!et) continue;
    const tsMs = normalizeEpochMs(ev.ts_ms ?? ev.ts ?? ev.at_ms);
    const payload = ev.payload && typeof ev.payload === "object" ? ev.payload : {};
    out.push({
      event_id: String(ev.event_id || ""),
      event_type: et,
      ts_ms: tsMs,
      trace_id: String(ev.trace_id || ""),
      job_id: String(ev.job_id || ""),
      payload,
    });
  }
  out.sort((a, b) => a.ts_ms - b.ts_ms);
  return out;
}

const NON_SUBSTANTIVE_RECEIPT_STATUSES = new Set([
  "",
  "SKIPPED",
  "ERROR",
  "FAILED",
  "REJECTED",
  "DRY_RUN",
  "NOOP",
]);

const NON_SUBSTANTIVE_SUBSTORS = new Set([
  "none",
  "isolated_test",
  "ephemeral_smoke_blocked",
]);

export function isSubstantiveWritebackReceipt(rc) {
  if (!rc || typeof rc !== "object") return false;
  const st = String(rc.status || "").trim().toUpperCase();
  if (NON_SUBSTANTIVE_RECEIPT_STATUSES.has(st)) return false;
  if (/(?:SKIP|ERROR|FAIL|REJECT|DRY_RUN|NOOP)/.test(st)) return false;
  const sub = String(rc.substore || "").trim().toLowerCase();
  if (NON_SUBSTANTIVE_SUBSTORS.has(sub)) return false;
  return true;
}

export function isCloseoutEventFailed(ev) {
  const p = ev?.payload && typeof ev.payload === "object" ? ev.payload : {};
  if (p.accepted === false) return true;
  const v = String(p.verdict || "").trim().toUpperCase();
  const s = String(p.status || "").trim().toUpperCase();
  return /^(?:FAIL|FAILED|REJECTED|ERROR|BLOCKED)$/.test(v) || /^(?:FAIL|FAILED|REJECTED|ERROR|BLOCKED)$/.test(s);
}

function isRenderStatusFailed(payload) {
  const p = payload && typeof payload === "object" ? payload : {};
  if (p.ok === false || p.passed === false) return true;
  const st = String(p.status || "SUCCEEDED").trim().toUpperCase();
  return /(?:FAIL|CRASH|ERROR|TIMEOUT|ABORT|REJECT)/.test(st);
}

export function computeAssetLineage({
  caseId = "",
  facts = {},
  localAgentContext = null,
  events = [],
  lineageEvents = null,
  clockOffsetMs = null,
}) {
  const files = Array.isArray(facts?.files) ? facts.files : [];
  const rawSpanTimes = facts?.module_span_mtime_ms && typeof facts.module_span_mtime_ms === "object"
    ? facts.module_span_mtime_ms
    : {};
  const failedSpanModules = facts?.failed_span_modules && typeof facts.failed_span_modules === "object"
    ? facts.failed_span_modules
    : {};
  const hasModuleSpanTimes = Object.values(rawSpanTimes).some((v) => {
    if (v && typeof v === "object") return Number(v.mtime_ms || 0) > 0 && Number(v.ok_count ?? 1) > 0;
    return Number(v) > 0;
  });

  const rawLineage = Array.isArray(lineageEvents)
    ? lineageEvents
    : Array.isArray(facts?.lineage_events)
      ? facts.lineage_events
      : [];
  const normLineageEvents = normalizeLineageEventList(rawLineage);
  const closeoutEvents = normLineageEvents.filter((e) => e.event_type === "CLOSEOUT_CONSOLIDATED");
  const latestCloseout = closeoutEvents.length > 0 ? closeoutEvents[closeoutEvents.length - 1] : null;
  const latestCloseoutFailed = Boolean(latestCloseout && isCloseoutEventFailed(latestCloseout));
  const closeoutEventTsMs = latestCloseout && !latestCloseoutFailed ? latestCloseout.ts_ms : 0;
  let latestRenderOkTsMs = 0;
  for (const ev of normLineageEvents) {
    if (ev.event_type === "RENDER_COMPLETED" && !isRenderStatusFailed(ev.payload) && ev.ts_ms > latestRenderOkTsMs) {
      latestRenderOkTsMs = ev.ts_ms;
    }
  }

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
        helper_latest_mtime_ms: 0,
        artifact_count: 0,
        failed_span_count: 0,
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
    } else if (mt > b.helper_latest_mtime_ms) {
      b.helper_latest_mtime_ms = mt;
    }
    b.artifacts.push({
      path: String(f.path),
      mtime_ms: mt,
      kb: Number(f.kb || 0),
    });
  }

  for (const [k, v] of Object.entries(rawSpanTimes)) {
    const sid = normalizeStageId(k);
    if (!sid) continue;
    const isObj = Boolean(v && typeof v === "object");
    const mt = Number(isObj ? v.mtime_ms : v) || 0;
    const okCnt = isObj ? Number(v.ok_count ?? 0) : 1;
    const failCnt = isObj ? Number(v.failed_count ?? 0) : 0;
    const b = buckets.get(sid);
    b.failed_span_count += failCnt;
    // Bug #9: failed spans (e.g. failed M4 trial) MUST NOT be promoted to artifact_count=1 / done
    if (okCnt <= 0 || !Number.isFinite(mt) || mt <= 0) continue;
    if (mt > b.latest_mtime_ms) b.latest_mtime_ms = mt;
    if (b.artifact_count === 0) b.artifact_count = 1;
  }
  for (const [k, fv] of Object.entries(failedSpanModules)) {
    const sid = normalizeStageId(k);
    if (!sid) continue;
    const cnt = Number(typeof fv === "object" ? fv.count : fv) || 0;
    if (cnt > 0) buckets.get(sid).failed_span_count += cnt;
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
  const closeoutRejected = Boolean(facts?.closeout_rejected) || latestCloseoutFailed;

  const hasAnyDownstream = MODULE_ORDER.slice(1).some((id) => buckets.get(id).artifact_count > 0 || (id === "monitor" && (runningJobs > 0 || isLocked)));

  // Detect rework edges and stale downstream modules via causal ordering + lineage events + mtime partial order
  const staleByMap = new Map(); // modId -> { by, reason }
  const reworkTargets = new Map(); // modId -> { from, reason, at_ms, settled }
  const reworkEdges = [];
  const seenEdgeKey = new Set();
  const loopEvents = [];
  let lineageLoopCount = 0;

  const addEdge = (fromId, toId, reason, atMs, { settled = false } = {}) => {
    const k = `${fromId}->${toId}`;
    if (!seenEdgeKey.has(k)) {
      seenEdgeKey.add(k);
      reworkEdges.push({ from: fromId, to: toId, reason, at_ms: atMs, settled });
    }
    const prev = reworkTargets.get(toId);
    if (!prev || atMs >= prev.at_ms) {
      reworkTargets.set(toId, { from: fromId, reason, at_ms: atMs, settled });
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
      addEdge(fromId, toId, reason, evAtMs, { settled: false });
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

  // Deterministic replay from backend evidence/lineage-events.jsonl (survives M7 mtime refresh!)
  const usedSet = new Set();
  const derivedSet = new Set();
  const addIds = (target, list) => {
    for (const raw of Array.isArray(list) ? list : []) {
      for (const part of String(raw || "").split(",")) {
        const s = part.trim();
        if (s) target.add(s);
      }
    }
  };
  addIds(usedSet, facts?.ro_crate_prov?.used_ids);
  addIds(usedSet, facts?.closeout_meta?.prov_used);
  addIds(derivedSet, facts?.ro_crate_prov?.derived_ids);
  addIds(derivedSet, facts?.closeout_meta?.prov_was_derived_from);

  for (const lev of normLineageEvents) {
    const et = lev.event_type;
    const p = lev.payload || {};
    addIds(usedSet, p.used_assets);
    addIds(derivedSet, p.derived_assets);

    let fromMod = "";
    let toMod = "";
    let isLoopBack = false;
    let summary = String(p.reason || p.error || p.verdict || et);

    if (et === "INTAKE_HYDRATED") {
      const intakeIds = new Set();
      for (const key of ["used_assets", "fts_ids", "error_ids", "capability_rule_ids", "used_ids"]) {
        for (const item of Array.isArray(p[key]) ? p[key] : []) {
          const s = String(item || "").trim();
          if (s) {
            usedSet.add(s);
            intakeIds.add(s);
          }
        }
      }
      fromMod = "prompt";
      toMod = "theory";
      summary = `吸收旧砖 ${intakeIds.size} 项`;
    } else if (et === "VERIFY_GATE_HIT") {
      const verdictLow = String(p.verdict || p.status || "").toLowerCase();
      const intercepted = Array.isArray(p.intercepted_by) ? p.intercepted_by.filter(Boolean).map(String) : [];
      const blocked =
        p.admitted === false ||
        p.passed === false ||
        p.blocked === true ||
        intercepted.length > 0 ||
        /fail|block|deny|reject/.test(verdictLow);
      fromMod = "code";
      toMod = "code";
      if (blocked) {
        isLoopBack = true;
        lineageLoopCount += 1;
        summary = String(
          p.reason ||
            p.rule_id ||
            (intercepted.length > 0 ? `VERIFY_GATE 拦截: ${intercepted.join(", ")}` : "VERIFY_GATE 拦截返工"),
        );
      }
    } else if (et === "TRIAL_SUBMITTED") {
      fromMod = "code";
      toMod = "monitor";
      summary = `提交试算 ${lev.job_id || ""}`.trim();
    } else if (et === "TRIAL_FAILED") {
      fromMod = "monitor";
      toMod = "code";
      isLoopBack = true;
      lineageLoopCount += 1;
      summary = String(p.reason || p.error || (lev.job_id ? `试算失败 ${lev.job_id}` : "试算失败打回 M3"));
    } else if (et === "FORENSIC_TRIGGERED") {
      fromMod = "history";
      toMod = "code";
      isLoopBack = true;
      lineageLoopCount += 1;
      summary = String(p.reason || p.signature || "法医聚类触发 M6→M3 回跳");
    } else if (et === "TRIAL_PROMOTED_SILVER") {
      fromMod = "monitor";
      toMod = "post_processing";
      summary = `试算晋升 SILVER (${lev.job_id || p.tier || "ok"})`;
    } else if (et === "PIPELINE_STAGE_COMPLETED") {
      const pipeStage = String(p.stage || "").trim().toLowerCase();
      const pipeOk = p.ok !== false;
      if (pipeStage === "theory") {
        fromMod = "theory";
        toMod = "theory";
      } else if (pipeStage === "assemble") {
        fromMod = "code";
        toMod = "monitor";
      } else if (pipeStage === "plot_plan" || pipeStage === "roadmap") {
        fromMod = "plot";
        toMod = "plot";
      } else {
        fromMod = "code";
        toMod = "code";
      }
      if (!pipeOk) {
        isLoopBack = true;
        lineageLoopCount += 1;
        summary = `流水线 ${pipeStage || "stage"} 失败 (${p.error || p.reason || "ok=false"})`;
      } else {
        summary = `流水线 ${pipeStage || "stage"} 完成`;
      }
    } else if (et === "RENDER_COMPLETED") {
      fromMod = "plot";
      toMod = "plot";
      const rFailed = isRenderStatusFailed(p);
      const rStatus = String(p.status || (rFailed ? "FAILED" : "SUCCEEDED")).toUpperCase();
      if (rFailed) {
        isLoopBack = true;
        lineageLoopCount += 1;
        summary = `原生渲染失败 (${rStatus}${p.error ? `: ${p.error}` : ""})`;
      } else {
        summary = `原生渲染完成 (${rStatus})`;
      }
    } else if (et === "CLOSEOUT_CONSOLIDATED") {
      fromMod = "post_processing";
      toMod = "post_processing";
      if (isCloseoutEventFailed(lev)) {
        isLoopBack = true;
        lineageLoopCount += 1;
        summary = `M7 结案失败 (${p.verdict || p.status || (p.accepted === false ? "accepted=false" : "FAIL")})`;
      } else {
        summary = `M7 结案整合 (${p.verdict || p.status || "PASS"})`;
      }
    }

    loopEvents.push({
      event_id: lev.event_id,
      event_type: et,
      ts_ms: lev.ts_ms,
      from: fromMod,
      to: toMod,
      is_backjump: isLoopBack,
      summary: summary.slice(0, 120),
      job_id: lev.job_id,
      trace_id: lev.trace_id,
    });

    if (isLoopBack) {
      const settledByCloseout = Boolean(closeoutEventTsMs > 0 && lev.ts_ms > 0 && closeoutEventTsMs >= lev.ts_ms && !verifierBlockingFail && !closeoutRejected);
      const recoveredByLaterRender = Boolean(et === "RENDER_COMPLETED" && latestRenderOkTsMs > 0 && lev.ts_ms > 0 && latestRenderOkTsMs > lev.ts_ms);
      const isSettled = settledByCloseout || recoveredByLaterRender;
      addEdge(fromMod, toMod, summary, lev.ts_ms || Date.now(), { settled: isSettled });
      if (!isSettled) {
        const tIdx = MODULE_ORDER.indexOf(toMod);
        for (let d = tIdx + 1; d < MODULE_ORDER.length; d++) {
          const dId = MODULE_ORDER[d];
          const dB = buckets.get(dId);
          if (dB.artifact_count > 0 && (dB.latest_mtime_ms <= 0 || dB.latest_mtime_ms <= lev.ts_ms + MTIME_TOLERANCE_MS)) {
            if (!staleByMap.has(dId)) {
              staleByMap.set(dId, {
                by: toMod,
                reason: `事件流「${et}」触发 ${MODULE_CODES[toMod]} 返工 (${summary})`,
              });
            }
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
    const effectiveUpstreamMt = Math.max(uB.latest_mtime_ms, uB.helper_latest_mtime_ms);
    if (effectiveUpstreamMt <= 0) continue;

    let invalidatedAnyDownstream = false;
    let bestSourceDownstream = "";
    let bestSourceScore = -1;
    for (let d = u + 1; d < MODULE_ORDER.length; d++) {
      const dId = MODULE_ORDER[d];
      if (dId === "history" && uId === "plot") continue;
      const dB = buckets.get(dId);
      if (dB.latest_mtime_ms <= 0) continue;
      if (effectiveUpstreamMt > dB.latest_mtime_ms + MTIME_TOLERANCE_MS) {
        invalidatedAnyDownstream = true;
        const score = dB.latest_mtime_ms * 10 + d;
        if (score > bestSourceScore) {
          bestSourceScore = score;
          bestSourceDownstream = dId;
        }
        if (!staleByMap.has(dId)) {
          const isHelperUpdate = uB.helper_latest_mtime_ms > uB.latest_mtime_ms && effectiveUpstreamMt === uB.helper_latest_mtime_ms;
          staleByMap.set(dId, {
            by: uId,
            reason: `「${MODULE_CODES[dId]} ${MODULE_LABELS[dId]}」产物 (${fmtShortTime(dB.latest_mtime_ms)}) 早于上游「${MODULE_CODES[uId]} ${MODULE_LABELS[uId]}」${isHelperUpdate ? "辅助脚本" : ""} (${fmtShortTime(effectiveUpstreamMt)})`,
          });
        }
      }
    }
    if (invalidatedAnyDownstream && !staleByMap.has(uId) && uB.latest_mtime_ms > 0) {
      const fromId = bestSourceDownstream || MODULE_ORDER[Math.min(u + 1, MODULE_ORDER.length - 1)];
      addEdge(
        fromId,
        uId,
        `${MODULE_CODES[fromId]} ${MODULE_LABELS[fromId]}已有旧产物 (${fmtShortTime(buckets.get(fromId).latest_mtime_ms)})，回退更新「${MODULE_CODES[uId]} ${MODULE_LABELS[uId]}」`,
        effectiveUpstreamMt,
      );
    }
  }

  // Also detect blocking fail or rejected closeout inside post_processing
  if ((verifierBlockingFail || closeoutRejected) && !staleByMap.has("post_processing")) {
    addEdge(
      "post_processing",
      "code",
      verifierBlockingFail ? "verifier-audit.md 最新终审存在 BLOCKING FAIL" : "autoloop-closeout.json 明确未验收 (accepted=false)",
      buckets.get("post_processing").latest_mtime_ms || Date.now(),
    );
  }

  const agentState = String(localAgentContext?.state || "idle");
  const inferredMod = normalizeStageId(localAgentContext?.inferred_module) || "";
  const hasExecArtifacts = buckets.get("code").artifact_count > 0 || buckets.get("monitor").artifact_count > 0;
  const monitorActive = runningJobs > 0 || (isLocked && hasExecArtifacts);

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
    } else if (id === "monitor" && isLocked && !hasExecArtifacts && b.artifact_count === 0) {
      status = "idle";
      note = "L1 写锁已持有（等待进入 M3/M4 求解）";
    } else if (agentState === "running" && inferredMod === id) {
      status = "active";
      note = localAgentContext?.focus || "代理正在处理当前模块";
    } else if (reworkInfo && !reworkInfo.settled) {
      status = "rework";
      note = reworkInfo.reason;
    } else if (id === "post_processing" && (verifierBlockingFail || closeoutRejected)) {
      status = "rework";
      note = verifierBlockingFail ? "verifier-audit.md 最新终审存在 BLOCKING FAIL" : "autoloop-closeout.json 验收被拒绝 (accepted=false)";
    } else if (id === "monitor" && b.failed_span_count > 0 && b.artifact_count === 0) {
      status = "rework";
      note = `仅观测到 ${b.failed_span_count} 个失败 M4 Span，无成功求解产物`;
    } else if (b.artifact_count > 0) {
      status = "done";
      if (reworkInfo?.settled) {
        note = `已结案通过（含历史回跳：${reworkInfo.reason}）`;
      }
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

  // Rework count: deterministic event loop backjumps + mtime rework edges + unrecovered failed solver runs
  const failedMonitorOnly = buckets.get("monitor").failed_span_count > 0 && buckets.get("monitor").artifact_count === 0 ? 1 : 0;
  const reworkCount = Math.max(
    lineageLoopCount,
    reworkEdges.length,
    failedMonitorOnly,
    failedJobs > 0 && (buckets.get("code").artifact_count > 1 || reworkEdges.length > 0)
      ? reworkEdges.length + (reworkEdges.length === 0 ? 1 : 0)
      : reworkEdges.length,
  );

  const hasV2Events = normLineageEvents.length > 0;
  const lineageSource = hasV2Events ? "v2_events" : "v1_mtime_approx";
  const lineageSourceLabel = hasV2Events ? "v2 事件流确定性回放" : "v1 mtime 近似·待回填";
  const writebackReceipts = Array.isArray(facts?.closeout_meta?.writeback_receipts)
    ? facts.closeout_meta.writeback_receipts
    : [];
  const substantiveReceipts = writebackReceipts.filter(isSubstantiveWritebackReceipt);

  // Two canonical closed loops: D1->M6->M3 (RSI feedback) and M7->M2 (Paper<->Theory writeback)
  const d1ToM3Rework = reworkEdges.some((e) => (e.from === "monitor" || e.from === "history") && e.to === "code");
  const m6Count = buckets.get("history").artifact_count;
  const rsiLoopStatus = d1ToM3Rework
    ? "active"
    : m6Count > 0 || rsiEvents.length > 0
      ? "done"
      : "idle";
  const m7ToM2Edge = reworkEdges.some((e) => e.from === "post_processing" && e.to === "theory");
  const writebackDetected = Boolean(facts?.writeback_detected) || substantiveReceipts.length > 0;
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
      count: writebackDetected ? (substantiveReceipts.length || 1) : (m7ToM2Edge ? 1 : 0),
      detail: m7ToM2Edge
        ? "触发 M2 理论修正"
        : writebackDetected
          ? `已回写 ${substantiveReceipts.length || 1} 项结案指标`
          : writebackReceipts.length > 0
            ? "已跳过回写（隔离复跑）"
            : "待结案回写",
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
    lineage_source: lineageSource,
    lineage_source_label: lineageSourceLabel,
    lineage_corrupt_lines: Number(facts?.lineage_corrupt_lines || 0),
    rework_edges: reworkEdges,
    closed_loops: closedLoops,
    causal_chain: {
      lineage_source: lineageSource,
      lineage_source_label: lineageSourceLabel,
      prov_used: Array.from(usedSet).slice(0, 64),
      loop_events: loopEvents.slice(-60),
      backjump_total: loopEvents.filter((e) => e.is_backjump).length,
      writeback_receipts: writebackReceipts.slice(0, 24),
      prov_was_derived_from: Array.from(derivedSet).slice(0, 64),
    },
    modules,
  };
}
