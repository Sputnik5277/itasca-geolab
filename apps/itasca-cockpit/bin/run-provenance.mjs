import crypto from "node:crypto";
import fsSync from "node:fs";
import os from "node:os";
import path from "node:path";

// Seamless lossless alignment with 9beedab6 Phase 1 normalizeRemoteGeolabModule (M1-M7)
export const GEOLAB_MOD_TO_STAGE = {
  M1: "prompt",
  M2: "theory",
  M3: "code",
  M4: "monitor",
  M5: "plot",
  M6: "history",
  M7: "post_processing",
};

export const STAGE_TO_GEOLAB_MOD = {
  prompt: "M1",
  theory: "M2",
  code: "M3",
  monitor: "M4",
  plot: "M5",
  history: "M6",
  post_processing: "M7",
};

export function defaultProvenanceDir() {
  if (process.env.ITASCA_COCKPIT_DATA_DIR) {
    return path.join(process.env.ITASCA_COCKPIT_DATA_DIR, "provenance");
  }
  return path.join(os.homedir(), ".gemini", "antigravity", "itasca-cockpit", "provenance");
}

function safeToken(raw, fallback = "unknown") {
  const s = String(raw || "").trim().replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 96);
  if (!s || s === "." || s === ".." || s.includes("..")) return fallback;
  return s;
}

export function computeIntervalUnionMs(intervals) {
  if (!Array.isArray(intervals) || intervals.length === 0) return 0;
  const clean = [];
  for (const iv of intervals) {
    let s = NaN;
    let e = NaN;
    if (Array.isArray(iv)) {
      s = Number(iv[0]);
      e = Number(iv[1]);
    } else if (iv && typeof iv === "object") {
      s = Number(iv.start_ms ?? iv.start ?? iv.calibrated_start_ms ?? iv.start_ts_ms);
      e = Number(iv.end_ms ?? iv.end ?? iv.calibrated_end_ms ?? iv.end_ts_ms);
    }
    if (Number.isFinite(s) && Number.isFinite(e) && e > s) {
      clean.push([s, e]);
    }
  }
  if (clean.length === 0) return 0;
  clean.sort((a, b) => a[0] - b[0]);
  let total = 0;
  let curS = clean[0][0];
  let curE = clean[0][1];
  for (let i = 1; i < clean.length; i++) {
    const [ns, ne] = clean[i];
    if (ns <= curE) {
      if (ne > curE) curE = ne;
    } else {
      total += curE - curS;
      curS = ns;
      curE = ne;
    }
  }
  total += curE - curS;
  return Math.round(total);
}

export function computeCrossHostWallClock({ macIntervals = [], winIntervals = [], clockCalibrated = false }) {
  const macWallMs = computeIntervalUnionMs(macIntervals);
  const winWallMs = computeIntervalUnionMs(winIntervals);
  if (!clockCalibrated) {
    return {
      cross_host_uncalibrated: true,
      mac_wall_ms: macWallMs,
      win_wall_ms: winWallMs,
      total_wall_ms: null,
    };
  }
  const combined = [...macIntervals, ...winIntervals];
  return {
    cross_host_uncalibrated: false,
    mac_wall_ms: macWallMs,
    win_wall_ms: winWallMs,
    total_wall_ms: computeIntervalUnionMs(combined),
  };
}

export function classifyComplexityTier({ particles = 0, zones = 0, groups = 0 } = {}) {
  const n = Math.max(Number(particles) || 0, Number(zones) || 0);
  if (n > 100_000) return "L";
  if (n >= 10_000) return "M";
  if (n > 0) return "S";
  if ((Number(groups) || 0) >= 4) return "M";
  if ((Number(groups) || 0) > 0) return "S";
  return "unknown";
}

function atomicWriteJson(filePath, doc) {
  fsSync.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmpPath = `${filePath}.tmp.${process.pid}.${Date.now()}`;
  fsSync.writeFileSync(tmpPath, JSON.stringify(doc, null, 2) + "\n", { encoding: "utf8" });
  fsSync.renameSync(tmpPath, filePath);
}

function stableStringify(val) {
  if (val === null || val === undefined || typeof val !== "object") {
    return JSON.stringify(val);
  }
  if (Array.isArray(val)) {
    return `[${val.map((v) => stableStringify(v)).join(",")}]`;
  }
  const keys = Object.keys(val).sort();
  return `{${keys.map((k) => `${JSON.stringify(k)}:${stableStringify(val[k])}`).join(",")}}`;
}

export function computeContentSig(obj) {
  return crypto.createHash("sha256").update(stableStringify(obj ?? {})).digest("hex");
}

const INDEX_MAX_LINES = 5000;
const INDEX_KEEP_LINES = 2000;
const indexCache = new Map();

function normalizeRunIdForKey(runId) {
  const s = String(runId || "").trim();
  const m = s.match(/^(trc-[a-z0-9]+)_(?:[A-Za-z0-9]{6}|[0-9a-f]{8})$/);
  return m ? m[1] : s;
}

function dedupeByCaseRun(records = []) {
  const byKey = new Map();
  for (const r of records) {
    if (!r || typeof r !== "object" || !r.case_id || !r.run_id) continue;
    const normRunId = normalizeRunIdForKey(r.run_id);
    const k = `${r.case_id}::${normRunId}`;
    const prev = byKey.get(k);
    const normalized = normRunId === r.run_id ? r : { ...r, run_id: normRunId };
    if (!prev) {
      byKey.set(k, normalized);
    } else {
      const prevTs = Number(prev.recorded_at_ms || 0);
      const curTs = Number(normalized.recorded_at_ms || 0);
      const prevRich = prev.avg_ttft_s != null || prev.avg_tokens_per_turn != null ? 1 : 0;
      const curRich = normalized.avg_ttft_s != null || normalized.avg_tokens_per_turn != null ? 1 : 0;
      if (curRich > prevRich || (curRich === prevRich && curTs >= prevTs)) {
        byKey.set(k, normalized);
      }
    }
  }
  return Array.from(byKey.values());
}

function rewriteIndexAtomic(idxPath, records) {
  const clean = dedupeByCaseRun(records).slice(-INDEX_KEEP_LINES);
  fsSync.mkdirSync(path.dirname(idxPath), { recursive: true });
  const tmpPath = `${idxPath}.tmp.${process.pid}.${Date.now()}`;
  fsSync.writeFileSync(tmpPath, clean.map((r) => JSON.stringify(r)).join("\n") + (clean.length ? "\n" : ""), { encoding: "utf8" });
  fsSync.renameSync(tmpPath, idxPath);
  const st = fsSync.statSync(idxPath);
  const sigsByCase = new Map();
  const byCaseRun = new Map();
  for (const obj of clean) {
    byCaseRun.set(`${obj.case_id}::${obj.run_id}`, obj);
    if (obj.content_sig) {
      if (!sigsByCase.has(obj.case_id)) sigsByCase.set(obj.case_id, new Set());
      sigsByCase.get(obj.case_id).add(String(obj.content_sig));
    }
  }
  const entry = { mtimeMs: st.mtimeMs, size: st.size, sigsByCase, byCaseRun, lines: clean.length, records: clean };
  indexCache.set(idxPath, entry);
  return entry;
}

function loadIndexCache(idxPath) {
  if (!fsSync.existsSync(idxPath)) {
    const empty = { mtimeMs: 0, size: 0, sigsByCase: new Map(), byCaseRun: new Map(), lines: 0, records: [] };
    indexCache.set(idxPath, empty);
    return empty;
  }
  const st = fsSync.statSync(idxPath);
  const prev = indexCache.get(idxPath);
  if (prev && prev.mtimeMs === st.mtimeMs && prev.size === st.size) {
    return prev;
  }
  const rawLines = fsSync.readFileSync(idxPath, "utf8").split("\n").filter((l) => l.trim());
  const rawRecords = [];
  for (const ln of rawLines) {
    try {
      const obj = JSON.parse(ln);
      if (!obj || typeof obj !== "object" || !obj.case_id || !obj.run_id) continue;
      rawRecords.push(obj);
    } catch {}
  }
  const records = dedupeByCaseRun(rawRecords);
  if (records.length < rawRecords.length) {
    return rewriteIndexAtomic(idxPath, records);
  }
  const sigsByCase = new Map();
  const byCaseRun = new Map();
  for (const obj of records) {
    byCaseRun.set(`${obj.case_id}::${obj.run_id}`, obj);
    if (obj.content_sig) {
      if (!sigsByCase.has(obj.case_id)) sigsByCase.set(obj.case_id, new Set());
      sigsByCase.get(obj.case_id).add(String(obj.content_sig));
    }
  }
  const entry = { mtimeMs: st.mtimeMs, size: st.size, sigsByCase, byCaseRun, lines: rawLines.length, records };
  indexCache.set(idxPath, entry);
  return entry;
}

export function loadAllRunSnapshots(dataDir = defaultProvenanceDir(), { limit = 120, perCaseMin = 8 } = {}) {
  const idxPath = path.join(dataDir, "run_provenance_index.jsonl");
  try {
    const cached = loadIndexCache(idxPath);
    const all = cached.records;
    if (all.length <= limit) return all;
    const byCase = new Map();
    for (const r of all) {
      if (!byCase.has(r.case_id)) byCase.set(r.case_id, []);
      byCase.get(r.case_id).push(r);
    }
    const picked = new Set();
    for (const list of byCase.values()) {
      for (const r of list.slice(-Math.max(1, perCaseMin))) picked.add(r);
    }
    for (const r of all.slice(-limit)) picked.add(r);
    return all.filter((r) => picked.has(r));
  } catch {
    return [];
  }
}

export function recordRunSnapshot(dataDir = defaultProvenanceDir(), snapshot = {}) {
  if (!snapshot || !snapshot.case_id || !snapshot.run_id) {
    return { written: false, reason: "missing_ids" };
  }
  const rawCaseId = String(snapshot.case_id);
  const rawRunId = normalizeRunIdForKey(snapshot.run_id);
  const caseId = safeToken(rawCaseId);
  const runId = safeToken(rawRunId);
  const sig = String(snapshot.content_sig || "");
  const idxPath = path.join(dataDir, "run_provenance_index.jsonl");
  const caseRunKey = `${rawCaseId}::${rawRunId}`;
  let existingCache = null;
  let existingRow = null;
  try {
    existingCache = loadIndexCache(idxPath);
    existingRow = existingCache.byCaseRun?.get(caseRunKey) || null;
    if (existingRow && sig && existingRow.content_sig === sig) {
      return { written: false, reason: "duplicate_sig" };
    }
    const caseSigs = existingCache.sigsByCase.get(rawCaseId);
    if (!existingRow && sig && caseSigs && caseSigs.has(sig)) {
      return { written: false, reason: "duplicate_sig" };
    }
  } catch {}

  const finiteOrNull = (v) => (v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v)) ? Number(v) : null);
  const record = {
    schema_version: "1.0",
    case_id: rawCaseId,
    run_id: rawRunId,
    content_sig: sig,
    recorded_at_ms: Number(snapshot.recorded_at_ms || Date.now()),
    complexity: snapshot.complexity || classifyComplexityTier({
      particles: snapshot.particles_or_zones,
      groups: snapshot.groups_count,
    }),
    particles_or_zones: Number(snapshot.particles_or_zones || 0),
    groups_count: Number(snapshot.groups_count || 0),
    threads: finiteOrNull(snapshot.threads),
    solve_sec: finiteOrNull(snapshot.solve_sec),
    wall_union_ms: finiteOrNull(snapshot.wall_union_ms) ?? 0,
    first_pass_rate: finiteOrNull(snapshot.first_pass_rate),
    rework_count: Number(snapshot.rework_count || 0),
    effective_solve_pct: finiteOrNull(snapshot.effective_solve_pct),
    lint_intercept_rate: finiteOrNull(snapshot.lint_intercept_rate),
    avg_ttft_s: finiteOrNull(snapshot.avg_ttft_s),
    avg_tokens_per_turn: finiteOrNull(snapshot.avg_tokens_per_turn),
    module_samples: Array.isArray(snapshot.module_samples) ? snapshot.module_samples.slice(0, 14) : [],
  };

  try {
    const runFile = path.join(dataDir, "runs", caseId, `${runId}.json`);
    atomicWriteJson(runFile, record);
    if (existingRow && existingCache) {
      // C1 idempotent in-place upsert for same (case_id, run_id) — prevents polling pollution!
      const nextRecords = existingCache.records.filter((r) => `${r.case_id}::${normalizeRunIdForKey(r.run_id)}` !== caseRunKey);
      nextRecords.push(record);
      rewriteIndexAtomic(idxPath, nextRecords);
      return { written: true, upserted: true, path: runFile };
    }
    fsSync.mkdirSync(path.dirname(idxPath), { recursive: true });
    fsSync.appendFileSync(idxPath, JSON.stringify(record) + "\n", { encoding: "utf8" });
    const prev = indexCache.get(idxPath);
    if (prev) {
      prev.records.push(record);
      prev.lines += 1;
      prev.byCaseRun?.set(caseRunKey, record);
      if (sig) {
        if (!prev.sigsByCase.has(record.case_id)) prev.sigsByCase.set(record.case_id, new Set());
        prev.sigsByCase.get(record.case_id).add(sig);
      }
      const st = fsSync.statSync(idxPath);
      prev.mtimeMs = st.mtimeMs;
      prev.size = st.size;
      if (prev.lines > INDEX_MAX_LINES) {
        rewriteIndexAtomic(idxPath, prev.records);
      }
    }
    return { written: true, upserted: false, path: runFile };
  } catch (e) {
    return { written: false, reason: String(e?.message || e).slice(0, 80) };
  }
}

function roundNum(v, digits = 2) {
  if (v == null || !Number.isFinite(Number(v))) return null;
  const f = 10 ** digits;
  return Math.round(Number(v) * f) / f;
}

function deltaNum(n, p, digits = 2) {
  if (n == null || p == null || !Number.isFinite(Number(n)) || !Number.isFinite(Number(p))) return null;
  return roundNum(Number(n) - Number(p), digits);
}

export function diffRunComparison(runN, runPrev) {
  if (!runN) return null;
  const effN = {
    first_pass_rate: runN.first_pass_rate ?? null,
    rework_count: Number(runN.rework_count || 0),
    effective_solve_pct: runN.effective_solve_pct ?? null,
    lint_intercept_rate: runN.lint_intercept_rate ?? null,
    avg_ttft_s: runN.avg_ttft_s ?? null,
    avg_tokens_per_turn: runN.avg_tokens_per_turn ?? null,
    wall_union_s: roundNum((runN.wall_union_ms || 0) / 1000, 1),
  };
  const scaleN = {
    complexity: runN.complexity || "unknown",
    particles_or_zones: Number(runN.particles_or_zones || 0),
    solve_sec: runN.solve_sec ?? null,
    threads: runN.threads ?? null,
    groups_count: Number(runN.groups_count || 0),
  };

  if (!runPrev) {
    return {
      case_id: runN.case_id,
      run_n: runN.run_id,
      run_prev: null,
      baseline_only: true,
      efficiency: { ...effN, first_pass_delta: null, rework_delta: null, effective_solve_delta: null, lint_delta: null, ttft_delta: null, tokens_delta: null },
      scale: { ...scaleN, particles_delta: null, solve_sec_delta: null, comparable_scale_note: "已记录第 1 轮基线，待第 2 轮产出跨轮次差分" },
    };
  }

  const sameComplexity = (runN.complexity || "unknown") === (runPrev.complexity || "unknown");
  const missingParticles = (runPrev.particles_or_zones === 0 && runN.particles_or_zones > 0) || (runN.particles_or_zones === 0 && runPrev.particles_or_zones > 0);
  const pRatio = runPrev.particles_or_zones > 0 && runN.particles_or_zones > 0
    ? Math.max(runN.particles_or_zones / runPrev.particles_or_zones, runPrev.particles_or_zones / runN.particles_or_zones)
    : 1;
  const scaleShiftNote = missingParticles
    ? "规模基线不完整（其中一轮未记录颗粒/单元数），请结合工况核对"
    : !sameComplexity || pRatio > 1.5
      ? `规模跨度变化（${runPrev.complexity || "?"} → ${runN.complexity || "?"}），请勿将求解秒数直接当作模型效率对比`
      : "同量级规模，效率指标可直接横向对比";

  return {
    case_id: runN.case_id,
    run_n: runN.run_id,
    run_prev: runPrev.run_id,
    baseline_only: false,
    efficiency: {
      ...effN,
      first_pass_delta: deltaNum(runN.first_pass_rate, runPrev.first_pass_rate, 3),
      rework_delta: deltaNum(runN.rework_count, runPrev.rework_count, 0),
      effective_solve_delta: deltaNum(runN.effective_solve_pct, runPrev.effective_solve_pct, 1),
      lint_delta: deltaNum(runN.lint_intercept_rate, runPrev.lint_intercept_rate, 3),
      ttft_delta: deltaNum(runN.avg_ttft_s, runPrev.avg_ttft_s, 2),
      tokens_delta: deltaNum(runN.avg_tokens_per_turn, runPrev.avg_tokens_per_turn, 0),
    },
    scale: {
      ...scaleN,
      particles_delta: deltaNum(runN.particles_or_zones, runPrev.particles_or_zones, 0),
      solve_sec_delta: deltaNum(runN.solve_sec, runPrev.solve_sec, 1),
      comparable_scale_note: scaleShiftNote,
    },
  };
}

export function buildStratifiedModelMatrix(runs = []) {
  // Identify exact (case_id, module, complexity) cells that observed >= 2 distinct (model, effort) variants
  const pairVariantsByCell = new Map();
  for (const r of runs) {
    const cid = String(r.case_id || "");
    const cpx = String(r.complexity || "unknown");
    for (const s of Array.isArray(r.module_samples) ? r.module_samples : []) {
      const modRaw = String(s.module || "unknown");
      const mod = GEOLAB_MOD_TO_STAGE[modRaw.toUpperCase()] || modRaw;
      const model = String(s.model || "unknown");
      const effort = String(s.effort || "-");
      if (cpx !== "unknown" && model !== "unknown") {
        const pairCell = `${cid}||${mod}||${cpx}`;
        if (!pairVariantsByCell.has(pairCell)) pairVariantsByCell.set(pairCell, new Set());
        pairVariantsByCell.get(pairCell).add(`${model}::${effort}`);
      }
    }
  }

  // Strictly isolate Paired sub-buckets from Unpaired sub-buckets (never mix unpaired samples into Paired averages)
  const buckets = new Map();
  for (const r of runs) {
    const cid = String(r.case_id || "");
    const cpx = String(r.complexity || "unknown");
    const samples = Array.isArray(r.module_samples) ? r.module_samples : [];
    for (const s of samples) {
      const modRaw = String(s.module || "unknown");
      const mod = GEOLAB_MOD_TO_STAGE[modRaw.toUpperCase()] || modRaw;
      const model = String(s.model || "unknown");
      const effort = String(s.effort || "-");
      const pairCell = `${cid}||${mod}||${cpx}`;
      const isPairedSample = cpx !== "unknown" && model !== "unknown" && (pairVariantsByCell.get(pairCell)?.size || 0) >= 2;
      const pairing = isPairedSample ? "Paired" : "Unpaired";

      const bKey = `${mod}||${cpx}||${model}||${effort}||${pairing}`;
      if (!buckets.has(bKey)) {
        buckets.set(bKey, {
          module: mod,
          complexity: cpx,
          model,
          effort,
          pairing,
          cases: new Set(),
          samples: 0,
          ttft_sum: 0,
          ttft_n: 0,
          llm_sum: 0,
          llm_n: 0,
          tok_sum: 0,
          tok_n: 0,
          wall_sum: 0,
          wall_intervals: [],
          first_pass_hits: 0,
          rework_hits: 0,
        });
      }
      const b = buckets.get(bKey);
      b.cases.add(cid);
      b.samples += 1;
      const isFiniteVal = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v));
      if (isFiniteVal(s.ttft_s)) { b.ttft_sum += Number(s.ttft_s); b.ttft_n += 1; }
      if (isFiniteVal(s.llm_total_s)) { b.llm_sum += Number(s.llm_total_s); b.llm_n += 1; }
      if (isFiniteVal(s.tokens)) { b.tok_sum += Number(s.tokens); b.tok_n += 1; }
      if (isFiniteVal(s.start_ms) && isFiniteVal(s.end_ms) && Number(s.end_ms) > Number(s.start_ms)) {
        b.wall_intervals.push([Number(s.start_ms), Number(s.end_ms)]);
      } else if (isFiniteVal(s.wall_ms)) {
        b.wall_sum += Number(s.wall_ms);
      }
      if (s.first_pass) b.first_pass_hits += 1;
      if (s.reworked) b.rework_hits += 1;
    }
  }

  const out = [];
  for (const b of buckets.values()) {
    const isPaired = b.pairing === "Paired";
    const wallUnionMs = b.wall_intervals.length > 0 ? computeIntervalUnionMs(b.wall_intervals) : b.wall_sum;
    out.push({
      module: b.module,
      complexity: b.complexity,
      model: b.model,
      effort: b.effort,
      samples: b.samples,
      case_count: b.cases.size,
      avg_ttft_s: b.ttft_n ? roundNum(b.ttft_sum / b.ttft_n, 2) : null,
      avg_llm_total_s: b.llm_n ? roundNum(b.llm_sum / b.llm_n, 2) : null,
      avg_tokens: b.tok_n ? Math.round(b.tok_sum / b.tok_n) : null,
      wall_union_s: roundNum(wallUnionMs / 1000, 1),
      first_pass_rate: roundNum(b.first_pass_hits / Math.max(1, b.samples), 2),
      rework_rate: roundNum(b.rework_hits / Math.max(1, b.samples), 2),
      pairing: b.pairing,
      confound_warning: isPaired ? "" : "跨算例观察，存在算例难度混淆（勿直接排名）",
    });
  }
  out.sort((a, b) => (a.pairing === b.pairing ? b.samples - a.samples : a.pairing === "Paired" ? -1 : 1));
  return out;
}

export function buildProvenanceSummary(dataDir = defaultProvenanceDir()) {
  const runs = loadAllRunSnapshots(dataDir, { limit: 120 });
  const byCase = new Map();
  for (const r of runs) {
    if (!byCase.has(r.case_id)) byCase.set(r.case_id, []);
    byCase.get(r.case_id).push(r);
  }

  const caseDiffs = [];
  for (const [, list] of byCase.entries()) {
    list.sort((a, b) => (a.recorded_at_ms || 0) - (b.recorded_at_ms || 0));
    const runN = list[list.length - 1];
    let runPrev = null;
    for (let i = list.length - 2; i >= 0; i--) {
      const cand = list[i];
      if (cand.run_id !== runN.run_id && (!runN.content_sig || cand.content_sig !== runN.content_sig)) {
        runPrev = cand;
        break;
      }
    }
    const diff = diffRunComparison(runN, runPrev);
    if (diff) caseDiffs.push({ ...diff, recorded_at_ms: runN.recorded_at_ms || 0 });
  }
  caseDiffs.sort((a, b) => (b.baseline_only !== a.baseline_only ? (a.baseline_only ? 1 : -1) : b.recorded_at_ms - a.recorded_at_ms));

  const stratifiedAll = buildStratifiedModelMatrix(runs);
  const pairedCount = stratifiedAll.filter((x) => x.pairing === "Paired").length;
  const unpairedCount = stratifiedAll.filter((x) => x.pairing === "Unpaired").length;

  return {
    total_runs: runs.length,
    total_cases: byCase.size,
    latest_diff: caseDiffs[0] || null,
    case_diffs: caseDiffs.slice(0, 8),
    stratified_matrix: stratifiedAll.slice(0, 24),
    paired_count: pairedCount,
    unpaired_count: unpairedCount,
  };
}
