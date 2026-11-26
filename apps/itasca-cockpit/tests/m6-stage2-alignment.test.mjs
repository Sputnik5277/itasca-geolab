import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { runInNewContext } from "node:vm";
import { fileURLToPath } from "node:url";

import { evaluatePromotionGate } from "../bin/promotion-gate.mjs";
import { computeAssetLineage } from "../bin/asset-lineage.mjs";
import { buildTraceTimeline } from "../bin/trace-timeline.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PLUGIN_ROOT = path.resolve(__dirname, "..");
const KICKOFF_SCRIPT = "/Users/l/.gemini/config/scripts/render_sim_kickoff.py";

test("B4-1: isCaseVetoed forbids _ prefix cross-contamination and enforces unidirectional parent->child veto across all 5 families", () => {
  const res = evaluatePromotionGate({
    closeoutVetoes: ["V03_Compare", "Parent_Bad"],
    ppcCards: [
      { card_id: "PPC-BASE", case_id: "V03_Baseline", evidence_status: "verified_on_case", grade_c_total: 2, grade_c_calibrated: 2 },
      { card_id: "PPC-CHILD", case_id: "CMP_Child_1", parent_case_id: "Parent_Bad", evidence_status: "verified_on_case", grade_c_total: 1, grade_c_calibrated: 1 },
      { card_id: "PPC-PARENT-OK", case_id: "V03", evidence_status: "verified_on_case", grade_c_total: 1, grade_c_calibrated: 1 },
    ],
    errataItems: [
      { errata_id: "ERRATA-BASE", case_id: "V03_Baseline", admission_stage: "PROMOTED", evidence_tier: "L2" },
      { errata_id: "ERRATA-CHILD", case_id: "CMP_Child_2", derived_from: "Parent_Bad", admission_stage: "PROMOTED", evidence_tier: "L2" },
    ],
    presetItems: [
      { preset_id: "PRESET-BASE", source_case_id: "V03_Baseline", admission_stage: "PROMOTED" },
    ],
    contrastItems: [
      { contrast_id: "CONTRAST-BASE", case_id: "V03_Baseline", admission_stage: "PROMOTED" },
    ],
    incidents: [
      { id: "INC-BASE", case_id: "V03_Baseline", status: "VERIFIED", trigger: "T1" },
      { id: "INC-CHILD", case_id: "CMP_Child_3", base_case_id: "Parent_Bad", status: "VERIFIED", trigger: "T2" },
    ],
  });

  const byId = new Map(res.items.map((x) => [x.id, x]));
  assert.equal(byId.get("PPC-BASE")?.state, "PROMOTED");
  assert.equal(byId.get("PPC-PARENT-OK")?.state, "PROMOTED");
  assert.equal(byId.get("ERRATA-BASE")?.state, "PROMOTED");
  assert.equal(byId.get("PRESET-BASE")?.state, "PROMOTED");
  assert.equal(byId.get("CONTRAST-BASE")?.state, "PROMOTED");
  assert.equal(byId.get("INC-BASE")?.state, "PROMOTED");

  // Unidirectional parent -> child demotion
  assert.equal(byId.get("PPC-CHILD")?.state, "DEMOTED");
  assert.equal(byId.get("ERRATA-CHILD")?.state, "DEMOTED");
  assert.equal(byId.get("INC-CHILD")?.state, "DEMOTED");
});

test("B4-2: RSI stage=held and rsi_policy approved_held semantics are surfaced without dryrun mislabeling", () => {
  const res = evaluatePromotionGate({
    autoRules: [
      {
        rule_id: "RSI-HELD-1",
        cluster_sig: "CONTRAST:C-1",
        stage: "held",
        admission_state: "HELD",
        source_cases: ["CMP_A", "TEST_X"],
        submit_hits: 0,
        formal_evals: 0,
        fail_ratio: 0,
      },
      {
        rule_id: "RSI-HELD-APPR",
        cluster_sig: "CONTRAST:C-2",
        stage: "held",
        admission_state: "HELD",
        source_cases: ["CMP_A"],
        approved_target: "warn",
        submit_hits: 0,
        formal_evals: 0,
        fail_ratio: 0,
      },
    ],
  });

  const byId = new Map(res.items.map((x) => [x.id, x]));
  const r1 = byId.get("RSI-HELD-1");
  const r2 = byId.get("RSI-HELD-APPR");
  assert.equal(r1?.state, "HELD");
  assert.match(r1?.reason || "", /held|挂起/i);
  assert.doesNotMatch(r1?.reason || "", /灰度试跑/);
  assert.doesNotMatch(r1?.gap || "", /hits 0\/3/);
  assert.match(r1?.gap || "", /approved_held|DRYRUN/i);

  assert.equal(r2?.state, "HELD");
  assert.match(r2?.reason || "", /warn/i);
  assert.match(r2?.gap || "", /warn/i);
});

test("B5-1: SKIPPED/ERROR/empty writeback receipts do NOT mark M7->M2 done, while real V01-V04 receipts do", () => {
  const fakeCompare = computeAssetLineage({
    caseId: "CMP_Isolated",
    facts: {
      writeback_detected: false,
      closeout_meta: {
        accepted: true,
        writeback_receipts: [
          { module_id: "M7", substore: "none", status: "SKIPPED", skip_reason: "write_back_false" },
          { module_id: "M6", substore: "errors", status: "ERROR" },
          { module_id: "M2", substore: "parity_bricks_ppc", status: "REJECTED" },
        ],
      },
    },
  });
  const m7Fake = fakeCompare.closed_loops.find((x) => x.id === "M7->M2");
  assert.equal(m7Fake?.status, "idle");
  assert.equal(m7Fake?.count, 0);
  assert.doesNotMatch(m7Fake?.detail || "", /已回写/);

  const realFormal = computeAssetLineage({
    caseId: "V03b_Han2022_Coal_Water_BTS",
    facts: {
      writeback_detected: true,
      closeout_meta: {
        accepted: true,
        writeback_receipts: [
          { module_id: "M6", substore: "patterns", status: "PASS_PATTERN" },
          { module_id: "M6", substore: "errors", status: "SKIPPED" },
          { module_id: "M2", substore: "errata", status: "WATCH_ERRATA" },
          { module_id: "M7", substore: "closeout", status: "CONSOLIDATED" },
        ],
      },
    },
  });
  const m7Real = realFormal.closed_loops.find((x) => x.id === "M7->M2");
  assert.equal(m7Real?.status, "done");
  assert.equal(m7Real?.count, 3);
  assert.match(m7Real?.detail || "", /已回写 3 项/);
});

test("B5-2: later FAILED/REJECTED/accepted=false CLOSEOUT_CONSOLIDATED overrides earlier PASS and blocks settling", () => {
  for (const failPayload of [
    { verdict: "FAILED" },
    { status: "REJECTED" },
    { verdict: "PASS", accepted: false },
  ]) {
    const al = computeAssetLineage({
      caseId: "CMP_CloseoutFail",
      facts: { closeout_rejected: false },
      lineageEvents: [
        { event_id: "e1", event_type: "TRIAL_FAILED", ts: 1795600010, payload: { reason: "boom" } },
        { event_id: "e2", event_type: "CLOSEOUT_CONSOLIDATED", ts: 1795600030, payload: { verdict: "PASS" } },
        { event_id: "e3", event_type: "CLOSEOUT_CONSOLIDATED", ts: 1795600050, payload: failPayload },
      ],
    });
    assert.equal(al.rework_edges.length > 0, true);
    assert.equal(al.rework_edges[0].settled, false);
    const m7 = al.modules.find((m) => m.id === "post_processing");
    assert.notEqual(m7?.status, "done");
  }
});

test("9-Events-1: PIPELINE_STAGE_COMPLETED & RENDER_COMPLETED map to M2/M3+M4/M5(plot) with failure protection", () => {
  const okLin = computeAssetLineage({
    caseId: "CMP_PipeOk",
    lineageEvents: [
      { event_id: "p1", event_type: "PIPELINE_STAGE_COMPLETED", ts: 1795600010, payload: { stage: "theory", ok: true } },
      { event_id: "p2", event_type: "PIPELINE_STAGE_COMPLETED", ts: 1795600020, payload: { stage: "assemble", ok: true } },
      { event_id: "p3", event_type: "PIPELINE_STAGE_COMPLETED", ts: 1795600030, payload: { stage: "plot_plan", ok: true } },
      { event_id: "p4", event_type: "PIPELINE_STAGE_COMPLETED", ts: 1795600040, payload: { stage: "roadmap", ok: true } },
      { event_id: "r1", event_type: "RENDER_COMPLETED", ts: 1795600050, payload: { status: "SUCCEEDED", operation: "render" } },
    ],
  });
  const evs = okLin.causal_chain.loop_events;
  assert.equal(evs[0].from, "theory");
  assert.equal(evs[0].to, "theory");
  assert.equal(evs[1].from, "code");
  assert.equal(evs[1].to, "monitor");
  assert.equal(evs[2].to, "plot");
  assert.equal(evs[3].to, "plot");
  assert.equal(evs[4].from, "plot");
  assert.equal(evs[4].to, "plot");
  assert.equal(evs.every((e) => !e.is_backjump), true);

  const failLin = computeAssetLineage({
    caseId: "CMP_PipeFail",
    lineageEvents: [
      { event_id: "pf1", event_type: "PIPELINE_STAGE_COMPLETED", ts: 1795600010, payload: { stage: "roadmap", ok: false } },
      { event_id: "rf1", event_type: "RENDER_COMPLETED", ts: 1795600020, payload: { status: "CRASHED", operation: "render", error: "OOM" } },
    ],
  });
  const plotMod = failLin.modules.find((m) => m.id === "plot");
  assert.notEqual(plotMod?.status, "done");
  assert.equal(failLin.causal_chain.loop_events.every((e) => e.is_backjump === true), true);
});

test("9-Events-2: trace-timeline normalizes PIPELINE_STAGE_COMPLETED, RENDER_COMPLETED, and CLOSEOUT_FAIL badges", () => {
  const tl = buildTraceTimeline({
    agyDataDir: "/tmp/nonexistent-agy-dir-stage2",
    DatabaseSyncCtor: function () {},
    lineageEvents: [
      { event_id: "1", event_type: "PIPELINE_STAGE_COMPLETED", ts: 1795600010, payload: { stage: "theory", ok: true } },
      { event_id: "2", event_type: "PIPELINE_STAGE_COMPLETED", ts: 1795600020, payload: { stage: "assemble", ok: true } },
      { event_id: "3", event_type: "PIPELINE_STAGE_COMPLETED", ts: 1795600030, payload: { stage: "plot_plan", ok: true } },
      { event_id: "4", event_type: "PIPELINE_STAGE_COMPLETED", ts: 1795600040, payload: { stage: "roadmap", ok: false } },
      { event_id: "5", event_type: "RENDER_COMPLETED", ts: 1795600050, payload: { status: "SUCCEEDED" } },
      { event_id: "6", event_type: "RENDER_COMPLETED", ts: 1795600060, payload: { status: "CRASHED", error: "OOM" } },
      { event_id: "7", event_type: "CLOSEOUT_CONSOLIDATED", ts: 1795600070, payload: { verdict: "REJECTED" } },
    ],
  });
  const mk = tl.lineage_markers;
  assert.equal(mk[0].badge, "PIPE:THEORY");
  assert.equal(mk[0].to_stage, "M2");
  assert.equal(mk[1].badge, "PIPE:ASSEMBLE");
  assert.equal(mk[1].from_stage, "M3");
  assert.equal(mk[1].to_stage, "M4");
  assert.equal(mk[2].badge, "PIPE:PLOT");
  assert.equal(mk[2].to_stage, "M5");
  assert.equal(mk[3].badge, "PIPE:ROADMAP!");
  assert.equal(mk[3].is_backjump, true);
  assert.equal(mk[4].badge, "RENDER_OK");
  assert.equal(mk[4].to_stage, "M5");
  assert.equal(mk[5].badge, "RENDER_FAIL");
  assert.equal(mk[5].is_backjump, true);
  assert.equal(mk[6].badge, "CLOSEOUT_FAIL");
  assert.equal(mk[6].is_backjump, true);
});

test("Server wiring: lineage payload allowlists, rsi_policy, _writeback_detected, CMP_/SMOKE_ regex, and pinned rootId", () => {
  const srvSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  const allowMatches = srvSrc.match(/"stage",\s*"ok",\s*"operation",\s*"exit_code",\s*"accepted"/g) || [];
  assert.equal(allowMatches.length, 2, "Both lineage-events.jsonl readers must allow stage/ok/operation/exit_code/accepted");
  assert.match(srvSrc, /rsi_policy\.json/);
  assert.match(srvSrc, /latest_case_whitebox/);
  assert.match(srvSrc, /_substantive_rcpts/);
  assert.doesNotMatch(srvSrc, /_clsd\.get\("accepted"\) is True[\s\S]{0,160}_writeback_detected = True/);
  assert.match(srvSrc, /CMP\|SMOKE/);
  assert.match(srvSrc, /pinnedRootId/);
});

test("Server concurrency: singleflight parity calls never strip remote_pools from concurrent callers", async () => {
  const src = fs.readFileSync(path.join(PLUGIN_ROOT, "bin", "server.mjs"), "utf8");
  const sfStart = src.indexOf("function singleflight(");
  const sfEnd = src.indexOf("\n}", sfStart) + 2;
  const sfCode = src.slice(sfStart, sfEnd);
  const regPos = src.indexOf('"cockpit_parity_evolution"');
  const handlerStart = src.indexOf("  async ({", regPos);
  const handlerEnd = src.indexOf("\n  },\n);", handlerStart) + 4;
  const handlerCode = src.slice(handlerStart, handlerEnd);

  const inFlightProbes = new Map();
  const remotePools = ["M1", "M2", "M3", "M4", "M6", "M7"].map((id) => ({ id, count: 1, promo_counts: { PROMOTED: 1, WATCH: 0, HELD: 0, DEMOTED: 0 }, intake_hits: 0 }));
  const ctx = {
    performance,
    Buffer,
    inFlightProbes,
    runSimPython: async () => ({ ok: true, remote_pools: remotePools, matrix: [], recent_incidents: [], ppc_cards: [] }),
    PY_PARITY_EVOLUTION: "",
    evaluatePromotionGate: () => ({ counts: { PROMOTED: 0, HELD: 0, WATCH: 0, DEMOTED: 0 }, total: 0, items: [] }),
    buildProvenanceSummary: () => ({ ok: true }),
    defaultProvenanceDir: () => "/tmp/nonexistent-prov",
    readMacVisualGalleryPool: () => ({ summary: { id: "M5", count: 1, promo_counts: { PROMOTED: 1, WATCH: 0, HELD: 0, DEMOTED: 0 }, intake_hits: 0 }, allItems: [] }),
    enforceToolPayloadBudget: (x) => x,
  };
  const fn = runInNewContext(`${sfCode}\n(${handlerCode})`, ctx);
  const [r1, r2] = await Promise.all([fn({}), fn({})]);
  const pools1 = Array.from(r1.structuredContent?.asset_catalog?.pools || [], (p) => p.id);
  const pools2 = Array.from(r2.structuredContent?.asset_catalog?.pools || [], (p) => p.id);
  assert.deepEqual(pools1, ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]);
  assert.deepEqual(pools2, ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]);
});

test("Frontend static contracts: 7 primitives in links.ts, div resting card, traceRootId guard, cache clear + pagination", () => {
  const linksSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "links.ts"), "utf8");
  const pulseSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "pulse.ts"), "utf8");
  const ftsSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "tabs", "fts.ts"), "utf8");
  const uiSrc = fs.readFileSync(path.join(PLUGIN_ROOT, "src", "ui.ts"), "utf8");

  assert.doesNotMatch(linksSrc, /6\s*原语|\?\?\s*6/);
  assert.match(pulseSrc, /<div[^>]*id="pulse-resting-catalog"/);
  assert.doesNotMatch(pulseSrc, /<button[^>]*id="pulse-resting-catalog"/);
  assert.match(pulseSrc, /store\.traceRootId\s*===\s*root\.id/);
  assert.match(pulseSrc, /sel\.onchange[\s\S]{0,260}fetchTraceTimeline\(sel\.value,\s*true\)/);
  assert.match(ftsSrc, /clearPoolDetailCache/);
  assert.match(ftsSrc, /btn-pool-more/);
  assert.match(uiSrc, /clearPoolDetailCache/);
});

test("B7: render_sim_kickoff.py enforces 7 primitives, trace_id, udec non-render route, no cockpit_list_cases, and protected prefix guard", () => {
  const outUdec = execFileSync("python3", [
    KICKOFF_SCRIPT,
    "--case-id", "CMP_Udec_Smoke",
    "--mode", "compare",
    "--engine", "udec",
    "--validate",
  ], { encoding: "utf8" });
  assert.match(outUdec, /itasca_pipeline/);
  assert.match(outUdec, /trace_id/);
  assert.match(outUdec, /tools_count=7/);
  assert.doesNotMatch(outUdec, /itasca_render\(product="udec"/);
  assert.doesNotMatch(outUdec, /cockpit_list_cases/);

  for (const badId of ["V03_Compare", "V03b_Han2022_v2_Compare", "S08_PFC3D_Brazilian_Splitting_Followup"]) {
    assert.throws(() => {
      execFileSync("python3", [KICKOFF_SCRIPT, "--case-id", badId, "--mode", "compare"], { stdio: "pipe" });
    }, /Command failed/);
  }
});
