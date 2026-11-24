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
    for pkg in ("itasca_geolab", "itasca_mcp"):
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

    seen = {"itasca_geolab.server"}
    q = deque(["itasca_geolab.server"])
    while q:
        cur = q.popleft()
        if all_mods[cur].name == "__init__.py" and cur.startswith("itasca_geolab."):
            continue
        for nxt in graph.get(cur, ()):
            if nxt not in seen:
                seen.add(nxt)
                q.append(nxt)
    return all_mods, seen


def test_feedback_and_rsi_modules_strictly_reachable_from_mcp_server() -> None:
    """Anti-island mechanical gate: Pipe-3 ingestor & RSI clustering must be strictly reachable from server.py."""
    _, seen = _strict_reachable_from_server()
    required = [
        "itasca_geolab.code.case_feedback_ingestor",
        "itasca_geolab.code.failure_cluster_ledger",
        "itasca_geolab.code.self_harness_audit",
        "itasca_geolab.bricks.fts_adapter",
        "itasca_geolab.bricks.pid_resolver",
        "itasca_geolab.bricks.falsification",
        "itasca_geolab.bricks.promoter",
        "itasca_geolab.closeout.asset_packager",
        "itasca_geolab.code.env_fingerprint",
    ]
    missing = [m for m in required if m not in seen]
    assert not missing, f"Unwired B1 feedback/RSI island modules: {missing}"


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
    from itasca_personal import errors as err_mod, patterns as pat_mod
    from itasca_personal.closeout import writeback as wb_mod

    monkeypatch.setattr(pat_mod, "PATTERNS_DIR", tmp_path / "patterns")
    monkeypatch.setattr(err_mod, "ERRORS_DIR", tmp_path / "errors")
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
