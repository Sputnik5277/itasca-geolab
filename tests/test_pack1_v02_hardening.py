"""Pack-1 V02 hardening regression tests (B1-B7 + in-memory Wave M1 flush)."""
from __future__ import annotations
import json, sys
from pathlib import Path
import pytest
from itasca_personal.bricks.gate import check_phase_plan
from itasca_personal.code.rea151_linter import check_rea151_gate, find_rea151_violations
from itasca_personal.code.sav_extractor import build_wave_m1_in_memory_flush_script, run_console_fail_fast
from itasca_personal.gui import gui_plot
from itasca_personal.monitor.moment_tensor_ae import invert_cracks_to_ae_events

def test_b1_rea151_does_not_self_bite_gui_plot():
    for attr in dir(gui_plot):
        val = getattr(gui_plot, attr)
        if isinstance(val, str) and "\n" in val and len(val) > 80:
            crits = [v for v in find_rea151_violations(val, filename=f"gui_plot.{attr}.py") if v["severity"] == "CRITICAL"]
            assert crits == [], f"gui_plot.{attr} triggered self-bite: {crits}"
    bad_vs = find_rea151_violations("widget.onShowPlot()\n", filename="bad.py")
    assert any(v["rule"] == "PYSIDE_GUI_CRASH" for v in bad_vs)

def test_b1_solve_and_allows_small_ramp_blocks_heavy():
    small = "model solve ratio-average 1e-6 cycles 10 and\n"
    assert not any(v["rule"] == "PFC9_SOLVE_AND_FORCE_FULL_CYCLES" for v in find_rea151_violations(small, filename="ok.p3dat"))
    heavy = "model solve ratio-average 1e-6 cycles 50000 and\n"
    assert any(v["rule"] == "PFC9_SOLVE_AND_FORCE_FULL_CYCLES" for v in find_rea151_violations(heavy, filename="bad.p3dat"))

def test_b7_flac3d_reflect_without_merge_red_to_green():
    bad = "model new\nmodel large-strain on\nprogram threads 16\nzone create cylindrical-shell\nzone reflect normal (1,0,0)\nmodel solve\n"
    with pytest.raises(ValueError, match="FLAC3D_REFLECT_WITHOUT_MERGE"):
        check_rea151_gate(bad, filename="bad.f3dat")
    good = bad.replace("model solve", "zone gridpoint merge\nmodel solve")
    check_rea151_gate(good, filename="good.f3dat")

def test_b2_run_console_fail_fast_kills_bytepack_modal_under_2s():
    py_sim = "import time; print('Data format error on restore (integer bytepack). Ok(o) :', flush=True); time.sleep(60)"
    rc, out, err, timed_out = run_console_fail_fast([sys.executable, "-c", py_sim], timeout_sec=10)
    assert not timed_out and rc == 65 and err == "CORRUPT_SAV_MODAL_KILLED"
    assert "integer bytepack" in out

def test_b2_in_memory_wave_m1_flush_script_has_zero_restore():
    s = build_wave_m1_in_memory_flush_script(Path("D:/tmp/wm1_out"))
    assert "model restore" not in s.lower() and "ballarray" in s and "energies.json" in s

def test_b3_adaptive_ae_dt_thresh_prevents_millisecond_collapse():
    cracks = [{"x": 0.005*(i%5), "y": 0.005*((i//5)%5), "z": 0.01*(i//25), "nx": 1.0, "ny": 0.0, "nz": 0.0, "radius": 0.0008, "opening": 1e-5, "slip": 1e-6, "mode": "tension", "age": 1446.002 + i*(0.00412/60.0)} for i in range(60)]
    events = invert_cracks_to_ae_events(cracks, d_thresh=0.008, dt_thresh=0.02)
    assert len(events) >= 15

def test_b4_gate_check_phase_plan_red_to_green_and_figure_plan():
    old_v01 = "model new\nball generate\nwall attribute velocity-z -0.01\nmodel solve cycles 5000\n"
    viols = check_phase_plan(old_v01, ["CYCLIC_LOAD", "ENERGY_ON"], composition_id="COMP-TEST")
    assert len(viols) == 2 and all(v["code"] == "PHASE_PLAN_MISSING" for v in viols)
    fixed_v01 = old_v01 + "model energy mechanical on\nfish define cyc_unload_stage\n  local unload_floor = 5e6\nend\n"
    assert check_phase_plan(fixed_v01, ["CYCLIC_LOAD", "ENERGY_ON"], composition_id="COMP-TEST") == []
    own = Path(r"D:\CodexSidecars\itasca-mcp\own-library\parity-bricks")
    sc = json.loads((own / "schemas" / "paper_card.schema.json").read_text(encoding="utf-8"))
    assert "figure_plan" in sc["properties"]
    for fn in ("PPC-2026-Yu-FVMDEM-MoistureCyclic.json", "PPC-2026-Ding-SpatiotempImbibition.json"):
        card = json.loads((own / "papers" / fn).read_text(encoding="utf-8"))
        assert len(card.get("figure_plan", [])) >= 6
