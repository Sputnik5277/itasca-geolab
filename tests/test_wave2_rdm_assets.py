"""Wave 2 RDM Asset Tests: BS6 (RO-Crate + PROV + .sav tiering), BS5 (metrics_lock), BS4 (physics_falsification)."""
from __future__ import annotations

import json
from pathlib import Path

from itasca_geolab.bricks.falsification import record_physics_falsification
from itasca_geolab.bricks.fts_adapter import collect_parity_brick_entries
from itasca_geolab.bricks.tools import run_parity_bricks_action
from itasca_geolab.closeout.asset_packager import (
    build_sav_tiering_audit,
    flatten_numeric_metrics,
    package_case_research_object,
)
from itasca_geolab.closeout.contracts import CloseoutInput
from itasca_geolab.closeout.writeback import emit_closeout_writeback


def test_bs5_bs6_nested_metrics_lock_and_rocrate(tmp_path: Path) -> None:
    cdir = tmp_path / "S99_Test_Case"
    (cdir / "outputs" / "plots").mkdir(parents=True)
    (cdir / "evidence").mkdir(parents=True)

    # Nested-only results_summary (like S05/S08/S09 — BUG-3 regression guard!)
    summary = {
        "case_id": "S99",
        "measured": {"ucs_mpa": 64.5, "bts_mpa": 5.12},
        "branches": [{"name": "dry", "peak_mpa": 76.5}, {"name": "wet", "peak_mpa": 58.2}],
        "stage_timings_sec": {"compaction_sec": 12.5, "solve_sec": 88.0},
    }
    (cdir / "outputs" / "results_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (cdir / "outputs" / "plots" / "STD-01.png").write_bytes(b"\x89PNG\r\n\x1a\nfake-png-bytes")
    # Fake Tier-1 .sav file (must NEVER be deleted by packager!)
    sav_file = cdir / "specimen_final.sav"
    sav_file.write_bytes(b"0" * 4096)

    metrics, timings = flatten_numeric_metrics(summary)
    assert metrics["measured.ucs_mpa"] == 64.5
    assert metrics["branches[dry].peak_mpa"] == 76.5
    assert "stage_timings_sec.solve_sec" in timings
    assert "stage_timings_sec.solve_sec" not in metrics

    res = package_case_research_object(cdir, verdict="PASS", paper_id="PPC-TEST-99")
    assert res["ok"] is True
    assert res["metrics_count"] == 4
    assert sav_file.is_file(), "BS6 packager must NEVER auto-delete .sav files"

    lock = json.loads((cdir / "outputs" / "metrics_lock.json").read_text(encoding="utf-8"))
    assert lock["schema_version"] == "1.0"
    assert lock["metrics"]["measured.bts_mpa"] == 5.12
    sha_before = lock["metrics_lock_sha256"]

    # Mutate summary metric -> metrics_lock_sha256 MUST change (staleness detection)
    summary["measured"]["bts_mpa"] = 5.99
    (cdir / "outputs" / "results_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    res2 = package_case_research_object(cdir, verdict="PASS")
    assert res2["metrics_lock_sha256"] != sha_before

    # Verify RO-Crate 1.1 + W3C PROV graph & Tier-0/1 audit
    crate = json.loads((cdir / "ro-crate-metadata.json").read_text(encoding="utf-8"))
    assert crate["schema_version"] == "1.0"
    graph_ids = {n["@id"] for n in crate["@graph"]}
    assert "./" in graph_ids and "#activity-closeout" in graph_ids
    ds = next(n for n in crate["@graph"] if n["@id"] == "./")
    assert ds["storage_tiering"]["auto_delete_enabled"] is False
    assert ds["storage_tiering"]["tier1_sav_files"] == 1
    assert build_sav_tiering_audit(cdir)["tier1_sav_files"] == 1


def test_bs4_physics_falsification_and_isolation(tmp_path: Path) -> None:
    pb = tmp_path / "parity-bricks"
    (pb / "theory").mkdir(parents=True)
    (pb / "sim").mkdir(parents=True)
    (pb / "papers").mkdir(parents=True)
    (pb / "compositions").mkdir(parents=True)

    # Incomplete hypothesis rejected
    bad = record_physics_falsification(
        "PF-BAD", rejected_hypothesis="", counter_evidence="x", resolution="", parity_bricks_root=pb, sync_fts=False
    )
    assert bad["ok"] is False and bad["status"] == "REJECTED_INCOMPLETE"

    # Valid falsification card written & collected by fts_adapter
    ok = record_physics_falsification(
        "PF-TEST-FLOW-RULE",
        rejected_hypothesis="Associated flow rule Q=F reproduces dry-wet tensile peak.",
        counter_evidence="Peak error +48%, zero interface tensile jump.",
        resolution="Switch to non-associated dilation angle psi=10 deg.",
        ppc_id="PPC-2026-Ding-SpatiotempImbibition",
        tb_id="TB-WCM-SPATIOTEMP-IMBIBITION-01",
        case_ref=r"D:\CodexSidecars\work\v02_test",
        parity_bricks_root=pb,
        sync_fts=False,
    )
    assert ok["ok"] is True
    assert ok["case_pid"] == "urn:itasca:work:v02_test"
    card = json.loads(Path(ok["card_path"]).read_text(encoding="utf-8"))
    assert card["kind"] == "physics_falsification" and card["schema_version"] == "1.0"

    entries = collect_parity_brick_entries(parity_bricks_root=pb)
    pf_entries = [e for e in entries if e.get("kind") == "physics_falsification"]
    assert len(pf_entries) == 1 and pf_entries[0]["id"] == "PF-TEST-FLOW-RULE"

    # Tool facade action='record_falsification' works
    t_res = run_parity_bricks_action(
        action="record_falsification",
        paper_id="PPC-2026-Ding-SpatiotempImbibition",
        falsification_spec={
            "falsification_id": "PF-TOOL-CHECK",
            "rejected_hypothesis": "H0",
            "counter_evidence": "E0",
            "resolution": "R0",
        },
        parity_bricks_root=str(pb),
    )
    assert t_res["ok"] is True

    # Pytest live-target isolation guard blocks live parity-bricks writes
    iso = record_physics_falsification(
        "PF-LIVE-SHOULD-SKIP",
        rejected_hypothesis="H",
        counter_evidence="E",
        resolution="R",
        sync_fts=False,
    )
    assert iso["ok"] is False and iso["status"] == "SKIPPED_PYTEST_ISOLATION"

    # Pytest live-target isolation guard blocks live own-library/cases writes in asset_packager
    live_case = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases\S02_PFC3D_True_Triaxial_Unloading")
    if live_case.is_dir():
        iso_c = package_case_research_object(live_case)
        assert iso_c["ok"] is False and iso_c["status"] == "SKIPPED_PYTEST_ISOLATION"
