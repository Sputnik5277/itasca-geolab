"""Option A V02 polish regression tests: MATLAB-parity 3D AE bubbles, CRLF hygiene, rea151 #47/#48."""
from __future__ import annotations

from pathlib import Path

from itasca_personal.code.pfc_script_hygiene import (
    build_flac3d_smooth_contour_cmd,
    build_full_height_radial_gauge_fish,
    normalize_p3dat_crlf,
    write_p3dat_crlf,
)
from itasca_personal.code.rea151_linter import find_rea151_violations
from itasca_personal.plot.ae_3d_bubble_plot import (
    build_matlab_ae_colormap,
    render_ae_3d_bubble_cylinder,
    render_ae_3d_evolution_board,
)


def _sample_events(n: int = 36) -> list[dict[str, float | int]]:
    evs = []
    for i in range(n):
        rad = 0.004 + 0.019 * ((i % 7) / 6.0)
        evs.append(
            {
                "x": rad * (0.7 if i % 2 == 0 else -0.7) * (1.0 if (i % 3) else 0.3),
                "y": rad * (0.5 if i % 3 else -0.6),
                "z": -0.045 + 0.090 * (i / max(n - 1, 1)),
                "m0": 0.2 * (1.28 ** (i % 24)),
                "tau_mean": 0.10 + 0.89 * (i / max(n - 1, 1)),
                "n_cracks": 1 + (i % 15),
            }
        )
    return evs


def test_matlab_3d_ae_cylinder_radial_and_horizontal_fronts(tmp_path: Path) -> None:
    cmap = build_matlab_ae_colormap()
    assert cmap.N == 256
    evs = _sample_events(40)

    r_rad = render_ae_3d_bubble_cylinder(
        evs,
        tmp_path / "ae_radial.png",
        title="Radial Wetting Front Test",
        wetting_front={"mode": "radial", "r_mm": 10.2},
        dpi=120,
    )
    assert Path(r_rad["path"]).is_file() and r_rad["size_bytes"] > 10_000
    assert r_rad["n_events"] == 40 and "10.2mm" in r_rad["front_tag"]

    r_hor = render_ae_3d_bubble_cylinder(
        evs,
        tmp_path / "ae_horiz.png",
        title="Ch.5 H50 Horizontal Front Test",
        wetting_front={"mode": "horizontal", "z_mm": 50.0},
        dpi=120,
    )
    assert Path(r_hor["path"]).is_file() and r_hor["size_bytes"] > 10_000
    assert "50mm" in r_hor["front_tag"]


def test_ae_3d_evolution_board_unified_scale(tmp_path: Path) -> None:
    evs = _sample_events(48)
    tau = [i / 20.0 for i in range(21)]
    sig = [35.0 * t if t <= 0.9 else 35.0 * (1.0 - 3.0 * (t - 0.9)) for t in tau]
    res = render_ae_3d_evolution_board(
        [
            {
                "row_label": "Uniform 40%",
                "events": evs,
                "stress_tau": tau,
                "stress_mpa": sig,
                "main_label": "Uni 40%",
                "wetting_front": None,
            },
            {
                "row_label": "Imbibition 40%",
                "events": evs,
                "stress_tau": tau,
                "stress_mpa": [s * 1.05 for s in sig],
                "ref_tau": tau,
                "ref_mpa": sig,
                "main_label": "Imb 40%",
                "ref_label": "Uni 40%",
                "wetting_front": {"mode": "radial", "r_mm": 10.2},
            },
        ],
        tmp_path / "evo_board.png",
        suptitle="Unified 4-Stage AE Evolution Test",
        dpi=110,
    )
    assert Path(res["path"]).is_file() and res["size_bytes"] > 15_000
    assert res["n_rows"] == 2 and res["total_events"] == 96

    src_txt = (
        Path(__file__).resolve().parents[1] / "src" / "itasca_personal" / "plot" / "ae_3d_bubble_plot.py"
    ).read_text(encoding="utf-8")
    assert "np.random" not in src_txt and "import random" not in src_txt


def test_pfc_script_hygiene_crlf_gauge_and_smooth_contour(tmp_path: Path) -> None:
    raw = "model new\nprogram call 'build.p3dat'\nmodel energy mechanical on\n"
    norm = normalize_p3dat_crlf(raw)
    assert "\r\n" in norm and norm.count("CRLF padding line") == 2
    out_p = write_p3dat_crlf(tmp_path / "run.p3dat", raw)
    raw_bytes = out_p.read_bytes()
    assert b"\r\n; [hygiene] CRLF padding line 1" in raw_bytes

    fish = build_full_height_radial_gauge_fish(n_rings=5, n_octants=8, z_span_ratio=0.80)
    assert "g_lat_balls" in fish and "local n_ang = 8" in fish and "-0.04" in fish and "0.04" in fish

    cmd = build_flac3d_smooth_contour_cmd("P1", "stress-maximum", vmin=0.0, vmax=0.88, intervals=64, group_range="keep_3q")
    assert "method average" in cmd and "interval 0.01375" in cmd and "range group 'keep_3q'" in cmd


def test_rea151_rules_47_and_48_red_to_green() -> None:
    bad_f3 = "plot 'P1' item create zone contour stress-max range position-x 0 0.03 position-y -0.03 0 not\n"
    v47 = [v for v in find_rea151_violations(bad_f3, filename="cut.f3dat") if v["rule"] == "FLAC3D_RANGE_COMPOUND_NOT"]
    assert len(v47) == 1 and v47[0]["severity"] == "WARNING"
    good_f3 = "plot 'P1' item create zone contour stress-max method average range group 'keep_3q'\n"
    assert not [v for v in find_rea151_violations(good_f3, filename="cut.f3dat") if v["rule"] == "FLAC3D_RANGE_COMPOUND_NOT"]

    bad_p3 = "model new\nprogram call 'build.p3dat'\nmodel energy mechanical on\n"
    v48 = [v for v in find_rea151_violations(bad_p3, filename="run.p3dat") if v["rule"] == "PFC9_PROGRAM_CALL_LF_SWALLOW"]
    assert len(v48) == 1 and v48[0]["severity"] == "WARNING"
    good_p3 = normalize_p3dat_crlf(bad_p3)
    assert not [v for v in find_rea151_violations(good_p3, filename="run.p3dat") if v["rule"] == "PFC9_PROGRAM_CALL_LF_SWALLOW"]
