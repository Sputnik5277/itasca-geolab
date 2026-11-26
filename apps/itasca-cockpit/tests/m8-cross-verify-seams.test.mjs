import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

import {
  computeAssetLineage,
  isSubstantiveWritebackReceipt,
} from "../bin/asset-lineage.mjs";
import { buildTraceTimeline } from "../bin/trace-timeline.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const SERVER_SRC = fs.readFileSync(path.join(ROOT, "bin", "server.mjs"), "utf-8");

test("B1: computeAssetLineage recognizes Stage 1 admitted:false VERIFY_GATE_HIT and fts_ids/error_ids/capability_rule_ids INTAKE_HYDRATED", () => {
  const al = computeAssetLineage({
    caseId: "SMOKE_B1_Check",
    facts: { files: [], closeout_meta: { writeback_receipts: [] } },
    lineageEvents: [
      {
        event_id: "ev-intake",
        event_type: "INTAKE_HYDRATED",
        ts: 1795666800.1,
        trace_id: "trc-b1",
        job_id: "case:SMOKE_B1_Check",
        payload: {
          query: "V04 coal pillar",
          fts_ids: ["FTS-1", "FTS-2"],
          error_ids: ["ERR-1"],
          capability_rule_ids: ["REA151_01"],
        },
      },
      {
        event_id: "ev-verify",
        event_type: "VERIFY_GATE_HIT",
        ts: 1795666810.5,
        trace_id: "trc-b1",
        job_id: "case:SMOKE_B1_Check",
        payload: {
          admitted: false,
          intercepted_by: ["REA151_SOLVE_AND_CYCLES"],
          warned_by: [],
        },
      },
    ],
  });

  assert.ok(al.rework_count >= 1, `expected rework_count >= 1, got ${al.rework_count}`);
  const vEv = al.causal_chain.loop_events.find((e) => e.event_type === "VERIFY_GATE_HIT");
  assert.ok(vEv, "VERIFY_GATE_HIT loop event missing");
  assert.equal(vEv.is_backjump, true);
  assert.match(vEv.summary, /REA151_SOLVE_AND_CYCLES/);

  const iEv = al.causal_chain.loop_events.find((e) => e.event_type === "INTAKE_HYDRATED");
  assert.ok(iEv, "INTAKE_HYDRATED loop event missing");
  assert.match(iEv.summary, /4 项/);
  assert.deepEqual(
    [...al.causal_chain.prov_used].sort(),
    ["ERR-1", "FTS-1", "FTS-2", "REA151_01"],
  );
});

test("B1: buildTraceTimeline classifies Stage 1 admitted:false VERIFY_GATE_HIT as VERIFY_FAIL backjump", () => {
  const tl = buildTraceTimeline({
    agyDataDir: "/tmp/nonexistent-agy-b1-test",
    DatabaseSyncCtor: DatabaseSync,
    lineageEvents: [
      {
        event_id: "ev-verify-1",
        event_type: "VERIFY_GATE_HIT",
        ts: 1795666810.5,
        trace_id: "trc-b1",
        job_id: "case:SMOKE_B1_Check",
        payload: {
          admitted: false,
          intercepted_by: ["REA151_SOLVE_AND_CYCLES"],
          warned_by: [],
        },
      },
    ],
    clockOffsetMs: 0,
  });

  assert.equal(tl.ok, true);
  const mk = (tl.lineage_markers || []).find((m) => m.event_type === "VERIFY_GATE_HIT");
  assert.ok(mk, "expected VERIFY_GATE_HIT marker in timeline");
  assert.equal(mk.badge, "VERIFY_FAIL");
  assert.equal(mk.is_backjump, true);
  assert.match(mk.summary, /REA151_SOLVE_AND_CYCLES/);
});

test("B1/B4: server.mjs preserves admitted/intercepted_by/intake IDs and discovers lineage-events when case_id is empty", () => {
  for (const key of [
    "admitted",
    "intercepted_by",
    "warned_by",
    "fts_ids",
    "error_ids",
    "capability_rule_ids",
  ]) {
    const matches = SERVER_SRC.match(new RegExp(`["']${key}["']`, "g")) || [];
    assert.ok(
      matches.length >= 2,
      `expected server.mjs to whitelist '${key}' in both PY_LIST_CASES and PY_CASE_TIMING_SPANS (found ${matches.length})`,
    );
  }
  assert.match(
    SERVER_SRC,
    /cases_root\.glob\("\*\/evidence\/lineage-events\.jsonl"\)/,
    "B4: PY_CASE_TIMING_SPANS must fallback-discover */evidence/lineage-events.jsonl when case_id is empty",
  );
});

test("B7: isSubstantiveWritebackReceipt and server.mjs reject FAIL_ERROR and PARTIAL_FTS_FAILED", () => {
  for (const bad of [
    "",
    "SKIPPED",
    "SKIP_WRITE_BACK_FALSE",
    "ERROR",
    "FAIL_ERROR",
    "PARTIAL_FTS_FAILED",
    "FAILED",
    "REJECTED",
    "DRY_RUN",
    "NOOP",
  ]) {
    assert.equal(
      isSubstantiveWritebackReceipt({ status: bad, substore: "parity_bricks" }),
      false,
      `expected status='${bad}' to be non-substantive`,
    );
  }
  for (const good of ["VERIFIED_THEORY_BUNDLE", "CONSOLIDATED", "PACKAGED_RO_CRATE", "WATCH_ERRATA"]) {
    assert.equal(
      isSubstantiveWritebackReceipt({ status: good, substore: "parity_bricks" }),
      true,
      `expected status='${good}' to be substantive`,
    );
  }
  assert.match(
    SERVER_SRC,
    /SKIP\|ERROR\|FAIL\|REJECT\|DRY_RUN\|NOOP|any\(tok in .* for tok in \("SKIP", "ERROR", "FAIL"/,
    "B7: server.mjs must filter FAIL/ERROR/SKIP substrings on _substantive_rcpts",
  );
});

test("B8/B9: server.mjs never connects directly to v2-workflow.sqlite3 and verifies snapshot consistency in _open_v2_db_ro", () => {
  const directConnects = SERVER_SRC.match(/connect\(f"file:\{_(?:v2_db_p|v2_db_audit)\}\?mode=ro"/g) || [];
  assert.equal(
    directConnects.length,
    0,
    `B8: found direct sqlite3.connect bypassing _open_v2_db_ro: ${directConnects.join(", ")}`,
  );
  assert.match(
    SERVER_SRC,
    /v2_db_concurrent_checkpoint/,
    "B9: _open_v2_db_ro must detect concurrent checkpoint via stat pre/post check and warn",
  );
  assert.match(
    SERVER_SRC,
    /outputs"\s*\/\s*"code"\s*\/\s*"assembly_manifest\.json/,
    "Pulse resting whitebox card must check outputs/code/assembly_manifest.json",
  );
  assert.match(
    SERVER_SRC,
    /outputs"\s*\/\s*"monitor"\s*\/\s*"probe_manifest\.json/,
    "Pulse resting whitebox card must check outputs/monitor/probe_manifest.json",
  );
});
