import fsSync from "node:fs";
import path from "node:path";
import {
  SIM_ROOT_HINT_RE,
  extractCaseHintsFromText,
  extractCaseShortCode,
  matchesCaseHint,
  sanitizeAgentText,
  safeOpenReadonlyConvDb,
  hasTable,
  formatAgeLabel,
  clusterNarrativeSpans,
  narrateSpanZh,
  isGuardianLane,
  summarizeModelBreakdown,
  finalizeTraceTimelineResult,
} from "./trace-timeline.mjs";

export const CODEX_ROOT_ID_RE = /^codex:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const CODEX_UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const CODEX_TAIL_BYTES = 64 * 1024;
const CODEX_FULL_READ_CAP_BYTES = 8 * 1024 * 1024;
const CODEX_MAX_KEY_EVENTS = 400;
const CODEX_EXEC_WINDOW_SEC = 2 * 3600;
const CODEX_ACTIVE_AGE_CAP_S = 1800;
const ALLOWED_CODEX_ROOT_SOURCES = new Set(["vscode", "cli", "tui"]);

const _tailCache = new Map();
const _fullCache = new Map();

function setBoundedCache(cache, key, val, maxEntries) {
  if (cache.size >= maxEntries) {
    const oldest = cache.keys().next().value;
    if (oldest !== undefined) cache.delete(oldest);
  }
  cache.set(key, val);
}

/** Find the newest state_N.sqlite inside codexDir without creating any files. */
export function findLatestCodexStateDb(codexDir) {
  if (!codexDir || !fsSync.existsSync(codexDir)) return "";
  try {
    const candidates = [];
    for (const ent of fsSync.readdirSync(codexDir, { withFileTypes: true })) {
      if (!ent.isFile()) continue;
      const m = ent.name.match(/^state_(\d+)\.sqlite$/i);
      if (!m) continue;
      const fullPath = path.join(codexDir, ent.name);
      let mtimeMs = 0;
      try {
        mtimeMs = fsSync.statSync(fullPath).mtimeMs;
      } catch {}
      candidates.push({ num: Number(m[1]), mtimeMs, path: fullPath });
    }
    if (!candidates.length) return "";
    candidates.sort((a, b) => b.num - a.num || b.mtimeMs - a.mtimeMs);
    return candidates[0].path;
  } catch {
    return "";
  }
}

function parseCodexSource(rawSource) {
  const s = String(rawSource || "").trim();
  if (!s) return { kind: "unknown", isSub: false, parentId: "", depth: 0, agentPath: "", nickname: "", role: "" };
  if (s.startsWith("{")) {
    try {
      const obj = JSON.parse(s);
      const sp = obj?.subagent?.thread_spawn;
      if (sp && typeof sp === "object") {
        const pid = String(sp.parent_thread_id || "").trim();
        return {
          kind: "subagent",
          isSub: true,
          parentId: CODEX_UUID_RE.test(pid) ? pid : "",
          depth: Math.max(1, Number(sp.depth) || 1),
          agentPath: String(sp.agent_path || "").trim(),
          nickname: String(sp.agent_nickname || "").trim(),
          role: String(sp.agent_role || "").trim(),
        };
      }
    } catch {}
  }
  return { kind: s.toLowerCase(), isSub: false, parentId: "", depth: 0, agentPath: "", nickname: "", role: "" };
}

function cleanCodexTitle(rawTitle, caseHints = [], fallbackId = "") {
  let s = String(rawTitle || "").trim();
  if (!s) return fallbackId ? `Codex ${fallbackId}` : "Codex 会话";
  s = s.replace(/^#\s*Files pasted by the user:\s*/i, "");
  const lines = s
    .split(/\r?\n/)
    .map((ln) => ln.replace(/^[\s#>*`"-]+/, "").replace(/\\([`*_])/g, "$1").trim())
    .filter((ln) => ln && !/^https?:\/\//i.test(ln));
  const best = (lines[0] || s)
    .replace(/^["'【]+/, "")
    .replace(/】?\s*={3,}.*$/g, "")
    .replace(/["'】]+$/, "")
    .replace(/\*\*/g, "");
  let clean = sanitizeAgentText(best, 72);
  if (caseHints.length > 0 && !clean.toLowerCase().includes(caseHints[0].toLowerCase())) {
    const suffix = ` · ${caseHints[0]}`;
    clean = `${clean.slice(0, Math.max(16, 72 - suffix.length))}${suffix}`;
  }
  return clean || (fallbackId ? `Codex ${fallbackId}` : "Codex 会话");
}

function parseIsoMs(tsStr) {
  if (!tsStr) return 0;
  const ms = Date.parse(String(tsStr));
  return Number.isFinite(ms) ? ms : 0;
}

function normalizeCodexToolName(rawName, server = "", tool = "") {
  if (server && tool) {
    if (tool === "update_running_summary") return "update_focus";
    return server.includes("itasca") || tool.startsWith("itasca_") ? "call_mcp_tool" : tool;
  }
  const n = String(rawName || "").trim();
  if (n === "exec_command" || n === "shell" || n === "exec") return "run_command";
  if (n === "apply_patch" || n === "write_file") return "edit_file";
  if (n === "spawn_agent") return "invoke_subagent";
  return n || "run_command";
}

function extractSummaryFromExecInput(inputStr) {
  const s = String(inputStr || "");
  if (!s) return null;
  const m = s.match(/update_running_summary\(\s*(\{[\s\S]{1,420}?\})\s*\)/);
  if (!m) return null;
  try {
    const jsonish = m[1].replace(/([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:/g, '$1"$2":');
    const obj = JSON.parse(jsonish);
    const labels = Array.isArray(obj.labels) ? obj.labels.map((x) => sanitizeAgentText(x, 68)).filter(Boolean) : [];
    const summary = obj.summary ? sanitizeAgentText(obj.summary, 96) : "";
    return { activeLabel: labels[0] || summary, doneLabel: labels[1] || labels[0] || summary };
  } catch {
    const lblMatch = s.match(/labels\s*:\s*\[([^\]]{1,240})\]/);
    if (lblMatch) {
      const parts = lblMatch[1].split(",").map((x) => sanitizeAgentText(x.replace(/^["']|["']$/g, ""), 68)).filter(Boolean);
      if (parts.length) return { activeLabel: parts[0], doneLabel: parts[1] || parts[0] };
    }
    return null;
  }
}

function extractExecFallbackSummary(name, rawArgs) {
  const s = String(rawArgs || "");
  if (name === "exec") {
    const sum = extractSummaryFromExecInput(s);
    if (sum?.activeLabel) return sum.activeLabel;
    const mcpM = s.match(/tools\.mcp__([A-Za-z0-9_-]+)__([A-Za-z0-9_-]+)/);
    if (mcpM) return `${mcpM[1]} · ${mcpM[2]}`;
    const cmdM = s.match(/exec_command\(\s*\{[^}]*cmd\s*:\s*["'`]([^"'`\n]{1,72})/);
    if (cmdM) return sanitizeAgentText(cmdM[1], 72);
    if (/spawn_agent/.test(s)) return "spawn_agent";
    return "执行工作流命令";
  }
  try {
    const obj = JSON.parse(s);
    if (obj?.cmd) return sanitizeAgentText(obj.cmd, 72);
    if (obj?.path || obj?.Path) return sanitizeAgentText(path.basename(String(obj.path || obj.Path)), 64);
    if (obj?.summary) return sanitizeAgentText(obj.summary, 72);
  } catch {}
  return sanitizeAgentText(s, 64) || name;
}

function pushSummaryStep(stepsArr, activeLabel, doneLabel) {
  const title = sanitizeAgentText(activeLabel || doneLabel || "", 68);
  if (!title) return;
  for (const prev of stepsArr) {
    if (prev.status === "in_progress") prev.status = "done";
  }
  const existing = stepsArr.find((x) => x.title === title || (doneLabel && x.title === doneLabel));
  if (existing) {
    existing.status = "in_progress";
    existing._doneTitle = doneLabel || title;
  } else {
    stepsArr.push({ title, status: "in_progress", _doneTitle: doneLabel || title });
    if (stepsArr.length > 10) stepsArr.shift();
  }
}

function finalizeSummarySteps(stepsArr, isTerminal) {
  return stepsArr.slice(-8).map((st, idx, arr) => {
    const isLast = idx === arr.length - 1;
    const doneNow = isTerminal || !isLast;
    return {
      title: doneNow && st._doneTitle ? st._doneTitle : st.title,
      status: doneNow ? "done" : st.status,
    };
  });
}

function parseCodexLines(lines, { maxSpans = 400, maxTurns = 60, fallbackModel = "", fallbackEffort = "" } = {}) {
  let currentModel = fallbackModel || "";
  let currentEffort = fallbackEffort || "";
  let focus = "";
  let latestTool = null;
  let lastActivityTsMs = 0;
  let lastTerminalTsMs = 0;
  let waitingUserInput = false;
  let eventCount = 0;
  const stepsRaw = [];
  const caseHintParts = [];

  const spans = [];
  const spanByCallId = new Map();
  const turns = [];
  let activeTurn = null;
  let prevTotalTok = { input: 0, cached: 0, output: 0, thinking: 0 };
  let sawItemCompletedSpan = false;

  const ensureActiveTurn = (tsMs) => {
    if (!activeTurn && tsMs > 0) {
      activeTurn = {
        turn_idx: turns.length,
        last_step_index: spans.length,
        model: currentModel || "codex",
        effort: currentEffort || "",
        model_label: currentEffort ? `${currentModel || "codex"} (${currentEffort})` : (currentModel || "codex"),
        start_ts_ms: tsMs,
        first_action_ms: 0,
        end_ts_ms: tsMs,
        tokens: { input_uncached: 0, input_cached: 0, output: 0, thinking: 0, total_out: 0 },
      };
    }
    return activeTurn;
  };

  const closeActiveTurn = (endTsMs) => {
    if (!activeTurn) return;
    const endMs = Math.max(activeTurn.start_ts_ms, endTsMs || activeTurn.end_ts_ms || activeTurn.start_ts_ms);
    const totalS = Math.round(((endMs - activeTurn.start_ts_ms) / 1000) * 1000) / 1000;
    const firstAct = activeTurn.first_action_ms > activeTurn.start_ts_ms ? activeTurn.first_action_ms : endMs;
    const ttftS = Math.round((Math.max(0, firstAct - activeTurn.start_ts_ms) / 1000) * 1000) / 1000;
    const streamS = Math.round(Math.max(0, totalS - ttftS) * 1000) / 1000;
    turns.push({
      turn_idx: activeTurn.turn_idx,
      last_step_index: Math.max(0, spans.length - 1),
      model_label: activeTurn.model_label,
      model: activeTurn.model,
      effort: activeTurn.effort,
      model_slug: activeTurn.model,
      ttft_s: ttftS,
      stream_s: streamS,
      llm_total_s: totalS,
      tokens: activeTurn.tokens,
      start_ts_ms: activeTurn.start_ts_ms,
      end_ts_ms: endMs,
    });
    activeTurn = null;
  };

  for (const line of lines) {
    if (!line || line[0] !== "{") continue;
    let ev;
    try {
      ev = JSON.parse(line);
    } catch {
      continue;
    }
    eventCount++;
    const evTsMs = parseIsoMs(ev.timestamp);
    const evType = ev.type;
    const p = ev.payload && typeof ev.payload === "object" ? ev.payload : {};
    const pType = p.type || "";

    if (evType === "turn_context") {
      const m = String(p.model || p.collaboration_mode?.settings?.model || "").trim();
      const ef = String(p.collaboration_mode?.settings?.reasoning_effort || p.reasoning_effort || "").trim();
      if (m) currentModel = m;
      if (ef) currentEffort = ef;
      if (p.cwd) caseHintParts.push(String(p.cwd));
      if (activeTurn && m) {
        activeTurn.model = currentModel;
        activeTurn.effort = currentEffort;
        activeTurn.model_label = currentEffort ? `${currentModel} (${currentEffort})` : currentModel;
      }
      continue;
    }

    if (evType === "event_msg") {
      if (pType === "task_started") {
        const tsMs = p.started_at ? Number(p.started_at) * 1000 : evTsMs;
        if (tsMs > lastActivityTsMs) lastActivityTsMs = tsMs;
        waitingUserInput = false;
        closeActiveTurn(tsMs);
        ensureActiveTurn(tsMs);
      } else if (pType === "task_complete" || pType === "turn_aborted") {
        const tsMs = evTsMs || lastActivityTsMs;
        if (tsMs > lastTerminalTsMs) lastTerminalTsMs = tsMs;
        if (tsMs > lastActivityTsMs) lastActivityTsMs = tsMs;
        waitingUserInput = false;
        if (p.last_agent_message) caseHintParts.push(String(p.last_agent_message).slice(0, 240));
        closeActiveTurn(tsMs);
      } else if (pType === "token_count") {
        if (evTsMs > lastActivityTsMs) lastActivityTsMs = evTsMs;
        const tot = p.info?.total_token_usage;
        const last = p.info?.last_token_usage;
        if (tot && typeof tot === "object") {
          const inp = Number(tot.input_tokens || 0);
          const cac = Number(tot.cached_input_tokens || 0);
          const out = Number(tot.output_tokens || 0);
          const thk = Number(tot.reasoning_output_tokens || 0);
          const t = ensureActiveTurn(evTsMs);
          if (t) {
            const dIn = Math.max(0, inp - prevTotalTok.input);
            const dCa = Math.max(0, cac - prevTotalTok.cached);
            const dOu = Math.max(0, out - prevTotalTok.output);
            const dTh = Math.max(0, thk - prevTotalTok.thinking);
            t.tokens.input_uncached += Math.max(0, dIn - dCa);
            t.tokens.input_cached += dCa;
            t.tokens.output += dOu;
            t.tokens.thinking += dTh;
            t.tokens.total_out = t.tokens.output + t.tokens.thinking;
            t.end_ts_ms = Math.max(t.end_ts_ms, evTsMs);
          }
          prevTotalTok = { input: inp, cached: cac, output: out, thinking: thk };
        } else if (last && typeof last === "object" && activeTurn) {
          const inp = Number(last.input_tokens || 0);
          const cac = Number(last.cached_input_tokens || 0);
          const out = Number(last.output_tokens || 0);
          const thk = Number(last.reasoning_output_tokens || 0);
          activeTurn.tokens = {
            input_uncached: Math.max(0, inp - cac),
            input_cached: cac,
            output: out,
            thinking: thk,
            total_out: out + thk,
          };
        }
      } else if (pType === "item_completed") {
        const it = p.item && typeof p.item === "object" ? p.item : {};
        const stMs = Number(p.started_at_ms || evTsMs || 0);
        const enMs = Number(p.completed_at_ms || evTsMs || stMs);
        if (enMs > lastActivityTsMs) lastActivityTsMs = enMs;
        const t = ensureActiveTurn(stMs);
        if (t && !t.first_action_ms && stMs > t.start_ts_ms) t.first_action_ms = stMs;
        if (t) t.end_ts_ms = Math.max(t.end_ts_ms, enMs);

        if (it.type === "McpToolCall") {
          const srv = String(it.server || "");
          const tn = String(it.tool || "");
          const args = it.arguments && typeof it.arguments === "object" ? it.arguments : {};
          if (tn === "update_running_summary") {
            const labels = Array.isArray(args.labels) ? args.labels.map((x) => sanitizeAgentText(x, 68)).filter(Boolean) : [];
            const sumTxt = labels[0] || sanitizeAgentText(args.summary || "", 96);
            if (sumTxt) {
              focus = sumTxt;
              caseHintParts.push(sumTxt);
              pushSummaryStep(stepsRaw, labels[0] || sumTxt, labels[1] || sumTxt);
            }
          } else {
            sawItemCompletedSpan = true;
            const summary = [srv, tn, args.action || "", args.case_id || ""].filter(Boolean).join(" · ").slice(0, 80);
            const toolName = normalizeCodexToolName(tn, srv, tn);
            const callId = String(it.id || `exec_${spans.length}`);
            if (args.case_id) caseHintParts.push(String(args.case_id));
            latestTool = { name: toolName, summary };
            spans.push({
              span_id: callId,
              call_id: callId,
              step_idx: spans.length,
              kind: "tool",
              tool_name: toolName,
              summary,
              status: 3,
              start_ts_ms: stMs,
              end_ts_ms: enMs,
              duration_ms: Math.max(0, enMs - stMs),
              model: currentModel,
              effort: currentEffort,
              model_label: currentEffort ? `${currentModel} (${currentEffort})` : currentModel,
            });
          }
        } else if (it.type === "CommandExecution") {
          sawItemCompletedSpan = true;
          const cmdRaw = Array.isArray(it.command) ? it.command.join(" ") : String(it.command || "");
          const cmdClean = cmdRaw.replace(/^\/bin\/(?:z?sh)\s+-\w+\s+/, "");
          const summary = sanitizeAgentText(cmdClean, 72) || "执行终端命令";
          const callId = String(it.id || `cmd_${spans.length}`);
          caseHintParts.push(cmdClean.slice(0, 200));
          latestTool = { name: "run_command", summary };
          spans.push({
            span_id: callId,
            call_id: callId,
            step_idx: spans.length,
            kind: "tool",
            tool_name: "run_command",
            summary,
            status: 3,
            start_ts_ms: stMs,
            end_ts_ms: enMs,
            duration_ms: Math.max(0, enMs - stMs),
            model: currentModel,
            effort: currentEffort,
            model_label: currentEffort ? `${currentModel} (${currentEffort})` : currentModel,
          });
        } else if (it.type === "ImageView") {
          sawItemCompletedSpan = true;
          const pth = String(it.path || "");
          const base = sanitizeAgentText(path.basename(pth.replace(/^file:\/\//, "")), 64) || "查看图像";
          const callId = String(it.id || `img_${spans.length}`);
          caseHintParts.push(pth.slice(0, 200));
          latestTool = { name: "read_file", summary: base };
          spans.push({
            span_id: callId,
            call_id: callId,
            step_idx: spans.length,
            kind: "tool",
            tool_name: "read_file",
            summary: base,
            status: 3,
            start_ts_ms: stMs,
            end_ts_ms: enMs,
            duration_ms: Math.max(0, enMs - stMs),
            model: currentModel,
            effort: currentEffort,
            model_label: currentEffort ? `${currentModel} (${currentEffort})` : currentModel,
          });
        }
      }
      continue;
    }

    if (evType === "response_item") {
      if (pType === "custom_tool_call" || pType === "function_call") {
        if (evTsMs > lastActivityTsMs) lastActivityTsMs = evTsMs;
        const name = String(p.name || "");
        const callId = String(p.call_id || `call_${spans.length}`);
        const rawArgs = String(p.input ?? p.arguments ?? "");
        const t = ensureActiveTurn(evTsMs);
        if (t && !t.first_action_ms && evTsMs > t.start_ts_ms) t.first_action_ms = evTsMs;
        if (t) t.end_ts_ms = Math.max(t.end_ts_ms, evTsMs);

        if (name === "request_user_input_async") {
          waitingUserInput = true;
          caseHintParts.push(rawArgs.slice(0, 240));
          continue;
        }
        waitingUserInput = false;
        if (name === "exec") {
          const sum = extractSummaryFromExecInput(rawArgs);
          if (sum?.activeLabel && !sawItemCompletedSpan) {
            focus = sum.activeLabel;
            pushSummaryStep(stepsRaw, sum.activeLabel, sum.doneLabel);
          }
          caseHintParts.push(rawArgs.slice(0, 320));
          if (!sawItemCompletedSpan) {
            const summary = extractExecFallbackSummary(name, rawArgs);
            const toolName = /spawn_agent/.test(rawArgs) ? "invoke_subagent" : "run_command";
            latestTool = { name: toolName, summary };
            const sp = {
              span_id: callId,
              call_id: callId,
              step_idx: spans.length,
              kind: toolName === "invoke_subagent" ? "subagent_spawn" : "tool",
              tool_name: toolName,
              summary,
              status: p.status === "completed" ? 3 : 2,
              start_ts_ms: evTsMs,
              end_ts_ms: evTsMs,
              duration_ms: 0,
              model: currentModel,
              effort: currentEffort,
              model_label: currentEffort ? `${currentModel} (${currentEffort})` : currentModel,
            };
            spans.push(sp);
            spanByCallId.set(callId, sp);
          }
        } else {
          const toolName = normalizeCodexToolName(name);
          const summary = extractExecFallbackSummary(name, rawArgs);
          caseHintParts.push(rawArgs.slice(0, 200));
          latestTool = { name: toolName, summary };
          const sp = {
            span_id: callId,
            call_id: callId,
            step_idx: spans.length,
            kind: toolName === "invoke_subagent" ? "subagent_spawn" : "tool",
            tool_name: toolName,
            summary,
            status: p.status === "completed" ? 3 : 2,
            start_ts_ms: evTsMs,
            end_ts_ms: evTsMs,
            duration_ms: 0,
            model: currentModel,
            effort: currentEffort,
            model_label: currentEffort ? `${currentModel} (${currentEffort})` : currentModel,
          };
          spans.push(sp);
          spanByCallId.set(callId, sp);
        }
      } else if (pType === "custom_tool_call_output" || pType === "function_call_output") {
        if (evTsMs > lastActivityTsMs) lastActivityTsMs = evTsMs;
        const sp = spanByCallId.get(String(p.call_id || ""));
        if (sp && evTsMs >= sp.start_ts_ms) {
          sp.end_ts_ms = evTsMs;
          sp.duration_ms = Math.max(0, evTsMs - sp.start_ts_ms);
          sp.status = 3;
        }
      } else if (pType === "message" && (p.role === "user" || p.role === "assistant")) {
        if (evTsMs > lastActivityTsMs) lastActivityTsMs = evTsMs;
        const texts = Array.isArray(p.content) ? p.content.map((c) => c?.text || "").join(" ") : "";
        if (texts) caseHintParts.push(texts.slice(0, 240));
      }
    }
  }

  if (activeTurn) {
    closeActiveTurn(lastActivityTsMs || activeTurn.start_ts_ms);
  }
  if (turns.length === 0 && (spans.length > 0 || currentModel)) {
    const s0 = spans[0]?.start_ts_ms || lastActivityTsMs || 0;
    const s1 = spans[spans.length - 1]?.end_ts_ms || lastActivityTsMs || s0;
    if (s0 > 0) {
      turns.push({
        turn_idx: 0,
        last_step_index: Math.max(0, spans.length - 1),
        model_label: currentEffort ? `${currentModel || "codex"} (${currentEffort})` : (currentModel || "codex"),
        model: currentModel || "codex",
        effort: currentEffort || "",
        model_slug: currentModel || "codex",
        ttft_s: 0,
        stream_s: Math.round((Math.max(0, s1 - s0) / 1000) * 1000) / 1000,
        llm_total_s: Math.round((Math.max(0, s1 - s0) / 1000) * 1000) / 1000,
        tokens: { input_uncached: 0, input_cached: 0, output: 0, thinking: 0, total_out: 0 },
        start_ts_ms: s0,
        end_ts_ms: s1,
      });
    }
  }

  const isTerminal = lastTerminalTsMs >= lastActivityTsMs && lastTerminalTsMs > 0;
  return {
    currentModel,
    currentEffort,
    focus,
    steps: finalizeSummarySteps(stepsRaw, isTerminal || waitingUserInput),
    latestTool,
    lastActivityTsMs,
    lastTerminalTsMs,
    waitingUserInput,
    eventCount,
    caseHintText: caseHintParts.join(" "),
    spans: spans.slice(-maxSpans),
    turns: turns.slice(-maxTurns),
  };
}

function readRolloutTailCached(rolloutPath, fallbackModel, fallbackEffort) {
  if (!rolloutPath) return null;
  let st;
  try {
    st = fsSync.statSync(rolloutPath);
  } catch {
    return null;
  }
  const hit = _tailCache.get(rolloutPath);
  if (hit && hit.mtimeMs === st.mtimeMs && hit.size === st.size) {
    return hit.parsed;
  }
  let fd = null;
  try {
    const readLen = Math.min(st.size, CODEX_TAIL_BYTES);
    const offset = Math.max(0, st.size - readLen);
    const buf = Buffer.allocUnsafe(readLen);
    fd = fsSync.openSync(rolloutPath, "r");
    const bytesRead = fsSync.readSync(fd, buf, 0, readLen, offset);
    let text = buf.subarray(0, bytesRead).toString("utf8");
    if (offset > 0) {
      const nl = text.indexOf("\n");
      text = nl >= 0 ? text.slice(nl + 1) : "";
    }
    const parsed = parseCodexLines(text.split(/\r?\n/), {
      maxSpans: 80,
      maxTurns: 12,
      fallbackModel,
      fallbackEffort,
    });
    setBoundedCache(_tailCache, rolloutPath, { mtimeMs: st.mtimeMs, size: st.size, parsed }, 128);
    return parsed;
  } catch {
    return null;
  } finally {
    if (fd !== null) {
      try { fsSync.closeSync(fd); } catch {}
    }
  }
}

function readRolloutFullCached(rolloutPath, fallbackModel, fallbackEffort, maxTurns = 60) {
  if (!rolloutPath) return null;
  let st;
  try {
    st = fsSync.statSync(rolloutPath);
  } catch {
    return null;
  }
  const hit = _fullCache.get(rolloutPath);
  if (hit && hit.mtimeMs === st.mtimeMs && hit.size === st.size && hit.maxTurns === maxTurns) {
    return hit.parsed;
  }
  let fd = null;
  try {
    const readLen = Math.min(st.size, CODEX_FULL_READ_CAP_BYTES);
    const offset = Math.max(0, st.size - readLen);
    const buf = Buffer.allocUnsafe(readLen);
    fd = fsSync.openSync(rolloutPath, "r");
    const bytesRead = fsSync.readSync(fd, buf, 0, readLen, offset);
    let text = buf.subarray(0, bytesRead).toString("utf8");
    if (offset > 0) {
      const nl = text.indexOf("\n");
      text = nl >= 0 ? text.slice(nl + 1) : "";
    }
    const parsed = parseCodexLines(text.split(/\r?\n/), {
      maxSpans: CODEX_MAX_KEY_EVENTS,
      maxTurns,
      fallbackModel,
      fallbackEffort,
    });
    setBoundedCache(_fullCache, rolloutPath, { mtimeMs: st.mtimeMs, size: st.size, maxTurns, parsed }, 24);
    return parsed;
  } catch {
    return null;
  } finally {
    if (fd !== null) {
      try { fsSync.closeSync(fd); } catch {}
    }
  }
}

function readCodexThreadRows(codexDir, DatabaseSyncCtor, limit = 400, { execCutoffMs = 0 } = {}) {
  if (!codexDir || !DatabaseSyncCtor) return [];
  const dbPath = findLatestCodexStateDb(codexDir);
  if (!dbPath) return [];
  const opened = safeOpenReadonlyConvDb(dbPath, DatabaseSyncCtor);
  if (!opened.db) return [];
  const db = opened.db;
  try {
    if (!hasTable(db, "threads")) return [];
    const cols = new Set(db.prepare("PRAGMA table_info(threads)").all().map((c) => String(c.name)));
    const sel = (col, fallback) => (cols.has(col) ? col : `${fallback} AS ${col}`);
    const orderCol = cols.has("updated_at_ms") ? "COALESCE(updated_at_ms, updated_at * 1000)" : "updated_at * 1000";
    const whereParts = [];
    const params = [];
    if (cols.has("archived")) whereParts.push("COALESCE(archived, 0) = 0");
    if (execCutoffMs > 0) {
      whereParts.push(`(source IN ('vscode','cli','tui') OR source LIKE '{%' OR (source = 'exec' AND ${orderCol} >= ?))`);
      params.push(execCutoffMs);
    }
    const whereClause = whereParts.length ? `WHERE ${whereParts.join(" AND ")}` : "";
    const sql = `SELECT id, rollout_path, created_at, updated_at, ${sel("created_at_ms", "created_at * 1000")}, ${sel("updated_at_ms", "updated_at * 1000")}, source, ${sel("model", "''")}, ${sel("reasoning_effort", "''")}, ${sel("cwd", "''")}, ${sel("title", "''")}, ${sel("tokens_used", "0")}, ${sel("agent_nickname", "''")}, ${sel("agent_role", "''")} FROM threads ${whereClause} ORDER BY ${orderCol} DESC LIMIT ?`;
    params.push(limit);
    return db.prepare(sql).all(...params);
  } catch {
    return [];
  } finally {
    try { db.close(); } catch {}
  }
}

function resolveThreadTimes(row) {
  const createdMs = Number(row.created_at_ms || (row.created_at ? Number(row.created_at) * 1000 : 0)) || 0;
  const updatedMs = Number(row.updated_at_ms || (row.updated_at ? Number(row.updated_at) * 1000 : 0)) || createdMs;
  return { createdMs, updatedMs };
}

function deriveCodexState(tail, ageSec) {
  if (!tail) return ageSec <= 45 ? "running" : "idle";
  const actMs = tail.lastActivityTsMs || 0;
  const termMs = tail.lastTerminalTsMs || 0;
  if (ageSec <= CODEX_ACTIVE_AGE_CAP_S && !tail.waitingUserInput && actMs > 0 && (!termMs || actMs > termMs)) {
    return "running";
  }
  return "idle";
}

export function scanCodexRoots({ codexDir, DatabaseSyncCtor, lockScope = "", nowMs = Date.now() }) {
  if (!codexDir || !DatabaseSyncCtor || !fsSync.existsSync(codexDir)) {
    return { roots: [], activeCount: 0 };
  }
  const lockCaseId = lockScope ? String(lockScope).split(/[\\/]/).pop() || "" : "";
  const lockCaseShort = extractCaseShortCode(lockCaseId);
  const execCutoffMs = lockCaseId ? nowMs - CODEX_EXEC_WINDOW_SEC * 1000 : nowMs + 1;
  const rows = readCodexThreadRows(codexDir, DatabaseSyncCtor, 400, { execCutoffMs });
  if (!rows.length) return { roots: [], activeCount: 0 };

  const cutoffMs = nowMs - 24 * 3600 * 1000;

  const parsedByRawId = new Map();
  for (const row of rows) {
    const rawId = String(row.id || "").trim();
    if (!CODEX_UUID_RE.test(rawId)) continue;
    const src = parseCodexSource(row.source);
    const { updatedMs } = resolveThreadTimes(row);
    if (updatedMs < cutoffMs && src.kind !== "vscode") continue;
    if (!src.isSub && !ALLOWED_CODEX_ROOT_SOURCES.has(src.kind) && src.kind !== "exec") continue;

    // Pre-filter exec threads BEFORE reading rollout JSONL tail (avoids disk I/O & cache thrash on 150+ redteam execs)
    const preAgeSec = Math.max(0, Math.floor((nowMs - updatedMs) / 1000));
    const preBlob = `${row.title || ""} ${row.cwd || ""}`;
    if (!src.isSub && src.kind === "exec") {
      if (!lockCaseId || preAgeSec > CODEX_EXEC_WINDOW_SEC || !matchesCaseHint(preBlob, lockCaseId, lockCaseShort)) {
        continue;
      }
    }

    const tail = readRolloutTailCached(String(row.rollout_path || ""), String(row.model || ""), String(row.reasoning_effort || ""));
    const lastMs = Math.max(updatedMs, tail?.lastActivityTsMs || 0);
    const lastTsSec = Math.floor(lastMs / 1000);
    const ageSec = Math.max(0, Math.floor(nowMs / 1000) - lastTsSec);
    const state = deriveCodexState(tail, ageSec);

    const hintBlob = `${preBlob} ${tail?.focus || ""} ${tail?.caseHintText || ""}`;
    const caseHints = extractCaseHintsFromText(hintBlob, 4);
    const caseMatched = Boolean(lockCaseId && matchesCaseHint(hintBlob, lockCaseId, lockCaseShort));

    // Re-check exec window against actual rollout activity timestamp
    if (!src.isSub && src.kind === "exec") {
      if (ageSec > CODEX_EXEC_WINDOW_SEC || !caseMatched) continue;
    }
    if (!src.isSub && ageSec > 24 * 3600 && state !== "running" && !caseMatched) continue;

    const title = src.isSub
      ? sanitizeAgentText(row.agent_role || src.role || row.agent_nickname || src.nickname || path.basename(src.agentPath || "") || rawId.slice(0, 8), 64)
      : cleanCodexTitle(row.title, caseHints, rawId.slice(0, 8));

    parsedByRawId.set(rawId, {
      rawId,
      id: `codex:${rawId}`,
      short_id: rawId.slice(0, 8),
      engine: "codex",
      source: src.kind,
      is_sub: src.isSub,
      parent_raw_id: src.parentId,
      depth: src.depth,
      role: src.isSub ? title : "",
      type_name: src.isSub ? (path.basename(src.agentPath || "") || "subagent") : src.kind,
      title,
      current_model: tail?.currentModel || String(row.model || ""),
      current_effort: tail?.currentEffort || String(row.reasoning_effort || ""),
      state,
      state_label: state === "running" ? "执行中" : "待命",
      age_s: ageSec,
      age_label: formatAgeLabel(ageSec),
      last_ts_sec: lastTsSec,
      step_count: tail?.eventCount || 0,
      matches_lock: caseMatched,
      case_hints: caseHints,
      focus: tail?.focus || title,
      steps: tail?.steps || [],
      latest_tool: tail?.latestTool || null,
    });
  }

  const rootByRawId = new Map();
  for (const n of parsedByRawId.values()) {
    if (!n.is_sub) {
      rootByRawId.set(n.rawId, {
        ...n,
        depth: 0,
        subagents: [],
        tree_last_ts: n.last_ts_sec,
        has_running: n.state === "running" && n.age_s <= CODEX_ACTIVE_AGE_CAP_S,
      });
    }
  }

  for (const n of parsedByRawId.values()) {
    if (!n.is_sub) continue;
    let cur = n;
    let hops = 0;
    let ownerRawId = "";
    const seen = new Set([n.rawId]);
    while (cur && hops < 8) {
      const pid = cur.parent_raw_id;
      if (pid && rootByRawId.has(pid)) {
        ownerRawId = pid;
        hops++;
        break;
      }
      if (pid && parsedByRawId.has(pid) && !seen.has(pid)) {
        seen.add(pid);
        cur = parsedByRawId.get(pid);
        hops++;
        continue;
      }
      break;
    }
    if (!ownerRawId) continue;
    const owner = rootByRawId.get(ownerRawId);
    owner.subagents.push({
      id: n.id,
      short_id: n.short_id,
      parent_id: n.parent_raw_id ? `codex:${n.parent_raw_id}` : owner.id,
      depth: Math.max(1, hops),
      role: n.role || n.title,
      type_name: n.type_name || "subagent",
      model_opt: n.current_model || "inherit",
      current_model: n.current_model,
      current_effort: n.current_effort,
      state: n.state,
      state_label: n.state_label,
      age_s: n.age_s,
      age_label: n.age_label,
      last_ts_sec: n.last_ts_sec,
      step_count: n.step_count,
      focus: n.focus,
      latest_tool: n.latest_tool,
    });
    if (n.matches_lock) owner.matches_lock = true;
    if (n.last_ts_sec > owner.tree_last_ts) owner.tree_last_ts = n.last_ts_sec;
    if (n.state === "running" && n.age_s <= CODEX_ACTIVE_AGE_CAP_S) owner.has_running = true;
  }

  let activeCount = 0;
  for (const r of rootByRawId.values()) {
    if (r.state === "running" && r.age_s <= CODEX_ACTIVE_AGE_CAP_S) activeCount++;
    for (const s of r.subagents) {
      if (s.state === "running" && s.age_s <= CODEX_ACTIVE_AGE_CAP_S) activeCount++;
    }
  }
  return { roots: Array.from(rootByRawId.values()), activeCount };
}

export function buildCodexTraceTimeline({
  codexDir,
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
  const nowMs = Date.now();
  const rawRoot = String(rootId || "").replace(/^codex:/i, "").trim();
  if (!DatabaseSyncCtor || !codexDir || !CODEX_UUID_RE.test(rawRoot)) {
    return {
      ok: false,
      observed_at: nowMs,
      probe_ms: Math.round(performance.now() - t0),
      root_id: rootId,
      skipped_wal_no_shm: 0,
      tree: null,
      lanes: [],
      span_links: [],
      remote_spans: [],
      clock_calibration: clockMeta || { clock_offset_ms: clockOffsetMs },
      t_min_ms: 0,
      t_max_ms: 0,
      error: "codex root_id unavailable",
    };
  }

  const rows = readCodexThreadRows(codexDir, DatabaseSyncCtor, 500);
  const byRawId = new Map();
  for (const r of rows) {
    const rid = String(r.id || "").trim();
    if (!CODEX_UUID_RE.test(rid)) continue;
    const src = parseCodexSource(r.source);
    byRawId.set(rid, { row: r, src });
  }
  if (!byRawId.has(rawRoot)) {
    return {
      ok: false,
      observed_at: nowMs,
      probe_ms: Math.round(performance.now() - t0),
      root_id: rootId,
      skipped_wal_no_shm: 0,
      tree: null,
      lanes: [],
      span_links: [],
      remote_spans: [],
      clock_calibration: clockMeta || { clock_offset_ms: clockOffsetMs },
      t_min_ms: 0,
      t_max_ms: 0,
      error: "codex root_id not found",
    };
  }

  // Gather subtree (root + multi-hop subagents)
  const childrenByRawParent = new Map();
  for (const [rid, entry] of byRawId.entries()) {
    if (entry.src.isSub && entry.src.parentId) {
      if (!childrenByRawParent.has(entry.src.parentId)) childrenByRawParent.set(entry.src.parentId, []);
      childrenByRawParent.get(entry.src.parentId).push(rid);
    }
  }
  for (const list of childrenByRawParent.values()) {
    list.sort((a, b) => resolveThreadTimes(byRawId.get(a).row).createdMs - resolveThreadTimes(byRawId.get(b).row).createdMs);
  }

  const cappedTurns = Math.min(200, Math.max(1, Number(maxTurns) || 60));
  const visited = new Set();
  const orderedNodes = [];
  const buildLane = (rawId, depth, parentPrefixedId) => {
    if (visited.has(rawId) || !byRawId.has(rawId)) return null;
    visited.add(rawId);
    const { row, src } = byRawId.get(rawId);
    const { createdMs, updatedMs } = resolveThreadTimes(row);
    const full = readRolloutFullCached(String(row.rollout_path || ""), String(row.model || ""), String(row.reasoning_effort || ""), cappedTurns);
    const spans = full?.spans || [];
    const turns = full?.turns || [];
    const latestTurn = turns.length > 0 ? turns[turns.length - 1] : null;
    const curModel = latestTurn?.model || full?.currentModel || String(row.model || "");
    const curEffort = latestTurn?.effort || full?.currentEffort || String(row.reasoning_effort || "");
    const curModelLabel = latestTurn?.model_label || (curEffort ? `${curModel} (${curEffort})` : curModel);
    const { model_switches, model_breakdown } = summarizeModelBreakdown(turns);
    const lastMs = Math.max(updatedMs, full?.lastActivityTsMs || 0);
    const ageSec = Math.max(0, Math.floor((nowMs - lastMs) / 1000));
    const state = deriveCodexState(full, ageSec);
    const prefixedId = `codex:${rawId}`;
    const hintBlob = `${row.title || ""} ${row.cwd || ""} ${full?.focus || ""} ${full?.caseHintText || ""}`;
    const caseHints = extractCaseHintsFromText(hintBlob, 4);
    const title = src.isSub
      ? sanitizeAgentText(row.agent_role || src.role || row.agent_nickname || src.nickname || path.basename(src.agentPath || "") || rawId.slice(0, 8), 64)
      : cleanCodexTitle(row.title, caseHints, rawId.slice(0, 8));
    const role = src.isSub ? title : "";
    const typeName = src.isSub ? (path.basename(src.agentPath || "") || "subagent") : src.kind;
    const isGuardian = isGuardianLane({ type_name: typeName, role, is_sub: src.isSub, title });
    const laneStartMs = Math.min(
      ...[createdMs, turns[0]?.start_ts_ms, spans[0]?.start_ts_ms].filter((v) => Number.isFinite(v) && v > 0),
    ) || lastMs;
    const laneEndMs = Math.max(lastMs, turns[turns.length - 1]?.end_ts_ms || 0, spans[spans.length - 1]?.end_ts_ms || 0);
    const durationS = laneEndMs > laneStartMs ? Math.round(((laneEndMs - laneStartMs) / 1000) * 10) / 10 : 0;

    let initActionZh = "";
    let latestAction = "";
    let latestActionZh = "";
    for (let i = 0; i < spans.length; i++) {
      if (spans[i].summary) {
        initActionZh = narrateSpanZh(spans[i]).title_zh;
        break;
      }
    }
    for (let i = spans.length - 1; i >= 0; i--) {
      if (spans[i].summary) {
        latestAction = sanitizeAgentText(spans[i].summary, 96);
        latestActionZh = narrateSpanZh(spans[i]).title_zh;
        break;
      }
    }
    const narrativeGroups = clusterNarrativeSpans(spans, { id: prefixedId, short_id: rawId.slice(0, 8) }).slice(-24);

    const detail = {
      id: prefixedId,
      short_id: rawId.slice(0, 8),
      engine: "codex",
      parent_id: parentPrefixedId,
      root_id: `codex:${rawRoot}`,
      depth,
      is_sub: src.isSub,
      is_guardian: isGuardian,
      track_role: src.isSub ? (isGuardian ? "guardian" : "worker") : "main",
      title,
      role,
      type_name: typeName,
      model_opt: curModel,
      current_model: curModel,
      current_effort: curEffort,
      current_model_label: curModelLabel,
      state,
      focus: full?.focus || title,
      init_action_zh: initActionZh,
      latest_action: latestAction,
      latest_action_zh: latestActionZh,
      narrative_groups: narrativeGroups,
      step_count: full?.eventCount || spans.length,
      start_ts_ms: laneStartMs,
      end_ts_ms: laneEndMs,
      duration_s: durationS,
      model_switches,
      model_breakdown,
      turns,
      spans: spans.slice(-120),
      span_links: [],
    };
    orderedNodes.push(detail);

    const kids = (childrenByRawParent.get(rawId) || [])
      .map((kidRaw) => buildLane(kidRaw, depth + 1, prefixedId))
      .filter(Boolean);

    return {
      id: detail.id,
      short_id: detail.short_id,
      engine: "codex",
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

  const tree = buildLane(rawRoot, 0, "");
  const allLinks = [];
  for (const lane of orderedNodes) {
    if (!lane.parent_id) continue;
    const subName = lane.role || lane.type_name || lane.title || lane.short_id;
    const forkMs = lane.start_ts_ms || lane.turns[0]?.start_ts_ms || lane.spans[0]?.start_ts_ms || 0;
    allLinks.push({
      kind: "subagent",
      from_lane_id: lane.parent_id,
      to_lane_id: lane.id,
      call_id: "",
      ts_ms: forkMs,
      summary: `${subName} (L${lane.depth})`,
    });
    const isRunning = lane.state === "running";
    const returnMs = isRunning ? 0 : (lane.end_ts_ms || 0);
    const childDurS = returnMs > forkMs && forkMs > 0
      ? Math.round(((returnMs - forkMs) / 1000) * 10) / 10
      : (lane.duration_s || 0);
    allLinks.push({
      kind: "subagent_return",
      from_lane_id: lane.id,
      to_lane_id: lane.parent_id,
      call_id: "",
      ts_ms: returnMs,
      fork_ts_ms: forkMs,
      in_progress: isRunning,
      duration_s: childDurS,
      summary: isRunning ? `${subName} 执行中` : `${subName} 归来 (${childDurS}s)`,
    });
  }

  return finalizeTraceTimelineResult({
    t0,
    nowMs,
    targetRootId: `codex:${rawRoot}`,
    skippedWalNoShm: 0,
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
