import fsSync from "node:fs";
import path from "node:path";
import { performance } from "node:perf_hooks";
import { pathToFileURL } from "node:url";
import { buildCodexTraceTimeline, CODEX_ROOT_ID_RE } from "./codex-sessions.mjs";

export const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const SAFE_TOOL_NAME_RE = /^[a-z][a-z0-9_]{1,40}$/;
export const CALL_ID_RE = /^(?:call|fc)_[A-Za-z0-9_-]{4,64}$/;
export const SIM_ROOT_HINT_RE = /(?:itasca|geolab|flac|pfc|3dec|udec|dfn|割理|煤岩|仿真|煤柱|算例|复现|标定|\b(?:V\d{2}[a-z]?|S\d{2}[a-z]?|CMP_[A-Za-z0-9_]+|SMOKE_[A-Za-z0-9_]+)\b)/i;

const CASE_HINT_EXTRACT_RE = /\b(?:CMP_[A-Za-z0-9_]+|SMOKE_[A-Za-z0-9_]+|[VS]\d{2}[a-z]?_[A-Za-z0-9_]+|[VS]\d{2}[a-z]?)\b/gi;

export function extractCaseHintsFromText(text, limit = 4) {
  const out = [];
  const seen = new Set();
  const s = String(text || "");
  if (!s) return out;
  for (const m of s.matchAll(CASE_HINT_EXTRACT_RE)) {
    const raw = m[0];
    const key = raw.toUpperCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(raw);
    if (out.length >= limit) break;
  }
  return out;
}

/** Enumerate recent conversation DB files, guarding uncommitted WAL-without-SHM. */
export function scanConversationCandidates(convDir, { cutoffMs = 0, limit = 96 } = {}) {
  const files = [];
  let skippedWalNoShm = 0;
  try {
    for (const ent of fsSync.readdirSync(convDir, { withFileTypes: true })) {
      if (!ent.isFile() || !ent.name.endsWith(".db")) continue;
      const cid = ent.name.slice(0, -3);
      if (!UUID_RE.test(cid)) continue;
      const dbPath = path.join(convDir, ent.name);
      try {
        const st = fsSync.statSync(dbPath);
        let mt = st.mtimeMs;
        let walSize = 0;
        try {
          const wst = fsSync.statSync(`${dbPath}-wal`);
          walSize = wst.size;
          if (wst.mtimeMs > mt) mt = wst.mtimeMs;
        } catch {}
        if (cutoffMs > 0 && mt < cutoffMs) continue;
        if (walSize > 0 && !fsSync.existsSync(`${dbPath}-shm`)) {
          skippedWalNoShm++;
          continue;
        }
        files.push({ cid, dbPath, mtimeMs: mt, hasWal: walSize > 0 });
      } catch {}
    }
  } catch (e) {
    return { files: [], skippedWalNoShm, error: String(e?.message || e).slice(0, 120) };
  }
  files.sort((a, b) => (b.hasWal ? 1 : 0) - (a.hasWal ? 1 : 0) || b.mtimeMs - a.mtimeMs);
  return { files: limit > 0 ? files.slice(0, limit) : files, skippedWalNoShm, error: "" };
}

const TRACE_MAX_BYTES = 220 * 1024;
const CONV_SCAN_WINDOW_MS = 7 * 24 * 3600 * 1000;

export function toNodeBuffer(val) {
  if (!val) return null;
  if (Buffer.isBuffer(val)) return val;
  if (val instanceof Uint8Array) return Buffer.from(val.buffer, val.byteOffset, val.byteLength);
  return null;
}

export function sanitizeAgentText(raw, maxLen = 96) {
  return String(raw || "")
    .replace(/[\r\n\t]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, maxLen);
}

export function decodeProtoFields(buf, { skipLargeOver = 0, onlyField = 0 } = {}) {
  const b = toNodeBuffer(buf);
  if (!b || b.length === 0) return [];
  const out = [];
  let i = 0;
  const n = b.length;
  while (i < n) {
    let tag = 0;
    let shift = 0;
    while (i < n && shift < 35) {
      const byte = b[i++];
      tag |= (byte & 0x7f) << shift;
      if (!(byte & 0x80)) break;
      shift += 7;
    }
    const fnum = tag >>> 3;
    const wtype = tag & 7;
    if (fnum <= 0) break;
    if (wtype === 0) {
      let v = 0n;
      let s = 0n;
      while (i < n && s < 70n) {
        const byte = b[i++];
        v |= BigInt(byte & 0x7f) << s;
        if (!(byte & 0x80)) break;
        s += 7n;
      }
      if (!onlyField || fnum === onlyField) out.push([fnum, 0, v]);
    } else if (wtype === 2) {
      let ln = 0;
      let s = 0;
      while (i < n && s < 35) {
        const byte = b[i++];
        ln |= (byte & 0x7f) << s;
        if (!(byte & 0x80)) break;
        s += 7;
      }
      if (ln < 0 || i + ln > n) break;
      const skip = (onlyField && fnum !== onlyField) || (skipLargeOver > 0 && ln > skipLargeOver);
      if (!skip) out.push([fnum, 2, b.subarray(i, i + ln)]);
      i += ln;
      if (onlyField && fnum === onlyField) break;
    } else if (wtype === 5) {
      if (i + 4 > n) break;
      i += 4;
    } else if (wtype === 1) {
      if (i + 8 > n) break;
      i += 8;
    } else {
      break;
    }
  }
  return out;
}

export function decodeValidUtf8(buf) {
  const b = toNodeBuffer(buf);
  if (!b || b.length === 0) return null;
  const s = b.toString("utf8");
  if (s.includes("\uFFFD")) return null;
  for (let k = 0; k < s.length; k++) {
    const code = s.charCodeAt(k);
    if (code < 32 && code !== 9 && code !== 10 && code !== 13) return null;
  }
  return s;
}

export function collectProtoStrings(buf, depth = 0, out = []) {
  if (depth > 4 || out.length >= 48) return out;
  for (const [, wt, val] of decodeProtoFields(buf)) {
    if (wt !== 2 || !val || val.length === 0) continue;
    const s = decodeValidUtf8(val);
    if (s !== null) {
      out.push(s);
      if (out.length >= 48) break;
    } else if (depth < 4 && val.length >= 2) {
      collectProtoStrings(val, depth + 1, out);
    }
  }
  return out;
}

function tryDecodeRawVarint(buf) {
  const b = toNodeBuffer(buf);
  if (!b || b.length < 4 || b.length > 9) return null;
  let v = 0n;
  let s = 0n;
  let i = 0;
  while (i < b.length && s < 70n) {
    const byte = b[i++];
    v |= BigInt(byte & 0x7f) << s;
    if (!(byte & 0x80)) break;
    s += 7n;
  }
  if (i !== b.length) return null;
  return v;
}

export function decodeTimestampMs(buf) {
  const b = toNodeBuffer(buf);
  if (!b || b.length === 0) return 0;
  const fields = decodeProtoFields(b);
  let sec = 0n;
  let nanos = 0n;
  let foundStruct = false;
  for (const [f, wt, val] of fields) {
    if (wt === 0 && f === 1 && val > 1700000000n && val < 2500000000n) {
      sec = val;
      foundStruct = true;
    } else if (wt === 0 && f === 2 && val >= 0n && val < 1000000000n) {
      nanos = val;
    }
  }
  if (foundStruct) {
    return Number(sec) * 1000 + Math.round(Number(nanos) / 1e6);
  }
  const rawV = tryDecodeRawVarint(b);
  if (rawV !== null && rawV > 1700000000n && rawV < 2500000000n) {
    return Number(rawV) * 1000;
  }
  return 0;
}

export function collectMaxProtoTimestamp(buf, depth = 0) {
  if (depth > 3 || !buf) return 0;
  const directMs = decodeTimestampMs(buf);
  let best = directMs > 0 ? Math.floor(directMs / 1000) : 0;
  for (const [, wt, val] of decodeProtoFields(buf)) {
    if (wt === 0 && val > 1700000000n && val < 2500000000n) {
      const sec = Number(val);
      if (sec > best) best = sec;
    } else if (wt === 2 && depth < 3 && val.length >= 2 && val.length <= 240) {
      const sub = collectMaxProtoTimestamp(val, depth + 1);
      if (sub > best) best = sub;
    }
  }
  return best;
}

export function parseStepTimestamps(metaBuf) {
  const b = toNodeBuffer(metaBuf);
  if (!b || b.length === 0) return { start_ts_ms: 0, end_ts_ms: 0 };
  let tsStart = 0;
  let ts8 = 0;
  let ts7 = 0;
  let ts6 = 0;
  let ts32 = 0;
  let maxAny = 0;
  for (const [fnum, wt, val] of decodeProtoFields(b)) {
    if (wt !== 2 || !val || val.length > 64) continue;
    const ms = decodeTimestampMs(val);
    if (ms <= 0) continue;
    if (ms > maxAny) maxAny = ms;
    if (fnum === 1 && (!tsStart || ms < tsStart)) tsStart = ms;
    else if (fnum === 8) ts8 = ms;
    else if (fnum === 7) ts7 = ms;
    else if (fnum === 6) ts6 = ms;
    else if (fnum === 32) ts32 = ms;
  }
  const start = tsStart || ts6 || maxAny || 0;
  const endCandidate = ts8 || ts7 || ts32 || maxAny || start;
  const end = endCandidate >= start ? endCandidate : start;
  return { start_ts_ms: start, end_ts_ms: end };
}

export function decodeDurationSec(buf) {
  const b = toNodeBuffer(buf);
  if (!b || b.length === 0) return 0;
  let sec = 0;
  let nanos = 0;
  for (const [fnum, wt, val] of decodeProtoFields(b)) {
    if (wt !== 0) continue;
    if (fnum === 1) sec = Number(val);
    else if (fnum === 2) nanos = Number(val);
  }
  return Math.round((sec + nanos / 1e9) * 10000) / 10000;
}

export function parseModelEffort(rawLabel) {
  const clean = sanitizeAgentText(rawLabel || "", 80);
  if (!clean) return { label: "", model: "", effort: "" };
  const m = clean.match(/^(.+?)\s*\(([^()]{1,24})\)\s*$/);
  if (m) {
    return {
      label: clean,
      model: sanitizeAgentText(m[1], 56),
      effort: sanitizeAgentText(m[2], 24),
    };
  }
  return { label: clean, model: clean, effort: "" };
}

export function decodeGenMetadataRow(idx, dataBuf) {
  const b = toNodeBuffer(dataBuf);
  if (!b || b.length === 0) return null;
  const f1Entry = decodeProtoFields(b, { onlyField: 1 }).find(([f, wt]) => f === 1 && wt === 2);
  let fields = f1Entry ? decodeProtoFields(f1Entry[2], { skipLargeOver: 65536 }) : [];
  const hasTelemetry = (fl) => fl.some(([f]) => f === 21 || f === 19 || f === 11 || f === 12 || f === 4);
  if (!hasTelemetry(fields)) {
    fields = decodeProtoFields(b, { skipLargeOver: 65536 });
  }
  if (!hasTelemetry(fields)) return null;

  let rawModel = "";
  let modelSlug = "";
  let lastStepIndex = null;
  let cascadeId = "";
  let parentCascadeId = "";
  let rootCascadeId = "";
  let subagentType = "";
  let ttftSec = 0;
  let streamSec = 0;
  const tokens = {
    input_uncached: 0,
    input_cached: 0,
    output: 0,
    thinking: 0,
    total_out: 0,
  };

  for (const [fnum, wt, val] of fields) {
    if (fnum === 21 && wt === 2) {
      const s = decodeValidUtf8(val);
      if (s) rawModel = s;
    } else if (fnum === 19 && wt === 2) {
      const s = decodeValidUtf8(val);
      if (s) modelSlug = sanitizeAgentText(s, 48);
    } else if (fnum === 20) {
      if (wt === 0) {
        lastStepIndex = Number(val);
      } else if (wt === 2 && val.length <= 240) {
        const kv = decodeProtoFields(val);
        let k = "";
        let v = "";
        for (const [sf, swt, sval] of kv) {
          if (swt === 2) {
            const s = decodeValidUtf8(sval);
            if (s !== null) {
              if (sf === 1) k = s;
              else if (sf === 2) v = s;
            }
          }
        }
        if (k === "last_step_index" && /^\d+$/.test(v)) lastStepIndex = Number(v);
        else if (k === "cascade_id" && UUID_RE.test(v)) cascadeId = v;
        else if (k === "parent_cascade_id" && UUID_RE.test(v)) parentCascadeId = v;
        else if (k === "root_cascade_id" && UUID_RE.test(v)) rootCascadeId = v;
        else if (k === "subagent_type") subagentType = sanitizeAgentText(v, 36);
      }
    } else if (fnum === 11 && wt === 2) {
      ttftSec = decodeDurationSec(val);
    } else if (fnum === 12 && wt === 2) {
      streamSec = decodeDurationSec(val);
    } else if (fnum === 4 && wt === 2) {
      for (const [tf, twt, tval] of decodeProtoFields(val)) {
        if (twt !== 0) continue;
        const n = Number(tval);
        if (tf === 2) tokens.input_uncached = n;
        else if (tf === 3) tokens.total_out = n;
        else if (tf === 5) tokens.input_cached = n;
        else if (tf === 9) tokens.output = n;
        else if (tf === 10) tokens.thinking = n;
      }
    }
  }
  if (!tokens.total_out && (tokens.output || tokens.thinking)) {
    tokens.total_out = tokens.output + tokens.thinking;
  }
  const parsedModel = parseModelEffort(rawModel || modelSlug);
  const llmTotalSec = Math.round((ttftSec + streamSec) * 10000) / 10000;
  return {
    turn_idx: Number(idx),
    last_step_index: lastStepIndex,
    model_label: parsedModel.label,
    model: parsedModel.model,
    effort: parsedModel.effort,
    model_slug: modelSlug,
    ttft_s: ttftSec,
    stream_s: streamSec,
    llm_total_s: llmTotalSec,
    tokens,
    cascade_id: cascadeId,
    parent_cascade_id: parentCascadeId,
    root_cascade_id: rootCascadeId,
    subagent_type: subagentType,
  };
}

export function parseTrajectoryMetadataBlob(blob) {
  const b = toNodeBuffer(blob);
  if (!b || b.length === 0) return { unknownSchema: true };
  let initId = "";
  let parentId = "";
  let rootId = "";
  let projectId = "";
  let typeName = "";
  let role = "";
  let modelOpt = "";

  for (const [fnum, wt, val] of decodeProtoFields(b)) {
    if (wt !== 2 || !val || val.length === 0) continue;
    if (fnum === 3 || fnum === 5 || fnum === 6 || fnum === 18) {
      const s = decodeValidUtf8(val);
      if (!s) continue;
      if (fnum === 3 && UUID_RE.test(s)) initId = s;
      else if (fnum === 5 && UUID_RE.test(s)) parentId = s;
      else if (fnum === 6 && UUID_RE.test(s)) rootId = s;
      else if (fnum === 18 && s.length <= 160) projectId = s;
    } else if (fnum >= 8 && fnum <= 15 && !role) {
      const sub = decodeProtoFields(val);
      let s1 = "";
      let s2 = "";
      let s12 = "";
      for (const [sf, swt, sval] of sub) {
        if (swt !== 2 || !sval || sval.length > 180) continue;
        const txt = decodeValidUtf8(sval);
        if (!txt) continue;
        if (sf === 1 && /^[A-Za-z0-9_-]{1,40}$/.test(txt)) s1 = txt;
        else if (sf === 2 && txt.length >= 2 && txt.length <= 96) s2 = txt;
        else if (sf === 12 && txt.length <= 32) s12 = txt;
      }
      if (s1 && s2) {
        typeName = s1;
        role = sanitizeAgentText(s2, 64);
        modelOpt = sanitizeAgentText(s12, 24);
      }
    }
  }
  const known = Boolean(initId || parentId || rootId || projectId || role);
  return {
    unknownSchema: !known,
    initId,
    parentId,
    rootId,
    typeName,
    role,
    modelOpt,
  };
}

export function parseToolCallStep(payBuf) {
  const strs = collectProtoStrings(payBuf);
  let callId = "";
  let toolName = "";
  let argsObj = null;
  for (const s of strs) {
    if (!callId && CALL_ID_RE.test(s)) {
      callId = s;
      continue;
    }
    if (callId && !toolName && SAFE_TOOL_NAME_RE.test(s)) {
      toolName = s;
      continue;
    }
    if (toolName && !argsObj && s.startsWith("{") && s.endsWith("}")) {
      try {
        const parsed = JSON.parse(s);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) argsObj = parsed;
      } catch {}
      break;
    }
  }
  if (!callId || !toolName || !argsObj) return null;

  if (toolName === "update_focus") {
    return { kind: "focus", callId, toolName, focus: sanitizeAgentText(argsObj.focus || "", 110), caseHintText: String(argsObj.focus || "") };
  }
  if (toolName === "update_steps" && Array.isArray(argsObj.steps)) {
    const allowed = new Set(["pending", "in_progress", "done", "skipped", "failed"]);
    const steps = argsObj.steps.slice(0, 12).map((st) => ({
      title: sanitizeAgentText(st?.title || "", 68),
      status: allowed.has(String(st?.status || "")) ? String(st.status) : "pending",
    })).filter((st) => st.title);
    return { kind: "steps", callId, toolName, steps, caseHintText: steps.map((x) => x.title).join(" ") };
  }
  if (toolName === "schedule") {
    const sum = argsObj.CronExpression
      ? `cron ${sanitizeAgentText(argsObj.CronExpression, 24)}`
      : argsObj.DurationSeconds != null
        ? `timer ${Number(argsObj.DurationSeconds) || 0}s`
        : "schedule";
    return {
      kind: "schedule",
      callId,
      toolName,
      summary: sum,
      scheduleMeta: {
        cron: argsObj.CronExpression ? sanitizeAgentText(argsObj.CronExpression, 32) : "",
        duration_s: argsObj.DurationSeconds != null ? Number(argsObj.DurationSeconds) || 0 : null,
        is_daemon: Boolean(argsObj.IsDaemon),
        timer_condition: argsObj.TimerCondition ? sanitizeAgentText(argsObj.TimerCondition, 36) : "",
      },
      caseHintText: "",
    };
  }
  if (toolName === "call_mcp_tool") {
    const srv = sanitizeAgentText(argsObj.ServerName || "", 24);
    const tn = sanitizeAgentText(argsObj.ToolName || "", 28);
    const act = sanitizeAgentText(argsObj.Arguments?.action || "", 20);
    const cid = sanitizeAgentText(argsObj.Arguments?.case_id || "", 36);
    return {
      kind: "tool",
      callId,
      toolName,
      summary: [srv, tn, act, cid].filter(Boolean).join(" · ").slice(0, 80),
      caseHintText: cid,
    };
  }
  if (toolName === "invoke_subagent") {
    const tn = sanitizeAgentText(argsObj.TypeName || "", 20);
    const role = sanitizeAgentText(argsObj.Role || "", 44);
    const modelArg = sanitizeAgentText(argsObj.Model || "", 20);
    return {
      kind: "subagent_spawn",
      callId,
      toolName,
      summary: [tn, role, modelArg].filter(Boolean).join(" · ").slice(0, 80),
      caseHintText: "",
    };
  }
  if (toolName === "run_command") {
    return {
      kind: "tool",
      callId,
      toolName,
      summary: sanitizeAgentText(argsObj.toolSummary || "", 72) || "执行终端命令",
      caseHintText: "",
    };
  }
  if (toolName === "read_file" || toolName === "edit_file" || toolName === "write_file") {
    const baseName = argsObj.Path ? path.basename(String(argsObj.Path)) : "";
    return {
      kind: "tool",
      callId,
      toolName,
      summary: sanitizeAgentText(baseName, 64) || toolName,
      caseHintText: String(argsObj.Path || "").slice(0, 200),
    };
  }
  if (toolName === "send_message") {
    return { kind: "tool", callId, toolName, summary: "发送子代理协同消息", caseHintText: "" };
  }
  return {
    kind: "tool",
    callId,
    toolName,
    summary: sanitizeAgentText(argsObj.toolSummary || argsObj.focus || argsObj.query || "", 72) || toolName,
    caseHintText: "",
  };
}

export function safeOpenReadonlyConvDb(dbPath, DatabaseSyncCtor) {
  if (!DatabaseSyncCtor) return { db: null, skippedReason: "sqlite_unavailable" };
  try {
    const walPath = `${dbPath}-wal`;
    const shmPath = `${dbPath}-shm`;
    let walSize = 0;
    try {
      walSize = fsSync.statSync(walPath).size;
    } catch {}
    const hasShm = fsSync.existsSync(shmPath);
    // Safety gate: never open a WAL-mode DB read-only if it has uncommitted WAL without -shm
    if (walSize > 0 && !hasShm) {
      return { db: null, skippedReason: "wal_no_shm" };
    }
    // When no -shm exists (cleanly closed WAL or rollback DB), force immutable=1 so SQLite never creates -wal/-shm
    const target = hasShm ? dbPath : `${pathToFileURL(path.resolve(dbPath)).href}?immutable=1`;
    const db = new DatabaseSyncCtor(target, { readOnly: true });
    if (hasShm) {
      try {
        db.exec("PRAGMA busy_timeout = 80;");
      } catch {}
    }
    return { db, skippedReason: "" };
  } catch {
    return { db: null, skippedReason: "open_error" };
  }
}

export function hasTable(db, tableName) {
  try {
    const row = db.prepare("SELECT 1 AS ok FROM sqlite_master WHERE type='table' AND name=?").get(tableName);
    return Boolean(row?.ok);
  } catch {
    return false;
  }
}

export function readDbGenSummary(db) {
  if (!db || !hasTable(db, "gen_metadata")) return null;
  try {
    const rows = db.prepare("SELECT idx, data FROM gen_metadata ORDER BY idx ASC LIMIT 240").all();
    if (!rows.length) return null;
    let latest = null;
    let ttftSum = 0;
    let ttftN = 0;
    let llmSum = 0;
    let llmN = 0;
    let tokSum = 0;
    let tokN = 0;
    let decodedCount = 0;
    for (const row of rows) {
      if (!row?.data) continue;
      const g = decodeGenMetadataRow(row.idx, row.data);
      if (!g) continue;
      latest = g;
      decodedCount += 1;
      if (Number.isFinite(g.ttft_s) && g.ttft_s > 0) {
        ttftSum += g.ttft_s;
        ttftN += 1;
      }
      if (Number.isFinite(g.llm_total_s) && g.llm_total_s > 0) {
        llmSum += g.llm_total_s;
        llmN += 1;
      }
      const turnTokens =
        (Number(g.tokens?.input_uncached) || 0) +
        (Number(g.tokens?.input_cached) || 0) +
        (Number(g.tokens?.total_out) || 0);
      if (turnTokens > 0) {
        tokSum += turnTokens;
        tokN += 1;
      }
    }
    if (!latest) return null;
    return {
      current_model: latest.model,
      current_effort: latest.effort,
      current_model_label: latest.model_label,
      turn_count: decodedCount,
      avg_ttft_s: ttftN > 0 ? Math.round((ttftSum / ttftN) * 100) / 100 : null,
      avg_llm_total_s: llmN > 0 ? Math.round((llmSum / llmN) * 100) / 100 : null,
      avg_tokens_per_turn: tokN > 0 ? Math.round(tokSum / tokN) : null,
      total_tokens: tokSum,
    };
  } catch {
    return null;
  }
}

export function formatAgeLabel(ageSec) {
  if (ageSec < 8) return "刚刚";
  if (ageSec < 60) return `${ageSec}s前`;
  if (ageSec < 3600) return `${Math.floor(ageSec / 60)}m前`;
  return `${Math.floor(ageSec / 3600)}h前`;
}

export function readAnnotationTitle(agyDataDir, cid) {
  try {
    const p = path.join(agyDataDir, "annotations", `${cid}.pbtxt`);
    const txt = fsSync.readFileSync(p, "utf8");
    const m = txt.match(/title:"((?:[^"\\]|\\.)*)"/);
    if (!m) return "";
    return sanitizeAgentText(m[1].replace(/\\"/g, '"').replace(/\\\\/g, "\\"), 72);
  } catch {
    return "";
  }
}

export function extractCaseShortCode(caseId) {
  const parts = String(caseId || "").trim().split("_").filter(Boolean);
  if (!parts.length) return "";
  if (/^[VS]\d{2}[a-z]?$/i.test(parts[0])) return parts[0];
  const embedded = parts.find((p) => /^[VS]\d{2}[a-z]?$/i.test(p));
  if (embedded) return embedded;
  if (/^(?:CMP|SMOKE)$/i.test(parts[0]) && parts.length > 1) return parts[1];
  return parts[0];
}

export function matchesCaseHint(text, caseId, caseShort) {
  if (!text) return false;
  if (caseId && text.includes(caseId)) return true;
  if (caseShort && caseShort.length >= 2) {
    const escaped = caseShort.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    if (new RegExp(`(?:^|[^A-Za-z0-9])${escaped}(?:[^A-Za-z0-9]|$)`, "i").test(text)) return true;
  }
  return false;
}

export function computeClockOffsetMs(tReqStartMs, tReqEndMs, serverEpochMs) {
  const s = Number(serverEpochMs);
  const t0 = Number(tReqStartMs);
  const t1 = Number(tReqEndMs);
  if (!Number.isFinite(s) || s <= 0 || !Number.isFinite(t0) || !Number.isFinite(t1)) return null;
  const mid = (t0 + t1) / 2;
  return Math.round(s - mid);
}

export function normalizeRemoteGeolabModule(sp) {
  const validMods = new Set(["M1", "M2", "M3", "M4", "M5", "M6", "M7"]);
  const stageMap = {
    prompt: "M1",
    prompts: "M1",
    theory: "M2",
    code: "M3",
    verify: "M3",
    monitor: "M4",
    solve: "M4",
    plot: "M5",
    render: "M5",
    history: "M6",
    rsi: "M6",
    post_processing: "M7",
    "post-processing": "M7",
    closeout: "M7",
  };
  for (const raw of [sp?.geolab_module, sp?.module_stage]) {
    if (raw == null) continue;
    const s = String(raw).trim();
    if (!s) continue;
    const up = s.toUpperCase();
    if (validMods.has(up)) return up;
    const mapped = stageMap[s.toLowerCase()];
    if (mapped) return mapped;
    if (/(?:flac|pfc|3dec|udec|smoke|phase\d*|trial)/i.test(s)) return "M4";
  }
  const ph = String(sp?.phase || "").toLowerCase();
  if (ph.includes("render") || ph.includes("plot")) return "M5";
  if (ph.includes("closeout")) return "M7";
  if (ph.includes("verify") || ph.includes("lint")) return "M3";
  if (ph.includes("solve") || ph.includes("specimen") || ph.includes("bonding") || ph.includes("precond") || ph.includes("extract")) return "M4";
  return "";
}

export function calibrateRemoteSpans(spans, clockOffsetMs) {
  if (!Array.isArray(spans)) return [];
  const hasOffset = clockOffsetMs !== null && clockOffsetMs !== undefined && Number.isFinite(Number(clockOffsetMs));
  const off = hasOffset ? Number(clockOffsetMs) : 0;
  return spans.map((sp) => {
    const geolabModule = normalizeRemoteGeolabModule(sp);
    const st = Number(sp?.start_epoch_ms);
    const dur = Number(sp?.duration_ms || 0);
    const enRaw = Number(sp?.end_epoch_ms);
    const en = Number.isFinite(enRaw) && enRaw > 0 ? enRaw : (Number.isFinite(st) ? st + dur : NaN);
    if (!Number.isFinite(st) || st <= 0) {
      return {
        ...sp,
        ...(geolabModule ? { geolab_module: geolabModule } : {}),
        calibrated_start_ms: null,
        calibrated_end_ms: null,
        clock_calibrated: false,
      };
    }
    return {
      ...sp,
      ...(geolabModule ? { geolab_module: geolabModule } : {}),
      calibrated_start_ms: hasOffset ? Math.round(st - off) : Math.round(st),
      calibrated_end_ms: hasOffset ? Math.round(en - off) : Math.round(en),
      clock_calibrated: hasOffset,
    };
  });
}

export function isGuardianLane(lane) {
  if (!lane || typeof lane !== "object") return false;
  const roleTxt = String(lane.role || "").trim();
  const typeTxt = String(lane.type_name || "").trim();
  const titleTxt = String(lane.title || "").trim();
  const allTxt = `${typeTxt} ${roleTxt} ${titleTxt}`;
  // Never misclassify UI/browser QA subagents (e.g. "Browser Verifier") as simulation sim_verifier guardian
  if ((typeTxt.toLowerCase() === "browser" || /\bbrowser\b/i.test(allTxt)) && !/(?:sim[_-]?verifier|督察)/i.test(allTxt)) {
    return false;
  }
  const guardRe = /(?:sim[_-]?verifier|guardian|verifier|patrol|督察|巡检|审查)/i;
  if (typeTxt.toLowerCase() === "main" || lane.is_sub === false) {
    return guardRe.test(roleTxt);
  }
  return guardRe.test(typeTxt) || guardRe.test(roleTxt) || guardRe.test(titleTxt);
}

export function narrateSpanZh(sp, _lane = null) {
  const tool = String(sp?.tool_name || sp?.kind || "").trim();
  const raw = sanitizeAgentText(sp?.summary || sp?.focus || "", 120);
  const low = raw.toLowerCase();
  const hasZh = (raw.match(/[\u4e00-\u9fff]/g) || []).length >= 4;
  const looksRawEnLeak = /(?:papers_ocr|itasca-geolab-v2\s*·|patrol\s+tick|s001_[0-9a-f]{6,}|_figure_map|content_list)/i.test(raw);

  if (hasZh && !looksRawEnLeak) {
    return {
      category: tool === "update_focus" ? "zh_focus" : "zh_custom",
      title_zh: raw,
      detail_zh: raw,
      badge_zh: tool === "update_focus" ? "阶段" : "执行",
      raw_summary: raw,
    };
  }

  if (sp?.kind === "schedule") {
    const isCron = low.includes("cron");
    return {
      category: "schedule",
      title_zh: isCron ? "启动定时常驻督察巡航" : "挂起等待异步求解回报",
      detail_zh: raw || "schedule",
      badge_zh: "巡航",
      raw_summary: raw,
    };
  }
  if (tool === "send_message") {
    return {
      category: "collab",
      title_zh: "向协同代理发送报验与纠偏消息",
      detail_zh: raw || "send_message",
      badge_zh: "协同",
      raw_summary: raw,
    };
  }
  if (tool === "call_mcp_tool") {
    if (low.includes("itasca_job")) {
      return { category: "patrol_poll", title_zh: "巡检模拟机作业队列与执行进度", detail_zh: raw, badge_zh: "巡检", raw_summary: raw };
    }
    if (low.includes("itasca_knowledge")) {
      return { category: "kb_lookup", title_zh: "检索 Itasca 知识库与本构参数参考", detail_zh: raw, badge_zh: "知识", raw_summary: raw };
    }
    if (low.includes("itasca_submit")) {
      return { category: "mcp_submit", title_zh: "提交模拟机数值求解作业", detail_zh: raw, badge_zh: "提交", raw_summary: raw };
    }
    if (low.includes("itasca_verify")) {
      return { category: "mcp_verify", title_zh: "执行静态探针与物理门禁预检", detail_zh: raw, badge_zh: "预检", raw_summary: raw };
    }
    if (low.includes("itasca_render")) {
      return { category: "mcp_render", title_zh: "执行原生云图与曲线渲染", detail_zh: raw, badge_zh: "渲染", raw_summary: raw };
    }
    if (low.includes("itasca_pipeline")) {
      return { category: "mcp_pipeline", title_zh: "推进自动化科研流水线阶段", detail_zh: raw, badge_zh: "流水线", raw_summary: raw };
    }
    if (low.includes("itasca_artifact")) {
      return { category: "mcp_artifact", title_zh: "读写或结案归档算例产物", detail_zh: raw, badge_zh: "产物", raw_summary: raw };
    }
  }
  if (tool === "list_resources" || tool === "read_resource") {
    return { category: "kb_lookup", title_zh: "检索 Itasca 知识库与能力目录资源", detail_zh: raw, badge_zh: "知识", raw_summary: raw };
  }
  if (/^(?:output\.txt|resource_\d+\.txt)$/i.test(raw)) {
    return { category: "temp_read", title_zh: "查阅上一步工具输出缓存", detail_zh: raw, badge_zh: "回读", raw_summary: raw };
  }
  if (/(?:s001_[0-9a-f]{6,}|s001_fig|paper_imgs|figure\s+images|_figure_map|copy.*image)/i.test(raw)) {
    return { category: "paper_figures", title_zh: "精读顶刊原文插图与图表数据", detail_zh: raw, badge_zh: "读图", raw_summary: raw };
  }
  if (/(?:write\s+paper_extraction)/i.test(raw)) {
    return { category: "paper_write", title_zh: "落盘论文参数结构化提取表", detail_zh: raw, badge_zh: "落盘", raw_summary: raw };
  }
  if (/(?:papers_ocr|paper\s+markdown|content_list|paper_extraction|rock_properties|condition_matrix|figure_routing|citation|ocr\s+listing)/i.test(raw)) {
    return { category: "paper_read", title_zh: "精读顶刊论文原文与参数表", detail_zh: raw, badge_zh: "文献", raw_summary: raw };
  }
  if (/(?:flow-01|flow-02|flow01|flow02|roadmap_ir|flow_archetypes|flow_primitives)/i.test(raw)) {
    return { category: "roadmap_flow", title_zh: "绘制并视觉核验技术路线图（FLOW-01/02）", detail_zh: raw, badge_zh: "路线图", raw_summary: raw };
  }
  if (/(?:darcy|imbibition|diffusivity|robin\s*bc|mohr-coulomb|\bucs\b|analytical|wetting\s+front|bi=|table\s*\d|formulas|eq\/fig)/i.test(raw)) {
    return { category: "theory_calc", title_zh: "校核渗流-力学理论方程并试算参数", detail_zh: raw, badge_zh: "理论", raw_summary: raw };
  }
  if (/(?:flac3d|pfc3d|3dec|udec|zone\s+create|python\s+sdk|embedded\s+python|write_p3dat|inspect_simulation_script|assembled|\.f3dat|\.p3dat|gridpoint|zonearray|zone\s+and\s+gridpoint)/i.test(raw)) {
    return { category: "solver_prep", title_zh: "核验求解器语法并装配数值仿真脚本", detail_zh: raw, badge_zh: "装配", raw_summary: raw };
  }
  if (/(?:patrol\s+tick|latest\s+step\s+status|transcript\s+tail|job\s+list)/i.test(raw)) {
    return { category: "patrol_poll", title_zh: "巡检模拟机作业队列与执行进度", detail_zh: raw, badge_zh: "巡检", raw_summary: raw };
  }
  if (/(?:l1\s+lock|baseline|zero-contamination|snapshot)/i.test(raw)) {
    return { category: "lock_baseline", title_zh: "申请 L1 独占锁并锁定防污染基线", detail_zh: raw, badge_zh: "锁基线", raw_summary: raw };
  }
  if (/(?:health|mcp\s+schema|instructions|playbook|dual_host_lock|pipeline|closeout|contracts|signatures|numerical-simulation)/i.test(raw)) {
    return { category: "health_contract", title_zh: "检查求解平台健康状态与任务契约", detail_zh: raw, badge_zh: "自检", raw_summary: raw };
  }
  if (tool === "write_file" || tool === "edit_file") {
    return { category: "file_write", title_zh: raw ? `写入或更新文件（${raw}）` : "写入或更新工作文件", detail_zh: raw, badge_zh: "落盘", raw_summary: raw };
  }
  if (tool === "read_file") {
    if (/\.(?:png|jpe?g|webp|svg)$/i.test(raw)) {
      return { category: "paper_figures", title_zh: "查看渲染图像或论文原图核验质量", detail_zh: raw, badge_zh: "审图", raw_summary: raw };
    }
    return { category: "file_read", title_zh: raw ? `查阅参考文件（${raw}）` : "查阅参考文件", detail_zh: raw, badge_zh: "查阅", raw_summary: raw };
  }
  if (/(?:verify|check|inspect|audit|compare|test)/i.test(raw)) {
    return { category: "cmd_verify", title_zh: "核验中间产物与数值计算结果", detail_zh: raw, badge_zh: "核验", raw_summary: raw };
  }
  if (/(?:list|dir|ls|find|locate|read|fetch|copy)/i.test(raw)) {
    return { category: "cmd_read", title_zh: "读取目录结构与算例参考信息", detail_zh: raw, badge_zh: "读取", raw_summary: raw };
  }
  return {
    category: "cmd_other",
    title_zh: tool === "update_focus" ? "推进当前阶段科研任务" : "执行仿真辅助脚本与环境操作",
    detail_zh: raw || tool,
    badge_zh: "动作",
    raw_summary: raw || tool,
  };
}

export function clusterNarrativeSpans(spans, lane = null) {
  const list = Array.isArray(spans) ? spans : [];
  const prefix = lane?.short_id || "ln";
  const absorbableInto = new Set(["paper_read", "paper_figures", "kb_lookup", "solver_prep", "health_contract", "theory_calc", "patrol_poll", "file_read", "cmd_read", "cmd_verify"]);
  const groups = [];
  for (const sp of list) {
    if (!sp || sp.kind === "steps" || sp.kind === "subagent_spawn" || sp.tool_name === "manage_subagents" || sp.tool_name === "define_subagent" || sp.tool_name === "exit_plan_mode") {
      continue;
    }
    const rawSum = sanitizeAgentText(sp.summary || sp.focus || "", 120);
    if (!rawSum && sp.kind !== "schedule" && sp.tool_name !== "send_message") continue;
    const nar = narrateSpanZh(sp, lane);
    const rawStep = {
      step_idx: sp.step_idx ?? null,
      tool_name: sp.tool_name || sp.kind || "",
      call_id: sp.call_id || sp.span_id || "",
      summary: rawSum || nar.raw_summary || sp.tool_name || "",
      duration_ms: Number(sp.duration_ms || 0),
      start_ts_ms: Number(sp.start_ts_ms || 0),
      end_ts_ms: Number(sp.end_ts_ms || sp.start_ts_ms || 0),
      status: sp.status ?? null,
    };
    const prev = groups[groups.length - 1];
    if (nar.category === "temp_read" && prev && absorbableInto.has(prev.category)) {
      prev.raw_steps.push(rawStep);
      prev.step_count = prev.raw_steps.length;
      prev.end_ts_ms = Math.max(prev.end_ts_ms, rawStep.end_ts_ms);
      prev.duration_ms += rawStep.duration_ms;
      prev.title_zh = prev.step_count > 1 ? `${prev.base_title}（合并 ${prev.step_count} 步）` : prev.base_title;
      continue;
    }
    if (prev && prev.category === nar.category && prev.base_title === nar.title_zh) {
      prev.raw_steps.push(rawStep);
      prev.step_count = prev.raw_steps.length;
      prev.end_ts_ms = Math.max(prev.end_ts_ms, rawStep.end_ts_ms);
      prev.duration_ms += rawStep.duration_ms;
      prev.title_zh = `${prev.base_title}（合并 ${prev.step_count} 步）`;
      continue;
    }
    groups.push({
      group_id: `${prefix}:${rawStep.step_idx ?? groups.length}`,
      category: nar.category,
      base_title: nar.title_zh,
      title_zh: nar.title_zh,
      badge_zh: nar.badge_zh,
      step_count: 1,
      start_ts_ms: rawStep.start_ts_ms,
      end_ts_ms: rawStep.end_ts_ms,
      duration_ms: rawStep.duration_ms,
      raw_steps: [rawStep],
    });
  }
  return groups;
}

export function summarizeModelBreakdown(turns) {
  const byKey = new Map();
  let switches = 0;
  let prevKey = "";
  for (const t of turns) {
    const label = t.model_label || t.model || "unknown";
    if (prevKey && prevKey !== label) switches++;
    prevKey = label;
    if (!byKey.has(label)) {
      byKey.set(label, {
        model_label: label,
        model: t.model || label,
        effort: t.effort || "",
        turns: 0,
        ttft_s: 0,
        stream_s: 0,
        llm_total_s: 0,
        input_uncached: 0,
        input_cached: 0,
        output: 0,
        thinking: 0,
        total_out: 0,
      });
    }
    const acc = byKey.get(label);
    acc.turns += 1;
    acc.ttft_s = Math.round((acc.ttft_s + (t.ttft_s || 0)) * 1000) / 1000;
    acc.stream_s = Math.round((acc.stream_s + (t.stream_s || 0)) * 1000) / 1000;
    acc.llm_total_s = Math.round((acc.llm_total_s + (t.llm_total_s || 0)) * 1000) / 1000;
    acc.input_uncached += t.tokens?.input_uncached || 0;
    acc.input_cached += t.tokens?.input_cached || 0;
    acc.output += t.tokens?.output || 0;
    acc.thinking += t.tokens?.thinking || 0;
    acc.total_out += t.tokens?.total_out || 0;
  }
  return {
    model_switches: switches,
    model_breakdown: Array.from(byKey.values()),
  };
}

function readNodeFullDetail(agyDataDir, nodeMeta, DatabaseSyncCtor, maxTurns) {
  const opened = safeOpenReadonlyConvDb(nodeMeta.dbPath, DatabaseSyncCtor);
  if (!opened.db) return null;
  const db = opened.db;
  try {
    const stepRows = db.prepare("SELECT idx, step_type, status, metadata, step_payload FROM steps ORDER BY idx ASC").all();
    const stepByIdx = new Map();
    const spans = [];
    const spanLinks = [];
    let focus = "";
    let firstTsMs = 0;
    let lastTsMs = 0;

    for (const row of stepRows) {
      const idx = Number(row.idx);
      const st = Number(row.status || 0);
      const stepType = Number(row.step_type || 0);
      const ts = parseStepTimestamps(row.metadata);
      const startMs = ts.start_ts_ms || lastTsMs || nodeMeta.mtimeMs;
      const endMs = ts.end_ts_ms >= startMs ? ts.end_ts_ms : startMs;
      if (startMs > 0 && (!firstTsMs || startMs < firstTsMs)) firstTsMs = startMs;
      if (endMs > lastTsMs) lastTsMs = endMs;
      stepByIdx.set(idx, { idx, step_type: stepType, status: st, start_ts_ms: startMs, end_ts_ms: endMs });

      if (stepType === 132 && row.step_payload) {
        const pc = parseToolCallStep(row.step_payload);
        if (!pc) continue;
        if (pc.kind === "focus" && pc.focus) focus = pc.focus;
        const durationMs = Math.max(0, endMs - startMs);
        spans.push({
          span_id: pc.callId,
          call_id: pc.callId,
          step_idx: idx,
          kind: pc.kind,
          tool_name: pc.toolName,
          summary: pc.summary || (pc.kind === "focus" ? pc.focus : ""),
          status: st,
          start_ts_ms: startMs,
          end_ts_ms: endMs,
          duration_ms: durationMs,
        });
        if (pc.kind === "schedule") {
          spanLinks.push({
            kind: "schedule",
            from_lane_id: nodeMeta.id,
            call_id: pc.callId,
            step_idx: idx,
            ts_ms: startMs,
            summary: pc.summary,
            meta: pc.scheduleMeta || {},
          });
        }
      }
    }

    const turns = [];
    if (hasTable(db, "gen_metadata")) {
      const genRows = db
        .prepare("SELECT idx, data FROM gen_metadata ORDER BY idx DESC LIMIT ?")
        .all(maxTurns)
        .reverse();
      for (const gr of genRows) {
        const decoded = decodeGenMetadataRow(gr.idx, gr.data);
        if (!decoded) continue;
        const refStep = decoded.last_step_index != null ? stepByIdx.get(decoded.last_step_index) : null;
        const endMs = refStep?.end_ts_ms || lastTsMs || nodeMeta.mtimeMs;
        const durMs = Math.round(decoded.llm_total_s * 1000);
        const startMs = Math.max(0, endMs - durMs);
        turns.push({
          ...decoded,
          start_ts_ms: startMs,
          end_ts_ms: endMs,
        });
      }
    }

    // Attach model+effort onto each span via nearest following/containing turn
    for (const sp of spans) {
      let matchedTurn = null;
      for (const t of turns) {
        if (t.last_step_index != null && t.last_step_index >= sp.step_idx) {
          matchedTurn = t;
          break;
        }
      }
      if (!matchedTurn && turns.length > 0) matchedTurn = turns[turns.length - 1];
      if (matchedTurn) {
        sp.model = matchedTurn.model;
        sp.effort = matchedTurn.effort;
        sp.model_label = matchedTurn.model_label;
      }
    }

    const latestTurn = turns.length > 0 ? turns[turns.length - 1] : null;
    const { model_switches, model_breakdown } = summarizeModelBreakdown(turns);
    const hasActiveTail = stepRows.slice(-6).some((r) => {
      const st = Number(r.status || 0);
      if (st !== 1 && st !== 2 && st !== 8) return false;
      if (Number(r.step_type) === 132 && r.step_payload) {
        const pc = parseToolCallStep(r.step_payload);
        if (pc?.kind === "schedule") return false;
      }
      return true;
    });
    const hasCron = spans.some((sp) => sp.kind === "schedule" && sp.status === 2);
    const state = hasActiveTail ? "running" : hasCron ? "scheduled" : "idle";

    let laneStartMs = Infinity;
    let laneEndMs = 0;
    for (const t of turns) {
      if (t.start_ts_ms > 0 && t.start_ts_ms < laneStartMs) laneStartMs = t.start_ts_ms;
      if (t.end_ts_ms > laneEndMs) laneEndMs = t.end_ts_ms;
    }
    for (const sp of spans) {
      if (sp.start_ts_ms > 0 && sp.start_ts_ms < laneStartMs) laneStartMs = sp.start_ts_ms;
      if (sp.end_ts_ms > laneEndMs) laneEndMs = sp.end_ts_ms;
    }
    if (!Number.isFinite(laneStartMs) || laneStartMs <= 0) laneStartMs = firstTsMs || 0;
    if (laneEndMs <= 0) laneEndMs = lastTsMs || laneStartMs || 0;
    const durationS = laneEndMs > laneStartMs ? Math.round(((laneEndMs - laneStartMs) / 1000) * 10) / 10 : 0;
    let latestAction = "";
    let latestActionZh = "";
    let initActionZh = "";
    for (let i = 0; i < spans.length; i++) {
      const sp = spans[i];
      if (sp.kind !== "steps" && sp.kind !== "subagent_spawn" && sp.summary) {
        initActionZh = narrateSpanZh(sp, nodeMeta).title_zh;
        break;
      }
    }
    for (let i = spans.length - 1; i >= 0; i--) {
      const sp = spans[i];
      if (sp.kind !== "steps" && sp.summary) {
        latestAction = sanitizeAgentText(sp.summary, 96);
        latestActionZh = narrateSpanZh(sp, nodeMeta).title_zh;
        if (latestAction) break;
      }
    }
    const isGuardian = isGuardianLane({ type_name: nodeMeta.type_name, role: nodeMeta.role, is_sub: nodeMeta.is_sub });
    const narrativeGroups = clusterNarrativeSpans(spans, { id: nodeMeta.id, short_id: nodeMeta.id.slice(0, 8) }).slice(-24);

    return {
      id: nodeMeta.id,
      short_id: nodeMeta.id.slice(0, 8),
      parent_id: nodeMeta.parent_id || "",
      root_id: nodeMeta.root_id || "",
      depth: nodeMeta.depth,
      is_sub: nodeMeta.is_sub,
      is_guardian: isGuardian,
      track_role: nodeMeta.is_sub ? (isGuardian ? "guardian" : "worker") : "main",
      title: nodeMeta.is_sub
        ? (nodeMeta.role || nodeMeta.type_name || nodeMeta.id.slice(0, 8))
        : (readAnnotationTitle(agyDataDir, nodeMeta.id) || `会话 ${nodeMeta.id.slice(0, 8)}`),
      role: nodeMeta.role || "",
      type_name: nodeMeta.type_name || (nodeMeta.is_sub ? "subagent" : "main"),
      model_opt: nodeMeta.model_opt || "",
      current_model: latestTurn?.model || "",
      current_effort: latestTurn?.effort || "",
      current_model_label: latestTurn?.model_label || "",
      state,
      focus,
      init_action_zh: initActionZh,
      latest_action: latestAction,
      latest_action_zh: latestActionZh,
      narrative_groups: narrativeGroups,
      step_count: stepRows.length,
      start_ts_ms: laneStartMs,
      end_ts_ms: laneEndMs,
      duration_s: durationS,
      model_switches,
      model_breakdown,
      turns,
      spans: spans.slice(-120),
      span_links: spanLinks,
    };
  } finally {
    try {
      db.close();
    } catch {}
  }
}

function normalizeLineageMarker(ev, clockOffsetMs) {
  if (!ev || typeof ev !== "object") return null;
  const et = String(ev.event_type || "").trim().toUpperCase();
  if (!et) return null;
  const rawTs = Number(ev.ts_ms ?? ev.ts ?? 0);
  const tsMs = Number.isFinite(rawTs) && rawTs > 0 ? (rawTs < 1e12 ? Math.round(rawTs * 1000) : Math.round(rawTs)) : 0;
  const hasOffset = clockOffsetMs !== null && clockOffsetMs !== undefined && Number.isFinite(Number(clockOffsetMs));
  const calMs = tsMs > 0 && hasOffset ? Math.round(tsMs - Number(clockOffsetMs)) : tsMs;
  const p = ev.payload && typeof ev.payload === "object" ? ev.payload : {};
  let fromStage = "";
  let toStage = "";
  let isBackjump = false;
  let badge = et;
  if (et === "INTAKE_HYDRATED") {
    fromStage = "M1";
    toStage = "M2";
    badge = "INTAKE";
  } else if (et === "VERIFY_GATE_HIT") {
    const verdictLow = String(p.verdict || p.status || "").toLowerCase();
    const intercepted = Array.isArray(p.intercepted_by) ? p.intercepted_by.filter(Boolean).map(String) : [];
    isBackjump =
      p.admitted === false ||
      p.passed === false ||
      p.blocked === true ||
      intercepted.length > 0 ||
      /fail|block|deny|reject/.test(verdictLow);
    fromStage = "M3";
    toStage = "M3";
    badge = isBackjump ? "VERIFY_FAIL" : "VERIFY_OK";
  } else if (et === "TRIAL_SUBMITTED") {
    fromStage = "M3";
    toStage = "M4";
    badge = "SUBMIT";
  } else if (et === "TRIAL_FAILED") {
    fromStage = "M4";
    toStage = "M3";
    isBackjump = true;
    badge = "FAIL→M3";
  } else if (et === "FORENSIC_TRIGGERED") {
    fromStage = "M6";
    toStage = "M3";
    isBackjump = true;
    badge = "FORENSIC→M3";
  } else if (et === "TRIAL_PROMOTED_SILVER") {
    fromStage = "M4";
    toStage = "M7";
    badge = "SILVER";
  } else if (et === "PIPELINE_STAGE_COMPLETED") {
    const pipeStage = String(p.stage || "").trim().toLowerCase();
    const pipeOk = p.ok !== false;
    isBackjump = !pipeOk;
    if (pipeStage === "theory") {
      fromStage = "M2";
      toStage = "M2";
      badge = pipeOk ? "PIPE:THEORY" : "PIPE:THEORY!";
    } else if (pipeStage === "assemble") {
      fromStage = "M3";
      toStage = "M4";
      badge = pipeOk ? "PIPE:ASSEMBLE" : "PIPE:ASSEMBLE!";
    } else if (pipeStage === "plot_plan") {
      fromStage = "M5";
      toStage = "M5";
      badge = pipeOk ? "PIPE:PLOT" : "PIPE:PLOT!";
    } else if (pipeStage === "roadmap") {
      fromStage = "M5";
      toStage = "M5";
      badge = pipeOk ? "PIPE:ROADMAP" : "PIPE:ROADMAP!";
    } else {
      fromStage = "M3";
      toStage = "M3";
      badge = pipeOk ? "PIPE" : "PIPE!";
    }
  } else if (et === "RENDER_COMPLETED") {
    fromStage = "M5";
    toStage = "M5";
    const rSt = String(p.status || "SUCCEEDED").trim().toUpperCase();
    const rFailed = p.ok === false || p.passed === false || /(?:FAIL|CRASH|ERROR|TIMEOUT|ABORT|REJECT)/.test(rSt);
    isBackjump = rFailed;
    badge = rFailed ? "RENDER_FAIL" : "RENDER_OK";
  } else if (et === "CLOSEOUT_CONSOLIDATED") {
    fromStage = "M7";
    toStage = "M7";
    const vUp = String(p.verdict || "").trim().toUpperCase();
    const sUp = String(p.status || "").trim().toUpperCase();
    const cFailed =
      p.accepted === false ||
      /^(?:FAIL|FAILED|REJECTED|ERROR|BLOCKED)$/.test(vUp) ||
      /^(?:FAIL|FAILED|REJECTED|ERROR|BLOCKED)$/.test(sUp);
    isBackjump = cFailed;
    badge = cFailed ? "CLOSEOUT_FAIL" : "CLOSEOUT";
  }
  const interceptedList = Array.isArray(p.intercepted_by) ? p.intercepted_by.filter(Boolean).map(String) : [];
  const errMsg = sanitizeAgentText(String(p.error_message || ""), 180);
  const errCode = sanitizeAgentText(String(p.error_code || ""), 48);
  const logTail = String(p.log_tail || "").trim().slice(0, 480);
  const summary = sanitizeAgentText(
    String(
      errMsg ||
        p.reason ||
        p.error ||
        (isBackjump && interceptedList.length > 0 ? interceptedList.join(", ") : "") ||
        p.verdict ||
        (ev.job_id ? `${badge} ${ev.job_id}` : badge),
    ),
    160,
  );
  return {
    event_id: String(ev.event_id || ""),
    event_type: et,
    ts_ms: tsMs,
    calibrated_ts_ms: calMs,
    calibrated: hasOffset,
    is_backjump: isBackjump,
    from_stage: fromStage,
    to_stage: toStage,
    badge,
    summary,
    job_id: String(ev.job_id || ""),
    trace_id: String(ev.trace_id || ""),
    ...(errCode ? { error_code: errCode } : {}),
    ...(errMsg ? { error_message: errMsg } : {}),
    ...(p.exit_code !== undefined && p.exit_code !== null ? { exit_code: Number(p.exit_code) } : {}),
    ...(p.fail_fast_elapsed_s !== undefined && p.fail_fast_elapsed_s !== null ? { fail_fast_elapsed_s: Number(p.fail_fast_elapsed_s) } : {}),
    ...(logTail ? { log_tail: logTail } : {}),
    ...(p.product ? { product: String(p.product) } : {}),
  };
}

export function finalizeTraceTimelineResult({
  t0 = performance.now(),
  nowMs = Date.now(),
  targetRootId = "",
  skippedWalNoShm = 0,
  tree = null,
  orderedNodes = [],
  allLinks = [],
  caseId = "",
  maxTurns = 60,
  clockOffsetMs = null,
  clockMeta = null,
  remoteSpans = [],
  lineageEvents = [],
}) {
  const cappedTurns = Math.min(200, Math.max(1, Number(maxTurns) || 60));
  const rawMarkers = (Array.isArray(lineageEvents) ? lineageEvents : [])
    .map((ev) => normalizeLineageMarker(ev, clockOffsetMs))
    .filter(Boolean)
    .sort((a, b) => a.calibrated_ts_ms - b.calibrated_ts_ms);
  const targetCaseLow = typeof caseId === "string" ? caseId.trim().toLowerCase() : "";
  const rawCalRemote = calibrateRemoteSpans(remoteSpans, clockOffsetMs);
  let localMin = Infinity;
  let localMax = 0;
  for (const lane of orderedNodes) {
    for (const t of lane.turns) {
      if (t.start_ts_ms > 0 && t.start_ts_ms < localMin) localMin = t.start_ts_ms;
      if (t.end_ts_ms > localMax) localMax = t.end_ts_ms;
    }
    for (const sp of lane.spans) {
      if (sp.start_ts_ms > 0 && sp.start_ts_ms < localMin) localMin = sp.start_ts_ms;
      if (sp.end_ts_ms > localMax) localMax = sp.end_ts_ms;
    }
  }
  const hasLocalWindow = Number.isFinite(localMin) && localMax > 0;
  const winPadMs = 5 * 60 * 1000;
  const calRemote = rawCalRemote.filter((rsp) => {
    const rCid = String(rsp.case_id || "").trim().toLowerCase();
    if (targetCaseLow && rCid && rCid !== targetCaseLow) return false;
    if (hasLocalWindow) {
      const rs = Number(rsp.calibrated_start_ms || 0);
      const re = Number(rsp.calibrated_end_ms || rs);
      if (rs > 0 && (re < localMin - winPadMs || rs > localMax + winPadMs)) return false;
    }
    return true;
  });

  const calMarkers = rawMarkers.filter((mk) => {
    if (!hasLocalWindow) return true;
    const ts = Number(mk.calibrated_ts_ms || 0);
    if (ts <= 0) return true;
    return ts >= localMin - winPadMs && ts <= localMax + winPadMs;
  });

  let tMin = localMin;
  let tMax = localMax;
  for (const rsp of calRemote) {
    if (rsp.calibrated_start_ms && rsp.calibrated_start_ms < tMin) tMin = rsp.calibrated_start_ms;
    if (rsp.calibrated_end_ms && rsp.calibrated_end_ms > tMax) tMax = rsp.calibrated_end_ms;
  }
  for (const mk of calMarkers) {
    if (mk.calibrated_ts_ms && mk.calibrated_ts_ms < tMin) tMin = mk.calibrated_ts_ms;
    if (mk.calibrated_ts_ms && mk.calibrated_ts_ms > tMax) tMax = mk.calibrated_ts_ms;
  }
  if (!Number.isFinite(tMin)) tMin = 0;

  const effMarkers = calMarkers.length > 0 ? calMarkers : rawMarkers;
  const cycleRaw = [];
  const rootLane = orderedNodes[0] || null;
  if (tMin > 0 || rootLane) {
    cycleRaw.push({
      kind: "start",
      ts_ms: tMin || rootLane?.start_ts_ms || 0,
      label: "开始",
      lane_id: rootLane?.id || targetRootId,
      detail: rootLane?.title || "主代理启动",
    });
  }
  for (const lnk of allLinks) {
    if (lnk.kind === "subagent" && lnk.ts_ms > 0) {
      cycleRaw.push({
        kind: "fork",
        ts_ms: lnk.ts_ms,
        label: "叉出 ↘",
        lane_id: lnk.to_lane_id,
        detail: lnk.summary || "派发子代理",
      });
    } else if (lnk.kind === "subagent_return" && lnk.ts_ms > 0) {
      cycleRaw.push({
        kind: "return",
        ts_ms: lnk.ts_ms,
        label: "归来 ↗",
        lane_id: lnk.from_lane_id,
        detail: lnk.summary || "子代理归来",
      });
    }
  }
  for (const mk of effMarkers) {
    cycleRaw.push({
      kind: mk.is_backjump ? "loop_back" : "stage",
      ts_ms: Number(mk.calibrated_ts_ms || mk.ts_ms || 0),
      label: mk.badge || mk.event_type,
      is_backjump: Boolean(mk.is_backjump),
      from_stage: mk.from_stage || "",
      to_stage: mk.to_stage || "",
      detail: mk.summary || mk.event_type,
    });
  }
  cycleRaw.sort((a, b) => (a.ts_ms || 0) - (b.ts_ms || 0));
  let curRound = 1;
  const cycleFlow = [];
  for (const item of cycleRaw) {
    if (item.kind === "loop_back") curRound += 1;
    cycleFlow.push({ ...item, round: curRound });
  }
  if (rootLane && rootLane.state !== "running" && (tMax > 0 || rootLane.end_ts_ms > 0)) {
    cycleFlow.push({
      kind: "end",
      round: curRound,
      ts_ms: tMax || rootLane.end_ts_ms || 0,
      label: "结束",
      lane_id: rootLane.id,
      detail: `${rootLane.title || "主代理"} 收口 (${tMax > tMin ? `${Math.round((tMax - tMin) / 1000)}s` : `${rootLane.duration_s || 0}s`})`,
    });
  }
  const loopRounds = Math.max(1, curRound);

  const lanesOut = orderedNodes.map(({ span_links, ...lane }) => lane);
  const res = {
    ok: true,
    observed_at: nowMs,
    probe_ms: Math.round(performance.now() - t0),
    root_id: targetRootId,
    skipped_wal_no_shm: skippedWalNoShm,
    t_min_ms: tMin,
    t_max_ms: tMax,
    total_wall_s: tMax > tMin ? Math.round(((tMax - tMin) / 1000) * 100) / 100 : 0,
    total_turns: lanesOut.reduce((acc, l) => acc + l.turns.length, 0),
    total_model_switches: lanesOut.reduce((acc, l) => acc + l.model_switches, 0),
    clock_calibration: clockMeta || { clock_offset_ms: clockOffsetMs },
    tree,
    lanes: lanesOut,
    span_links: allLinks,
    remote_spans: calRemote,
    lineage_markers: effMarkers,
    cycle_flow: cycleFlow.slice(0, 40),
    loop_rounds: loopRounds,
  };

  if (Buffer.byteLength(JSON.stringify(res), "utf8") > TRACE_MAX_BYTES) {
    res.budget_trimmed = true;
    const trimWith = (maxSpans, maxTurns, maxGroups, maxRaw, maxSumLen) => {
      res.lanes = res.lanes.map((l) => ({
        ...l,
        spans: maxSpans > 0
          ? l.spans.slice(-maxSpans).map((sp) => (maxSumLen > 0 ? { ...sp, summary: String(sp.summary || "").slice(0, maxSumLen) } : sp))
          : [],
        turns: maxTurns > 0 ? l.turns.slice(-Math.min(maxTurns, cappedTurns)) : [],
        narrative_groups: maxGroups > 0 && Array.isArray(l.narrative_groups)
          ? l.narrative_groups.slice(-maxGroups).map((g) => ({
              ...g,
              raw_steps: maxRaw > 0
                ? (g.raw_steps || []).slice(0, maxRaw).map((rs) => ({
                    ...rs,
                    summary: maxSumLen > 0 ? String(rs.summary || "").slice(0, maxSumLen) : rs.summary,
                  }))
                : [],
            }))
          : [],
      }));
    };
    trimWith(30, 30, 12, 6, 80);
    if (Buffer.byteLength(JSON.stringify(res), "utf8") > TRACE_MAX_BYTES) {
      trimWith(12, 12, 6, 2, 48);
    }
    if (Buffer.byteLength(JSON.stringify(res), "utf8") > TRACE_MAX_BYTES) {
      trimWith(6, 6, 4, 0, 36);
    }
    if (Buffer.byteLength(JSON.stringify(res), "utf8") > TRACE_MAX_BYTES) {
      trimWith(0, 0, 2, 0, 24);
      res.remote_spans = res.remote_spans.slice(-16);
      res.lineage_markers = res.lineage_markers.slice(-24);
    }
    if (Buffer.byteLength(JSON.stringify(res), "utf8") > TRACE_MAX_BYTES) {
      trimWith(0, 0, 0, 0, 16);
      res.lanes = res.lanes.slice(0, 128);
    }
  }
  return res;
}

export function buildTraceTimeline({
  agyDataDir,
  codexDataDir = "",
  DatabaseSyncCtor,
  rootId = "",
  caseId = "",
  maxTurns = 60,
  clockOffsetMs = null,
  clockMeta = null,
  remoteSpans = [],
  lineageEvents = [],
}) {
  const t0 = performance.now();
  const cappedTurns = Math.min(200, Math.max(1, Number(maxTurns) || 60));
  const explicitRoot = typeof rootId === "string" ? rootId.trim() : "";
  if (explicitRoot && explicitRoot.startsWith("codex:")) {
    if (!CODEX_ROOT_ID_RE.test(explicitRoot)) {
      return {
        ok: false,
        observed_at: Date.now(),
        probe_ms: Math.round(performance.now() - t0),
        root_id: explicitRoot,
        skipped_wal_no_shm: 0,
        tree: null,
        lanes: [],
        span_links: [],
        remote_spans: calibrateRemoteSpans(remoteSpans, clockOffsetMs),
        clock_calibration: clockMeta || { clock_offset_ms: clockOffsetMs },
        t_min_ms: 0,
        t_max_ms: 0,
        error: "Invalid codex root_id",
      };
    }
    return buildCodexTraceTimeline({
      codexDir: codexDataDir,
      DatabaseSyncCtor,
      rootId: explicitRoot,
      caseId,
      maxTurns: cappedTurns,
      clockOffsetMs,
      clockMeta,
      remoteSpans,
      lineageEvents,
    });
  }
  const rawMarkers = (Array.isArray(lineageEvents) ? lineageEvents : [])
    .map((ev) => normalizeLineageMarker(ev, clockOffsetMs))
    .filter(Boolean)
    .sort((a, b) => a.calibrated_ts_ms - b.calibrated_ts_ms);
  if (!DatabaseSyncCtor) {
    return { ok: false, observed_at: Date.now(), probe_ms: 0, error: "node:sqlite unavailable" };
  }
  const convDir = path.join(agyDataDir, "conversations");
  if (!fsSync.existsSync(convDir)) {
    return {
      ok: true,
      observed_at: Date.now(),
      probe_ms: 0,
      root_id: "",
      skipped_wal_no_shm: 0,
      tree: null,
      lanes: [],
      span_links: [],
      remote_spans: calibrateRemoteSpans(remoteSpans, clockOffsetMs),
      lineage_markers: rawMarkers,
      clock_calibration: clockMeta || { clock_offset_ms: clockOffsetMs },
      t_min_ms: 0,
      t_max_ms: 0,
    };
  }

  const nowMs = Date.now();
  const cutoffMs = nowMs - CONV_SCAN_WINDOW_MS;
  const scanned = scanConversationCandidates(convDir, { cutoffMs, limit: 120 });
  if (scanned.error) {
    return { ok: false, observed_at: nowMs, probe_ms: Math.round(performance.now() - t0), error: scanned.error };
  }
  let skippedWalNoShm = scanned.skippedWalNoShm;
  const files = scanned.files;

  const metaById = new Map();
  for (const f of files) {
    const opened = safeOpenReadonlyConvDb(f.dbPath, DatabaseSyncCtor);
    if (!opened.db) {
      if (opened.skippedReason === "wal_no_shm") skippedWalNoShm++;
      continue;
    }
    try {
      if (!hasTable(opened.db, "trajectory_metadata_blob")) continue;
      const row = opened.db.prepare("SELECT data FROM trajectory_metadata_blob WHERE id='main'").get();
      const tmb = parseTrajectoryMetadataBlob(row?.data);
      if (tmb.unknownSchema) continue;
      const isSub = Boolean(tmb.parentId && tmb.parentId !== f.cid) || Boolean(tmb.rootId && tmb.rootId !== f.cid) || Boolean(tmb.role);
      let lastMsgTsMs = 0;
      if (!isSub && hasTable(opened.db, "steps")) {
        const tailRows = opened.db.prepare("SELECT metadata FROM steps ORDER BY idx DESC LIMIT 3").all();
        for (const tr of tailRows) {
          const ts = collectMaxProtoTimestamp(tr.metadata);
          if (ts > 0) {
            lastMsgTsMs = ts * 1000;
            break;
          }
        }
      }
      metaById.set(f.cid, {
        id: f.cid,
        dbPath: f.dbPath,
        mtimeMs: f.mtimeMs,
        lastMsgTsMs: lastMsgTsMs || f.mtimeMs,
        is_sub: isSub,
        parent_id: tmb.parentId || "",
        root_id: tmb.rootId || "",
        type_name: tmb.typeName || "",
        role: tmb.role || "",
        model_opt: tmb.modelOpt || "",
        depth: 0,
      });
    } catch {
      continue;
    } finally {
      try {
        opened.db.close();
      } catch {}
    }
  }

  if (explicitRoot && (!UUID_RE.test(explicitRoot) || !metaById.has(explicitRoot))) {
    return {
      ok: false,
      observed_at: nowMs,
      probe_ms: Math.round(performance.now() - t0),
      root_id: explicitRoot,
      skipped_wal_no_shm: skippedWalNoShm,
      tree: null,
      lanes: [],
      span_links: [],
      remote_spans: calibrateRemoteSpans(remoteSpans, clockOffsetMs),
      clock_calibration: clockMeta || { clock_offset_ms: clockOffsetMs },
      t_min_ms: 0,
      t_max_ms: 0,
      error: "root_id not found in recent conversations",
    };
  }
  let targetRootId = explicitRoot;
  if (!targetRootId) {
    const roots = Array.from(metaById.values()).filter((m) => !m.is_sub);
    roots.sort((a, b) => (b.lastMsgTsMs || b.mtimeMs) - (a.lastMsgTsMs || a.mtimeMs));
    targetRootId = roots[0]?.id || "";
  }
  if (!targetRootId) {
    return {
      ok: true,
      observed_at: nowMs,
      probe_ms: Math.round(performance.now() - t0),
      root_id: "",
      skipped_wal_no_shm: skippedWalNoShm,
      tree: null,
      lanes: [],
      span_links: [],
      remote_spans: calibrateRemoteSpans(remoteSpans, clockOffsetMs),
      clock_calibration: clockMeta || { clock_offset_ms: clockOffsetMs },
      t_min_ms: 0,
      t_max_ms: 0,
    };
  }

  // Build parent -> children map for the selected root tree (preserving arbitrary nesting depth!)
  const childrenByParent = new Map();
  const rootMeta = metaById.get(targetRootId);
  rootMeta.depth = 0;

  // First attach nodes whose parent_id is known inside metaById, or fallback to root_id === targetRootId
  const candidatesInTree = [];
  for (const m of metaById.values()) {
    if (m.id === targetRootId) continue;
    if (m.root_id === targetRootId || m.parent_id === targetRootId) {
      candidatesInTree.push(m);
    }
  }
  const treeIds = new Set([targetRootId, ...candidatesInTree.map((c) => c.id)]);
  // Also include multi-hop descendants where parent_id is in treeIds even if root_id was omitted
  let added = true;
  while (added) {
    added = false;
    for (const m of metaById.values()) {
      if (!treeIds.has(m.id) && m.parent_id && treeIds.has(m.parent_id)) {
        treeIds.add(m.id);
        candidatesInTree.push(m);
        added = true;
      }
    }
  }

  for (const m of candidatesInTree) {
    const pid = m.parent_id && treeIds.has(m.parent_id) ? m.parent_id : targetRootId;
    m.parent_id = pid;
    if (!childrenByParent.has(pid)) childrenByParent.set(pid, []);
    childrenByParent.get(pid).push(m);
  }
  for (const list of childrenByParent.values()) {
    list.sort((a, b) => a.mtimeMs - b.mtimeMs);
  }

  // Traverse DFS with cycle guard to assign accurate depth & preorder lane sequence
  const visited = new Set();
  const orderedNodes = [];
  const treeBuild = (nodeMeta, depth) => {
    if (visited.has(nodeMeta.id)) return null;
    visited.add(nodeMeta.id);
    nodeMeta.depth = depth;
    const detail = readNodeFullDetail(agyDataDir, nodeMeta, DatabaseSyncCtor, cappedTurns);
    if (!detail) return null;
    orderedNodes.push(detail);
    const kids = (childrenByParent.get(nodeMeta.id) || [])
      .map((childMeta) => treeBuild(childMeta, depth + 1))
      .filter(Boolean);
    return {
      id: detail.id,
      short_id: detail.short_id,
      parent_id: detail.parent_id,
      depth: detail.depth,
      title: detail.title,
      type_name: detail.type_name,
      current_model: detail.current_model,
      current_effort: detail.current_effort,
      state: detail.state,
      step_count: detail.step_count,
      turn_count: detail.turns.length,
      model_switches: detail.model_switches,
      children: kids,
    };
  };

  const tree = treeBuild(rootMeta, 0);
  const allLinks = [];
  for (const lane of orderedNodes) {
    for (const lnk of lane.span_links) allLinks.push(lnk);
    if (lane.parent_id) {
      const parentLane = orderedNodes.find((x) => x.id === lane.parent_id);
      const subName = lane.role || lane.type_name || lane.title || lane.short_id;
      const spawnSpan = parentLane?.spans?.find((sp) => sp.kind === "subagent_spawn" && sp.summary.includes(subName)) || null;
      const forkMs = spawnSpan?.start_ts_ms || lane.start_ts_ms || lane.turns[0]?.start_ts_ms || lane.spans[0]?.start_ts_ms || 0;
      allLinks.push({
        kind: "subagent",
        from_lane_id: lane.parent_id,
        to_lane_id: lane.id,
        call_id: spawnSpan?.call_id || "",
        ts_ms: forkMs,
        summary: `${subName} (L${lane.depth})`,
      });
      const retSpan = [...(lane.spans || [])].reverse().find((sp) => sp.tool_name === "send_message") || null;
      const isChildRunning = lane.state === "running" || lane.state === "scheduled";
      const returnMs = isChildRunning ? 0 : (retSpan?.end_ts_ms || lane.end_ts_ms || 0);
      const childDurS = returnMs > forkMs && forkMs > 0
        ? Math.round(((returnMs - forkMs) / 1000) * 10) / 10
        : (lane.duration_s || 0);
      allLinks.push({
        kind: "subagent_return",
        from_lane_id: lane.id,
        to_lane_id: lane.parent_id,
        call_id: retSpan?.call_id || "",
        ts_ms: returnMs,
        fork_ts_ms: forkMs,
        in_progress: isChildRunning,
        duration_s: childDurS,
        summary: lane.state === "scheduled"
          ? `${subName} 常驻巡检中`
          : isChildRunning
            ? `${subName} 执行中`
            : `${subName} 归来 (${childDurS}s)`,
      });
    }
  }

  return finalizeTraceTimelineResult({
    t0,
    nowMs,
    targetRootId,
    skippedWalNoShm,
    tree,
    orderedNodes,
    allLinks,
    caseId,
    maxTurns: cappedTurns,
    clockOffsetMs,
    clockMeta,
    remoteSpans,
    lineageEvents,
  });
}

function inferModuleFromToolAndFocus(pc, focus = "") {
  const fLow = `${focus || ""} ${pc?.summary || ""}`.toLowerCase();
  if (pc?.toolName === "call_mcp_tool") {
    const s = String(pc.summary || "").toLowerCase();
    if (s.includes("itasca_render")) return "plot";
    if (s.includes("itasca_submit") || s.includes("itasca_job")) return "monitor";
    if (s.includes("itasca_verify")) return "code";
    if (s.includes("itasca_artifact")) return "post_processing";
    if (s.includes("itasca_knowledge")) return "theory";
  }
  if (pc?.toolName === "schedule") return "monitor";
  if (pc?.toolName === "edit_file" || pc?.toolName === "write_file") {
    const hint = String(pc.caseHintText || pc.summary || "").toLowerCase();
    if (hint.includes("paper_extract") || hint.includes("theory")) return "theory";
    if (hint.includes("render") || hint.includes("plot")) return "plot";
    if (hint.includes("rsi") || hint.includes("failure_cluster") || hint.includes("evolution_ledger")) return "history";
    if (hint.includes("eval") || hint.includes("summary") || hint.includes("verifier") || hint.includes("closeout")) return "post_processing";
    if (hint.endsWith(".py") || hint.endsWith(".p3dat") || hint.endsWith(".f3dat") || hint.endsWith(".3ddat") || hint.endsWith(".udat")) return "code";
  }
  if (/成图|render|plot|可视化/.test(fLow)) return "plot";
  if (/rsi|failure_cluster|evolution_ledger|晋升|经验库/.test(fLow)) return "history";
  if (/后处理|对标|summary|verifier|closeout|audit|eval/.test(fLow)) return "post_processing";
  if (/时程|求解|监控|submit|monitor|extract|stress|energy|cal\d+/.test(fLow)) return "monitor";
  if (/脚本|code|建模|build_|verify|lint/.test(fLow)) return "code";
  if (/理论|文献|paper_extraction|theory/.test(fLow)) return "theory";
  return "prompt";
}

const _agentSignalCache = new Map(); // `${agyDataDir}::${caseId}` -> { expiresAt, value }

export function extractCaseAgentSignal(agyDataDir, DatabaseSyncCtor, caseId = "") {
  if (!DatabaseSyncCtor || !agyDataDir) return null;
  const cidTarget = String(caseId || "").trim();
  const cacheKey = `${agyDataDir}::${cidTarget}`;
  const nowMs = Date.now();
  const cached = _agentSignalCache.get(cacheKey);
  if (cached && cached.expiresAt > nowMs) {
    return cached.value;
  }

  const convDir = path.join(agyDataDir, "conversations");
  if (!fsSync.existsSync(convDir)) return null;
  const cShort = extractCaseShortCode(cidTarget);
  const cutoffMs = nowMs - 24 * 3600 * 1000;

  const scanned = scanConversationCandidates(convDir, { cutoffMs, limit: 0 });
  if (scanned.error) return null;
  const cands = scanned.files;

  const matches = [];
  for (const cand of cands) {
    const opened = safeOpenReadonlyConvDb(cand.dbPath, DatabaseSyncCtor);
    if (!opened.db) continue;
    const db = opened.db;
    try {
      if (!hasTable(db, "trajectory_metadata_blob") || !hasTable(db, "steps")) continue;
      const tmbRow = db.prepare("SELECT data FROM trajectory_metadata_blob WHERE id='main'").get();
      const tmb = parseTrajectoryMetadataBlob(tmbRow?.data);
      if (tmb.unknownSchema) continue;

      const lastRows = db.prepare("SELECT idx, step_type, status, metadata, step_payload FROM steps ORDER BY idx DESC LIMIT 60").all();
      if (!lastRows.length) continue;

      const firstRow = db.prepare("SELECT metadata FROM steps ORDER BY idx ASC LIMIT 1").get();
      const firstTs = firstRow?.metadata ? parseStepTimestamps(firstRow.metadata).start_ts_ms : 0;
      let latestTs = 0;
      for (let k = 0; k < Math.min(3, lastRows.length); k++) {
        const pTs = parseStepTimestamps(lastRows[k].metadata).end_ts_ms;
        const mSec = collectMaxProtoTimestamp(lastRows[k].metadata);
        const bestMs = Math.max(pTs || 0, mSec > 0 ? mSec * 1000 : 0);
        if (bestMs > 0) {
          latestTs = bestMs;
          break;
        }
      }
      if (!latestTs) latestTs = Math.floor(cand.mtimeMs);

      const isSub = Boolean(tmb.parentId && tmb.parentId !== cand.cid) || Boolean(tmb.rootId && tmb.rootId !== cand.cid) || Boolean(tmb.role);
      let hasActiveTail = false;
      let focus = "";
      let latestTool = null;
      let titleOrFocusMatch = false;
      let stepHintMatch = false;
      let hasDirectItascaOwner = false;
      const title = tmb.role ? tmb.role : (readAnnotationTitle(agyDataDir, cand.cid) || `会话 ${cand.cid.slice(0, 8)}`);
      if (cidTarget && matchesCaseHint(title, cidTarget, cShort)) titleOrFocusMatch = true;
      // Reject sessions whose title explicitly names another V0x/Sxx case ID
      const titleOtherCase = title.match(/\b([VS]\d{2}[a-z]?)\b/i);
      if (titleOtherCase && cShort && titleOtherCase[1].toUpperCase() !== cShort.toUpperCase()) {
        continue;
      }

      for (let ri = 0; ri < lastRows.length; ri++) {
        const r = lastRows[ri];
        const st = Number(r.status || 0);
        let pc = null;
        if (Number(r.step_type) === 132 && r.step_payload) {
          pc = parseToolCallStep(r.step_payload);
          const caseMatched = Boolean(pc?.caseHintText && cidTarget && matchesCaseHint(pc.caseHintText, cidTarget, cShort));
          if (caseMatched) {
            stepHintMatch = true;
            if (
              pc?.toolName === "call_mcp_tool" &&
              String(pc.summary || "").includes("itasca-geolab-v2")
            ) {
              hasDirectItascaOwner = true;
            } else if (
              pc?.toolName === "run_command" &&
              /dual_host_lock\s+acquire/i.test(String(pc.caseHintText || ""))
            ) {
              hasDirectItascaOwner = true;
            }
          }
          if (pc && !focus && pc.kind === "focus" && pc.focus) focus = pc.focus;
          if (pc && !latestTool && pc.kind !== "focus" && pc.kind !== "steps") latestTool = pc;
        }
        if (ri < 6 && (st === 1 || st === 2 || st === 8) && pc?.kind !== "schedule" && latestTs >= nowMs - 1800 * 1000) {
          hasActiveTail = true;
        }
      }
      if (cidTarget && matchesCaseHint(focus, cidTarget, cShort)) titleOrFocusMatch = true;
      const matched = titleOrFocusMatch || (!isSub && stepHintMatch);
      if (!matched) continue;

      const gen = readDbGenSummary(db);
      const state = hasActiveTail ? "running" : "idle";
      const wallMs = firstTs > 0 && latestTs > firstTs ? latestTs - firstTs : null;
      matches.push({
        isSub,
        titleOrFocusMatch,
        hasDirectItascaOwner,
        mtimeMs: cand.mtimeMs,
        sig: {
          id: cand.cid,
          role: tmb.role || title,
          state,
          prompt_ts_ms: firstTs || latestTs,
          latest_ts_ms: latestTs,
          wall_ms: wallMs,
          focus,
          current_model: gen?.current_model || "",
          current_effort: gen?.current_effort || "",
          current_model_label: gen?.current_model_label || "",
          turn_count: gen?.turn_count || 0,
          avg_ttft_s: gen?.avg_ttft_s ?? null,
          avg_llm_total_s: gen?.avg_llm_total_s ?? null,
          avg_tokens_per_turn: gen?.avg_tokens_per_turn ?? null,
          total_tokens: gen?.total_tokens ?? 0,
          inferred_module: inferModuleFromToolAndFocus(latestTool, focus),
        },
      });
    } catch {
      continue;
    } finally {
      try { db.close(); } catch {}
    }
  }

  let best = null;
  if (matches.length > 0) {
    matches.sort((a, b) => {
      const score = (x) =>
        (x.sig.latest_ts_ms >= cutoffMs || x.sig.state === "running" ? 32 : 0) +
        (x.hasDirectItascaOwner ? 16 : 0) +
        (x.titleOrFocusMatch ? 8 : 0) +
        (!x.isSub ? 4 : 0) +
        (x.sig.state === "running" ? 2 : 0);
      const sd = score(b) - score(a);
      return sd !== 0 ? sd : (b.sig.latest_ts_ms || b.mtimeMs) - (a.sig.latest_ts_ms || a.mtimeMs);
    });
    best = matches[0].sig;
  }

  if (_agentSignalCache.size >= 16) {
    const oldestKey = _agentSignalCache.keys().next().value;
    if (oldestKey) _agentSignalCache.delete(oldestKey);
  }
  _agentSignalCache.set(cacheKey, { expiresAt: nowMs + 3000, value: best });
  return best;
}
