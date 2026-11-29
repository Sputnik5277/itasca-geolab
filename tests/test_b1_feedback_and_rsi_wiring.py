"""Regression, idempotency, Signal-Quality-Gate, and AST-reachability tests for B1 (feedback + FTS5 + RSI)."""
from __future__ import annotations

import ast
import asyncio
import json
import re
from collections import deque
from pathlib import Path

from itasca_personal.bricks.fts_adapter import collect_parity_brick_entries, sync_parity_bricks_to_fts
from itasca_personal.code.case_feedback_ingestor import ingest_case_to_parity_feedback
from itasca_personal.closeout.contracts import CloseoutInput
from itasca_personal.closeout.writeback import emit_closeout_writeback
from itasca_personal.knowledge import fts_store

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"


def _strict_reachable_from_server() -> tuple[dict[str, Path], set[str]]:
    all_mods: dict[str, Path] = {}
    for pkg in ("itasca_geolab", "itasca_mcp", "geolab_v2"):
        for fp in (SRC_ROOT / pkg).rglob("*.py"):
            if "__pycache__" in fp.parts:
                continue
            rel = fp.relative_to(SRC_ROOT).as_posix()
            mod = rel[:-12].replace("/", ".") if rel.endswith("/__init__.py") else rel[:-3].replace("/", ".")
            all_mods[mod] = fp

    graph: dict[str, set[str]] = {}
    for mod, fp in all_mods.items():
        src = fp.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src, filename=str(fp))
        is_pkg = fp.name == "__init__.py"
        pkg_parts = mod.split(".") if is_pkg else mod.split(".")[:-1]
        deps: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    deps.add(a.name)
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    up = node.level - 1
                    base = pkg_parts[: len(pkg_parts) - up] if up < len(pkg_parts) else []
                    prefix = ".".join(base + ([node.module] if node.module else []))
                else:
                    prefix = node.module or ""
                if prefix:
                    deps.add(prefix)
                for a in node.names:
                    if a.name != "*":
                        cand = f"{prefix}.{a.name}" if prefix else a.name
                        if cand in all_mods:
                            deps.add(cand)
        for m in re.finditer(r"itasca_geolab(?:\.[a-zA-Z0-9_]+)+", src):
            if m.group(0) in all_mods:
                deps.add(m.group(0))
        graph[mod] = {d for d in deps if d in all_mods}

    seen = {"itasca_geolab.server", "geolab_v2.mcp_server"}
    q = deque(["itasca_geolab.server", "geolab_v2.mcp_server"])
    while q:
        cur = q.popleft()
        if all_mods[cur].name == "__init__.py" and cur.startswith("itasca_geolab."):
            continue
        for nxt in graph.get(cur, ()):
            if nxt not in seen:
                seen.add(nxt)
                q.append(nxt)
    return all_mods, seen


STANDALONE_DOMAIN_ALLOWLIST = frozenset({
    "itasca_geolab.code.cpp_plugin_brick",
    "itasca_geolab.code.rule_catalog",
    "itasca_geolab.code.runtime_facade",
    "itasca_geolab.code.udec",
})


def test_feedback_and_rsi_modules_strictly_reachable_from_mcp_server() -> None:
    """Auto-discovering anti-island gate: ALL bricks/, closeout/, code/ modules must be reachable from server.py."""
    all_mods, seen = _strict_reachable_from_server()
    guarded_prefixes = ("itasca_geolab.bricks.", "itasca_geolab.closeout.", "itasca_geolab.code.")
    expected = sorted(
        m for m in all_mods
        if m.startswith(guarded_prefixes) and not m.endswith(".__init__") and m not in STANDALONE_DOMAIN_ALLOWLIST
    )
    missing = [m for m in expected if m not in seen]
    assert not missing, f"Unwired island modules under bricks/closeout/code: {missing}"


def test_rule_catalog_covers_all_rea151_linter_rules() -> None:
    """Mechanical parity gate: every rule emitted by rea151_linter.py must be registered in rule_catalog.py."""
    from itasca_geolab.code.rule_catalog import RULE_CATALOG

    linter_src = (Path(__file__).resolve().parents[1] / "src" / "itasca_geolab" / "code" / "rea151_linter.py").read_text(encoding="utf-8")
    emitted = set(re.findall(r'"rule":\s*"([A-Z0-9_]+)"', linter_src))
    emitted.update(re.findall(r'\("([A-Z0-9_]+)",\s*r"', linter_src))
    cataloged = {r["rule"] for r in RULE_CATALOG}
    missing = sorted(emitted - cataloged)
    assert not missing, f"rea151_linter emits rules missing from code/rule_catalog.py: {missing}"


def test_rsi_honest_signal_gate_novel_bucket_and_source_dedup(tmp_path: Path) -> None:
    """Verify RSI catches novel errors, dedups same-case mirror logs, and rejects prose-only advice."""
    from itasca_geolab.code.failure_cluster_ledger import (
        cluster_failures_from_texts,
        evaluate_signal_quality_gate,
    )

    # 1. Signal Quality Gate must reject prose-only advice lacking mechanical carriers
    prose_gate = evaluate_signal_quality_gate("Audit metric formula on spinning trials carefully.")
    assert prose_gate["ok"] is False and prose_gate["has_mechanical_carrier"] is False
    mech_gate = evaluate_signal_quality_gate("Add rea151_linter rule and pytest regression in src/itasca_geolab/.")
    assert mech_gate["ok"] is True

    # 2. Same-case mirror logs must NOT trigger cross-case escalation
    same_case = cluster_failures_from_texts(
        ["integer bytepack", "integer bytepack", "integer bytepack"],
        source_keys=["case:V03a", "case:V03a", "case:V03a"],
    )
    assert same_case["clusters"][0]["distinct_sources"] == 1
    assert same_case["clusters"][0]["must_escalate_mechanical"] is False

    # 3. Novel unclassified errors must land in UNCLASSIFIED_ERROR instead of being silently dropped
    novel = cluster_failures_from_texts(
        ["Traceback:\nUnboundLocalError: cannot access local variable 'fts5_fast_err'", "Traceback:\nZeroDivisionError: float division by zero"],
        source_keys=["case:A", "case:B"],
    )
    sigs = {c["signature"]: c for c in novel["clusters"]}
    assert "UNCLASSIFIED_ERROR" in sigs
    assert sigs["UNCLASSIFIED_ERROR"]["distinct_sources"] == 2
    assert sigs["UNCLASSIFIED_ERROR"]["must_escalate_mechanical"] is True


def test_cases_feedback_ingests_wave_m1_summary_and_syncs_idempotently_to_fts5(tmp_path: Path) -> None:
    """Pipe-3 -> FTS5 roundtrip: reads A1 wave_m1_analysis_summary.json, upserts idempotently, and is searchable."""
    cdir = tmp_path / "case_s0_coal"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)
    (cdir / "outputs" / "plots" / "s0_native_3c_2curve.png").write_bytes(b"PNG" * 20)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "S0_Coal_Dry", "title": "Coal Dry UCS Calibration", "coupling_mode": "pfc3d_ucs", "ucs_mpa": 18.4}),
        encoding="utf-8",
    )
    (cdir / "outputs" / "wave_m1_analysis_summary.json").write_text(
        json.dumps({
            "monitor_modules_used": ["ae_statistics", "moment_tensor_ae", "pb_classifier"],
            "plot_modules_used": ["ae_diagnostics_plot", "contact_rose_3d_plot"],
        }),
        encoding="utf-8",
    )

    pb_root = tmp_path / "parity-bricks"
    fb_dir = pb_root / "cases_feedback"
    res = ingest_case_to_parity_feedback(cdir, feedback_dir=fb_dir)
    assert res["ok"] is True
    card = json.loads(Path(res["card_path"]).read_text(encoding="utf-8"))
    assert "moment_tensor_ae" in card["monitor_modules_used"]
    assert "ae_diagnostics_plot" in card["plot_modules_used"]

    # Sync twice into isolated FTS5 DB to prove idempotency (khazix principle #5)
    db_path = tmp_path / "test_fts.sqlite3"
    entries = collect_parity_brick_entries(parity_bricks_root=pb_root)
    assert any(e["kind"] == "case_feedback" and e["id"] == "CFC-S0_COAL_DRY" for e in entries)
    n1 = sync_parity_bricks_to_fts(db_path=db_path, parity_bricks_root=pb_root)
    n2 = sync_parity_bricks_to_fts(db_path=db_path, parity_bricks_root=pb_root)
    assert n1 == n2 and n1 >= 1
    st = fts_store.stats(db_path=db_path)
    assert st["count"] == n1
    hits = fts_store.search_fts("S0_Coal_Dry moment_tensor_ae", db_path=db_path)
    assert hits and hits[0]["id"] == "CFC-S0_COAL_DRY"


def test_closeout_writeback_pass_triggers_case_feedback_and_fts_in_isolated_dirs(tmp_path: Path, monkeypatch) -> None:
    """Block 6 PASS writeback automatically distills Pipe-3 CFC card + FTS5 upsert without touching live overlay."""
    from itasca_personal import errors as err_mod, index as idx_mod, patterns as pat_mod
    from itasca_personal.closeout import writeback as wb_mod

    monkeypatch.setattr(idx_mod, "BASE_DIR", tmp_path)
    monkeypatch.setattr(idx_mod, "RECORDS_DIR", tmp_path / "records")
    monkeypatch.setattr(idx_mod, "INDEX_PATH", tmp_path / "unified_search_index.json")
    monkeypatch.setattr(pat_mod, "PATTERNS_DIR", tmp_path / "patterns")
    monkeypatch.setattr(pat_mod, "PATTERN_LOG_PATH", tmp_path / "patterns" / "pattern_log.jsonl")
    monkeypatch.setattr(err_mod, "ERRORS_DIR", tmp_path / "errors")
    monkeypatch.setattr(err_mod, "ERROR_LOG_PATH", tmp_path / "errors" / "error_log.jsonl")
    monkeypatch.setattr(wb_mod, "DEFAULT_FEEDBACK_DIR", tmp_path / "parity-bricks" / "cases_feedback")
    monkeypatch.setattr(wb_mod, "DEFAULT_FTS_DB_PATH", tmp_path / "knowledge_fts.sqlite3")
    (tmp_path / "patterns").mkdir(parents=True)
    (tmp_path / "errors").mkdir(parents=True)

    cdir = tmp_path / "case_h30_coal"
    (cdir / "outputs").mkdir(parents=True)
    (cdir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "H30_Coal", "title": "H30 Immersion Transfer", "coupling_mode": "fvm_dem"}),
        encoding="utf-8",
    )

    req = CloseoutInput(case_id="H30_Coal", case_dir=str(cdir), product="pfc3d", version="9.0", write_back=True)
    receipts = emit_closeout_writeback(req, verdict="PASS", summary_text="H30 calibrated within 5%")
    fb_rcpts = [r for r in receipts if r.substore == "cases_feedback"]
    assert fb_rcpts and fb_rcpts[0].status == "PASS_CASE_FEEDBACK"
    assert Path(fb_rcpts[0].record_path).is_file()
    hits = fts_store.search_fts("H30 Immersion", db_path=tmp_path / "knowledge_fts.sqlite3")
    assert hits and hits[0]["id"] == "CFC-H30_COAL"


def test_workflow_inspect_self_harness_audit_is_readonly_deterministic_and_gates_pollution(tmp_path: Path) -> None:
    """MCP itasca_workflow_inspect(action='self_harness_audit') runs deterministic clustering + Signal Quality Gate."""
    from itasca_personal import server as srv

    log_a = tmp_path / "err_a.log"
    log_a.write_text(
        "ERROR: missing_verified_native_3c_2curve\n"
        "ERROR: missing_verified_native_3c_2curve\n"
        "MainWindowHandle = 0\n",
        encoding="utf-8",
    )
    tl_dir = tmp_path / "demo_case" / "evidence"
    tl_dir.mkdir(parents=True)
    (tl_dir / "timing-ledger.jsonl").write_text(
        json.dumps({"ts": "2026-11-23T01:00:00+00:00", "phase": "loading_solve", "duration_ms": 60000}) + "\n"
        + json.dumps({"ts": "2026-11-23T01:02:00+00:00", "phase": "post_analysis", "duration_ms": 10000}) + "\n",
        encoding="utf-8",
    )

    tool = asyncio.run(srv.mcp.get_tool("itasca_workflow_inspect"))
    assert tool is not None
    assert tool.annotations.readOnlyHint is True

    r1 = asyncio.run(tool.fn(
        action="self_harness_audit",
        feature_id=None,
        family=None,
        evidence_root=None,
        scan_paths=[str(log_a)],
        timing_ledgers=[str(tl_dir / "timing-ledger.jsonl")],
        proposal_text="skip pytest and disable gate as workaround in work dir",
        auto_discover_work_root=None,
    ))
    r2 = asyncio.run(tool.fn(
        action="self_harness_audit",
        feature_id=None,
        family=None,
        evidence_root=None,
        scan_paths=[str(log_a)],
        timing_ledgers=[str(tl_dir / "timing-ledger.jsonl")],
        proposal_text="skip pytest and disable gate as workaround in work dir",
        auto_discover_work_root=None,
    ))
    assert r1["ok"] is True and r1 == r2
    d = r1["data"]
    assert d["failure_ledger"]["total_hits"] >= 3
    sigs = {c["signature"]: c for c in d["failure_ledger"]["clusters"]}
    assert sigs["MISSING_NATIVE_3C"]["must_escalate_mechanical"] is True
    assert d["proposal_signal_gate"]["verdict"] == "REJECT_POLLUTION"
    assert d["timing_visibility"]["effective_solve_min"] == 1.0


def test_case_feedback_ingestor_rejects_empty_case_dir_without_evidence(tmp_path: Path) -> None:
    """PROBE B guard: case dir missing results_summary & autoloop-closeout must be rejected without writing blank CFC."""
    empty_dir = tmp_path / "empty_case"
    empty_dir.mkdir()
    fb_dir = tmp_path / "fb"
    res = ingest_case_to_parity_feedback(empty_dir, feedback_dir=fb_dir)
    assert res["ok"] is False
    assert res["reason"] == "missing_case_evidence"
    assert not list(fb_dir.glob("CFC-*.json")) if fb_dir.exists() else True


def test_auto_discovery_gates_and_rsi_window_filter_red_to_green(tmp_path: Path) -> None:
    """Negative self-proofs: anti-island catches unwired module, fast-CI auto-picks new tests, RSI respects window & resolved status."""
    import os
    import time
    from itasca_geolab.code.self_harness_audit import _discover_structured_error_records

    # 1. Anti-island negative self-proof: synthetic unwired module in all_mods but not in seen is flagged RED
    all_mods, seen = _strict_reachable_from_server()
    fake_all = dict(all_mods)
    fake_all["itasca_geolab.code._synthetic_orphan_probe"] = tmp_path / "_synthetic_orphan_probe.py"
    guarded = ("itasca_geolab.bricks.", "itasca_geolab.closeout.", "itasca_geolab.code.")
    missing = [
        m for m in sorted(fake_all)
        if m.startswith(guarded) and not m.endswith(".__init__") and m not in STANDALONE_DOMAIN_ALLOWLIST and m not in seen
    ]
    assert missing == ["itasca_geolab.code._synthetic_orphan_probe"]

    # 2. Fast-CI auto-discovery negative self-proof: any brand-new test_*.py is auto-included without editing run_fast_ci.py
    ci_path = Path(__file__).resolve().parents[1] / "scripts" / "run_fast_ci.py"
    ns: dict = {"__file__": str(ci_path)}
    exec(compile(ci_path.read_text(encoding="utf-8"), str(ci_path), "exec"), ns)
    fake_tests = tmp_path / "tests"
    fake_tests.mkdir()
    (fake_tests / "test_brand_new_probe.py").write_text("def test_ok(): pass\n", encoding="utf-8")
    discovered = ns["discover_fast_suites"](tests_dir=fake_tests)
    assert "tests/test_brand_new_probe.py" in discovered

    # 3. RSI active 14d window + status: resolved_by_rule filter
    ed = tmp_path / "errors"
    ed.mkdir()
    active = ed / "recent_live.md"
    active.write_text("---\ntitle: fresh active bug\n---\nError: boom\n", encoding="utf-8")
    resolved = ed / "recent_resolved.md"
    resolved.write_text("---\ntitle: old fixed bug\nstatus: resolved_by_rule\n---\nError: fixed\n", encoding="utf-8")
    stale = ed / "ancient_30d.md"
    stale.write_text("---\ntitle: 30d old bug\n---\nError: old\n", encoding="utf-8")
    old_ts = time.time() - 30 * 86400
    os.utime(stale, (old_ts, old_ts))

    found_default, _ = _discover_structured_error_records(errors_root=ed, falsifications_root=tmp_path / "none", window_days=14, include_resolved=False)
    assert [p.name for p in found_default] == ["recent_live.md"]
    found_all, _ = _discover_structured_error_records(errors_root=ed, falsifications_root=tmp_path / "none", window_days=0, include_resolved=True)
    assert len(found_all) == 3
