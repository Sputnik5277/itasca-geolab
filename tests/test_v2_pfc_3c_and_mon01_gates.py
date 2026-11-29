"""Unit C red-to-green regression gates: native pfc_3c_2curve, pfc_displacement_frameless, SHA256 alias gate, MON-01 A5+log_m0."""
from __future__ import annotations

import csv
import json
import struct
from pathlib import Path

import pytest


def _write_png_stub(path: Path, width: int, height: int, payload: bytes = b"A") -> None:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + payload)


def test_pfc_3c_2curve_and_displacement_frameless_presets() -> None:
    from geolab_v2.case_bridge import VALID_V2_PRESETS, build_v2_preset_render_code, validate_v2_preset
    from itasca_geolab.code.rea151_linter import find_rea151_violations

    for prod in ("pfc3d", "pfc2d"):
        assert "pfc_3c_2curve" in VALID_V2_PRESETS[prod]
        assert "pfc_displacement_frameless" in VALID_V2_PRESETS[prod]
        assert validate_v2_preset(prod, "pfc_3c_2curve") == "pfc_3c_2curve"
        assert validate_v2_preset(prod, "pfc_displacement_frameless") == "pfc_displacement_frameless"

    c_3c = build_v2_preset_render_code("pfc3d", "pfc_3c_2curve", "C:/a.sav", "C:/a.png", "STD-01 3c+2curve")
    assert "displacement" in c_3c and "extra" in c_3c and "fracture" in c_3c
    assert "chart-table" in c_3c
    assert "size 2400 1600" in c_3c
    crit_3c = [v for v in find_rea151_violations(c_3c, filename="pfc_3c.py") if v["severity"] == "CRITICAL" and v["rule"] != "PFC9_EMBEDDED_PY_MODEL_RESET"]
    assert not crit_3c

    c_disp = build_v2_preset_render_code("pfc3d", "pfc_displacement_frameless", "C:/a.sav", "C:/a.png", "Disp")
    assert "outline active off" in c_disp
    assert "title active false" in c_disp
    assert "legend active false" in c_disp
    assert "0.98" in c_disp or "98" in c_disp
    assert "size 1200 1600" in c_disp
    c_disp_sq = build_v2_preset_render_code(
        "pfc3d", "pfc_displacement_frameless", "C:/a.sav", "C:/a.png", "Disp", bitmap_size=(1200, 1200)
    )
    assert "size 1200 1200" in c_disp_sq


def test_pfc_extract_replay_3c_2curve_codegen_no_model_reset() -> None:
    from geolab_v2.pfc_render_presets import build_pfc_extract_replay_3c_2curve_code

    code = build_pfc_extract_replay_3c_2curve_code(
        "D:/Cases/CMP_V03b_Han2022_v3/outputs/extract/A1",
        "D:/Cases/CMP_V03b_Han2022_v3/outputs/plots/v3_a1_std01_3c_2curve.png",
        prj_str="D:/Cases/CMP_V03b_Han2022_v3/outputs/plots/v3_a1_std01_3c_2curve.p3prj",
        title="Han2022 Dry A1 STD-01",
    )
    assert "ball delete" in code
    assert "fracture delete" in code
    assert "model new" not in code.lower()
    assert "model restore" not in code.lower()
    assert "chart-table" in code
    assert "size 2400 1600" in code


def test_assert_native_3c_verified_blocks_fake_dims_and_sha256_alias(tmp_path: Path) -> None:
    from itasca_geolab.code.coupled_sav_extractor import assert_native_3c_verified

    plots = tmp_path / "outputs" / "plots"
    plots.mkdir(parents=True)
    rr = tmp_path / "render-review.json"

    # 1. Square/low-res fake native_3c image must be rejected
    fake_sq = plots / "native_3c_fake.png"
    _write_png_stub(fake_sq, 1200, 1200, b"square")
    rr.write_text(json.dumps({"user_figures": {"main": {"path": "outputs/plots/native_3c_fake.png", "status": "VERIFIED_PASS"}}}), encoding="utf-8")
    r_dim = assert_native_3c_verified(rr)
    assert r_dim["ok"] is False
    assert "invalid_3c_dimensions" in r_dim["reason"]

    # 2. 2400x1600 alias sharing exact SHA256 bytes with another figure must be rejected
    disp = plots / "disp_A1.png"
    alias = plots / "native_3c_alias.png"
    _write_png_stub(disp, 2400, 1600, b"same_bytes_payload")
    _write_png_stub(alias, 2400, 1600, b"same_bytes_payload")
    rr.write_text(json.dumps({
        "user_figures": {
            "disp": {"path": "outputs/plots/disp_A1.png", "status": "VERIFIED_PASS"},
            "main": {"path": "outputs/plots/native_3c_alias.png", "status": "VERIFIED_PASS"},
        }
    }), encoding="utf-8")
    r_dup = assert_native_3c_verified(rr)
    assert r_dup["ok"] is False
    assert "duplicate_sha256_alias" in r_dup["reason"]

    # 3. Genuine unique 2400x1600 native 3c+2curve passes
    real_3c = plots / "v3_a1_std01_3c_2curve.png"
    _write_png_stub(real_3c, 2400, 1600, b"genuine_3c_2curve_pixels")
    rr.write_text(json.dumps({
        "user_figures": {
            "disp": {"path": "outputs/plots/disp_A1.png", "status": "VERIFIED_PASS"},
            "main": {"path": "outputs/plots/v3_a1_std01_3c_2curve.png", "status": "VERIFIED_PASS"},
        }
    }), encoding="utf-8")
    r_ok = assert_native_3c_verified(rr)
    assert r_ok["ok"] is True
    assert r_ok["native_3c_verified"] == 1


def test_mon01_keeps_all_5_conditions_a1_to_a5_and_log_m0(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import itasca_geolab.plot.ae_diagnostics_plot as aed
    from itasca_geolab.plot.plot_archetype_adapters import render_archetype_from_extract

    case_dir = tmp_path / "CMP_TEST"
    ext = case_dir / "outputs" / "extract"
    for idx in range(1, 6):
        cdir = ext / f"A{idx}"
        cdir.mkdir(parents=True)
        with (cdir / "ae_events.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["step", "tau", "m0", "mw", "r_pct", "x", "y", "z"])
            for k in range(1, 20):
                w.writerow([k * 100, k / 20.0, 10.0 ** (-4 + idx * 0.2), -6.5 + 0.05 * k, 40.0, 0.0, 0.0, 0.0])
        with (cdir / "stress_strain_table.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["step", "axial_force_n", "axial_stress_mpa", "axial_strain"])
            for k in range(5):
                w.writerow([k * 100, k * 10.0, 0.2 * k, 0.001 * k])

    captured: dict = {}

    def _fake_render(primary_spec, *, compare_specs=(), out_png=None, **kwargs):
        captured["primary"] = primary_spec
        captured["compare_specs"] = list(compare_specs)
        captured["kwargs"] = kwargs
        Path(out_png).write_bytes(b"png")
        return {"has_stress_curve": True}

    monkeypatch.setattr(aed, "render_ae_diagnostics_figure", _fake_render)
    out_png = tmp_path / "mon01.png"
    res = render_archetype_from_extract("MON-01", case_dir, out_png)
    assert res is not None
    assert len(captured["compare_specs"]) == 4, f"Expected A2..A5 (4 compare specs), got {len(captured['compare_specs'])}"
    assert captured["kwargs"].get("log_m0") is True
