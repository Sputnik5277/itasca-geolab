"""Regression tests for live-caught BTS dual-engine closeout bugs (2026-11-29)."""
from __future__ import annotations

from pathlib import Path

from geolab_v2.admission import AdmissionPipeline
from geolab_v2.capabilities import CapabilityRegistry
from itasca_geolab.code.slot_compiler import compile_five_slot_script


def test_pfc3d_bts_platens_antislip_and_dashpot_energy(tmp_path: Path) -> None:
    res = compile_five_slot_script(
        engine="pfc3d",
        loading_mode="bts",
        s3_plugins=("plugin_moisture_weakening",),
        probe_ids=("probe_stress_strain", "probe_energy_budget", "probe_crack_dfn"),
        params={"radius": 0.025, "thickness": 0.025, "platen_fric": 0.0},
        case_dir=tmp_path / "pfc_bts",
    )
    assert res["ok"] is True
    txt = res["script_text"]
    assert "(-0.02625,-0.0145,[z_bot])" in txt
    assert "(-0.02625,-0.0145,[z_top])" in txt
    assert "contact cmat default type 'ball-facet' property fric 0.2 lin_mode 0 dp_nratio 0.5" in txt
    assert "contact property fric 0.2 lin_mode 0 range contact type 'ball-facet'" in txt
    assert "model history name '205' mechanical energy energy-dashpot" in txt
    assert "history export '201' '202' '203' '204' '205' file 'probe_energy_budget.csv' truncate" in txt
    adm = AdmissionPipeline(CapabilityRegistry())
    assert adm.evaluate(product="pfc3d", script_text=txt).admitted is True


def test_flac3d_bts_crack_probe_counts_real_yielded_zones(tmp_path: Path) -> None:
    res = compile_five_slot_script(
        engine="flac3d",
        loading_mode="bts",
        s3_plugins=("plugin_moisture_weakening",),
        probe_ids=("probe_stress_strain", "probe_energy_budget", "probe_crack_dfn"),
        params={"radius": 0.025, "thickness": 0.025},
        case_dir=tmp_path / "flac_bts",
    )
    assert res["ok"] is True
    txt = res["script_text"]
    assert "fish define _m4_flac_fail_cnt" in txt
    assert "zone.state(z, true) != 0" in txt
    assert "fish history name '301' @_m4_flac_fail_cnt" in txt
    assert "global m4_flac_fail_cnt = 0" not in txt
    assert "position-x -0.003 0.003" in txt
    adm = AdmissionPipeline(CapabilityRegistry())
    assert adm.evaluate(product="flac3d", script_text=txt).admitted is True
