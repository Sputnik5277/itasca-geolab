"""Property & regression tests for S1-S3: zero-SSH case_io_port, CAS .p3sav, plot_router, Rule #84/#85, Ch6+bricks+RSI."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import pytest

from geolab_v2.cas import ContentAddressableStore
from geolab_v2.case_io_port import list_case_files, read_case_file, run_case_io_pipeline_stage
from geolab_v2.knowledge_port import KnowledgePort
from geolab_v2.preflight_contract_rules import check_rule84_expected_sav, check_rule85_fish_get_undeclared
from geolab_v2.rsi_signal_extract import classify_failure_signals
from itasca_geolab.plot.plot_router import build_plot_plan


@pytest.mark.parametrize("bad_rel", [
    "../secret.txt",
    "a/../../outside.txt",
    "/etc/passwd",
    "C:/Windows/win.ini",
    "subdir./file.txt",
    "CON.txt",
    "nul",
])
def test_case_io_port_blocks_traversal_and_windows_aliases(tmp_path: Path, bad_rel: str) -> None:
    cdir = tmp_path / "DEMO_CASE"
    cdir.mkdir()
    (cdir / "ok.txt").write_text("hello\nworld\n", encoding="utf-8")
    with pytest.raises(ValueError):
        read_case_file("DEMO_CASE", bad_rel, cases_root=tmp_path)


def test_case_io_port_list_read_binary_and_pipeline_stages(tmp_path: Path) -> None:
    cdir = tmp_path / "DEMO_CASE"
    (cdir / "outputs" / "sim").mkdir(parents=True)
    (cdir / "outputs" / "sim" / "notes.csv").write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    (cdir / "outputs" / "sim" / "state.p3sav").write_bytes(b"BINARY_SAV_DATA")

    listed = list_case_files("DEMO_CASE", rel_dir="outputs/sim", cases_root=tmp_path)
    assert listed["ok"] is True and listed["total"] == 2

    rd = read_case_file("DEMO_CASE", "outputs/sim/notes.csv", start_line=1, max_lines=2, cases_root=tmp_path)
    assert rd["ok"] is True and rd["truncated"] is True and rd["end_line"] == 2

    bin_rd = read_case_file("DEMO_CASE", "outputs/sim/state.p3sav", cases_root=tmp_path)
    assert bin_rd["ok"] is False and "Binary file" in bin_rd["error"]

    class _DummySup:
        def __init__(self, cas_dir: Path) -> None:
            self.cas = ContentAddressableStore(cas_dir)

    sup = _DummySup(tmp_path / "cas")
    c_res = run_case_io_pipeline_stage(
        stage="init_contract", cid="DEMO_CASE", cdir=cdir, target_dir=cdir,
        params={"conditions": ["Dry", "Sat"], "max_submits": 8}, write_outputs=True, eff_trace="t1", sup=sup,
    )
    assert c_res["ok"] is True and (cdir / "run_contract.json").is_file() and len(c_res["contract_sha256"]) == 64
    from geolab_v2.contract_guard import _validate_contract_integrity
    _doc, _viols = _validate_contract_integrity(cdir / "run_contract.json", cdir)
    assert _viols == [], f"init_contract produced invalid run_contract.v1: {_viols}"

    s_res = run_case_io_pipeline_stage(
        stage="save_final_sav", cid="DEMO_CASE", cdir=cdir, target_dir=cdir,
        params={"target_rel_path": "outputs/sim/final.p3sav"}, write_outputs=True, eff_trace="t1", sup=sup,
    )
    assert s_res["ok"] is True and (cdir / "outputs" / "sim" / "final.p3sav").is_file()
    assert s_res["sav_cas_sha256"] and sup.cas.get_path(s_res["sav_cas_sha256"], ".sav").suffix == ".p3sav"


@pytest.mark.parametrize("ext", [".p3sav", ".f3sav", ".3dsav", ".sav"])
def test_cas_sav_extension_fallback_and_stage_preserves_suffix(tmp_path: Path, ext: str) -> None:
    cas = ContentAddressableStore(tmp_path / "cas")
    src = tmp_path / f"model{ext}"
    src.write_bytes(b"ITASCA_SAVE_" + ext.encode())
    blob = cas.put_file(src, kind="sav")
    resolved = cas.get_path(blob.sha256, ".sav")
    assert resolved.suffix == ext
    staged = cas.stage_readonly_copy(blob.sha256, ".sav", tmp_path / "wd", "input_cas.sav")
    assert staged.is_file() and staged.suffix == ext


def test_plot_router_passthrough_paper_fig_spec_and_par01_slot_c() -> None:
    pe = {
        "figure_triage_table": [
            {
                "paper_fig_id": "Fig.11",
                "template_id": "PAR-01",
                "observable": "砂岩干湿含水率对比",
                "paper_fig_spec": {"schema": "paper_fig_spec.v1", "panels": 4},
            }
        ]
    }
    plan = build_plot_plan(case_id="TEST_PAR", plot_mode="reproduce", paper_extraction=pe)
    l1 = [f for f in plan["figures"] if f.get("layer") == "L1_paper_1to1"]
    assert len(l1) == 1
    assert l1[0]["slot_kind"] == "C"
    assert l1[0].get("paper_fig_spec", {}).get("schema") == "paper_fig_spec.v1"


@pytest.mark.parametrize("script,exp,expect_hit", [
    ("model new\nmodel save \'D:/abs/final.p3sav\'\n", "final.p3sav", True),
    ("model new\nmodel save \'other.p3sav\'\n", "final.p3sav", True),
    ("model new\nmodel save \'final.p3sav\'\n", "final.p3sav", False),
    ("model new\nmodel save \'final\'\n", "final.p3sav", False),
    ("; @expected_sav: final.p3sav\nmodel new\n", None, True),
])
def test_rule84_expected_sav_property_matrix(script: str, exp: str | None, expect_hit: bool) -> None:
    hits = check_rule84_expected_sav(script, expected_sav_name=exp)
    assert bool(hits) is expect_hit


@pytest.mark.parametrize("script,expect_hit", [
    ("model new\npython exec(\"x = it.fish.get(\'s5_ckpt_saved\')\")\n", True),
    ("model new\nfish define _init\n  global s5_ckpt_saved = 0\nend\npython exec(\"x = it.fish.get(\'s5_ckpt_saved\')\")\n", False),
    ("model new\n[s5_ckpt_saved = 0]\npython exec(\"x = it.fish.get(\'s5_ckpt_saved\')\")\n", False),
    ("model new\nfish define s5_ckpt_saved\n  s5_ckpt_saved = 1\nend\npython exec(\"x = itasca.fish.get(\'s5_ckpt_saved\')\")\n", False),
])
def test_rule85_fish_get_property_matrix(script: str, expect_hit: bool) -> None:
    hits = check_rule85_fish_get_undeclared(script, filename="run.p3dat")
    assert bool(hits) is expect_hit


def test_rsi_signals_and_knowledge_port_ch6_bricks(tmp_path: Path) -> None:
    assert "FISH_VAR_NOT_FOUND" in classify_failure_signals("*** Python error: \'FISH variable not found.\'")
    assert "EXPECTED_SAV_MISSING" in classify_failure_signals("expected_sav_name \'final.p3sav\' missing (output_cas_sha=null)")

    pb_dir = tmp_path / "bricks"
    pb_dir.mkdir()
    (pb_dir / "CFC-TEST_BTS.json").write_text(json.dumps({"case": "brazilian tensile crack pfc3d"}), encoding="utf-8")
    kp = KnowledgePort(runtime_dir=tmp_path / "rt", parity_bricks_dir=pb_dir)
    res = kp.query("brazilian tensile crack", product="pfc3d", limit=5)
    assert res["parity_bricks_total"] == 1
    assert len(res["parity_brick_hits"]) == 1
    assert "parity_brick_ids" in res["lineage_receipt"]["hydrated_from"]


def test_mcp_server_tools_count_locked_at_7(tmp_path: Path) -> None:
    pytest.importorskip("fastmcp")
    from geolab_v2.mcp_server import build_v2_server
    from geolab_v2.supervisor import OutOfProcessSupervisor

    sup = OutOfProcessSupervisor(runtime_dir=tmp_path / "rt")
    srv = build_v2_server(supervisor=sup)
    tools = asyncio.run(srv.list_tools())
    assert len(tools) == 7


def test_track_b_s5_resets_start_step_at_checkpoint_and_scales_fine_cycles() -> None:
    from itasca_geolab.code.slot_backbone_enhancements import (
        apply_track_b_param_enhancements,
        build_pfc_s5_two_stage_axial,
    )

    spec = build_pfc_s5_two_stage_axial("BB-TEST-S5", mode_label="BTS", gauge_param="diameter")
    joined = "\n".join(spec.lines)
    assert "fish define _s5_reset_step_budget" in joined
    assert "s5_ckpt_saved = 1\n          s5_start_step = global.step" in joined

    fine = apply_track_b_param_enhancements({"mesh_tier": "fine", "max_cycles": 180000}, {})
    assert fine["max_cycles"] >= 360000


def test_wave_m1_extract_subdir_and_energy_history_csv_fallback(tmp_path: Path) -> None:
    from itasca_geolab.monitor.wave_m1_fallbacks import load_energies_doc_with_csv_fallback
    from itasca_geolab.monitor.wave_m1_runner import _resolve_extract_dir

    sub = tmp_path / "Dry_w000"
    sub.mkdir()
    (sub / "cracks_dfn.csv").write_text("x,y,z\n0,0,0\n", encoding="utf-8")
    assert _resolve_extract_dir(tmp_path) == sub

    (sub / "energy_history.csv").write_text(
        "step,energy_boundary,energy_strain,energy_kinetic,energy_slip,energy_damp\n100,10.0,6.0,0.01,2.0,1.9\n",
        encoding="utf-8",
    )
    doc = load_energies_doc_with_csv_fallback(sub, sub / "energies.json")
    assert doc["energy_boundary"] == 10.0 and doc["energy_kinetic"] == 0.01
    assert doc["source"] == "energy_history_csv_fallback"
