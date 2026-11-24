"""Pack 2 N1-N4 regression tests: console_batch preflight, closeout loopholes, *** fail-fast, true AE R-Mw."""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

import pytest

from itasca_personal.closeout.assertions import closeout_own_case
from itasca_personal.code.console_batch import run_batch
from itasca_personal.code.sav_extractor import run_console_fail_fast
from itasca_personal.monitor.ae_statistics import compute_deterministic_ra_af
from itasca_personal.plot.ae_diagnostics_plot import build_ae_diagnostics_spec, render_ae_diagnostics_figure


def test_n1_console_batch_blocks_critical_rea151_before_launch(tmp_path: Path) -> None:
    fake_exe = tmp_path / "pfc3d900_console.exe"
    fake_exe.write_bytes(b"exe")
    bad_f3 = tmp_path / "bad_reflect.f3dat"
    bad_f3.write_text("model new\nzone create cylinder size 5 5 5\nzone reflect normal (1,0,0)\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"PREFLIGHT_BLOCKED.*FLAC3D_REFLECT_WITHOUT_MERGE"):
        run_batch([bad_f3], console_exe=str(fake_exe))


def test_n2_closeout_blocks_degraded_summary_unreviewed_png_and_stale_sha(tmp_path: Path) -> None:
    case_dir = tmp_path / "V02_GateTest"
    plots = case_dir / "outputs" / "plots"
    ev = case_dir / "evidence"
    plots.mkdir(parents=True)
    ev.mkdir(parents=True)
    (ev / "autoloop-closeout.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")
    p1 = plots / "fig1.png"
    p2 = plots / "fig2.png"
    p1.write_bytes(b"\x89PNG-v1")
    p1.with_suffix(".p3prj").write_text("prj", encoding="utf-8")
    p2.write_bytes(b"\x89PNG-v1")

    # 1) RED: DEGRADED state inside nested results_summary.json must block
    (case_dir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "V02", "wave_m1": {"state": "DEGRADED"}}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Summary quality gate blocked closeout"):
        closeout_own_case(case_dir)

    # 2) RED: rich simulation summary missing render-review.json must block
    (case_dir / "outputs" / "results_summary.json").write_text(
        json.dumps({"case_id": "V02", "peak_stress_mpa": 58.6, "state": "COMPLETED"}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Missing evidence/render-review.json"):
        closeout_own_case(case_dir)

    # 3) RED: render-review.json missing fig2.png must block
    sha1 = hashlib.sha256(p1.read_bytes()).hexdigest()
    sha2 = hashlib.sha256(p2.read_bytes()).hexdigest()
    review_p = ev / "render-review.json"
    review_p.write_text(
        json.dumps({"user_figures": {"fig1.png": {"status": "PASS", "sha256": sha1}}}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="unreviewed PNGs missing"):
        closeout_own_case(case_dir)

    # 4) RED: stale sha256 after regenerating fig1.png must block
    review_p.write_text(
        json.dumps({
            "user_figures": {
                "fig1.png": {"status": "PASS", "sha256": "0" * 64},
                "fig2.png": {"status": "PASS", "sha256": sha2},
            }
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="stale sha256 mismatch"):
        closeout_own_case(case_dir)

    # 5) GREEN: all PNGs reviewed PASS with matching sha256 & clean summary -> accepted
    review_p.write_text(
        json.dumps({
            "user_figures": {
                "fig1.png": {"status": "PASS", "sha256": sha1},
                "fig2.png": {"status": "PASS", "sha256": sha2},
            }
        }),
        encoding="utf-8",
    )
    res = closeout_own_case(case_dir, require_render_review=True)
    assert res["accepted"] is True

    # 6) GREEN: pure FLAC3D (.f3prj) paired project also accepted
    p1.with_suffix(".p3prj").unlink()
    p1.with_suffix(".f3prj").write_text("f3prj", encoding="utf-8")
    res_f3 = closeout_own_case(case_dir, require_render_review=True)
    assert res_f3["accepted"] is True and res_f3["paired_plots"] == 1


def test_n3_fail_fast_kills_syntax_stall_but_ignores_star_banner() -> None:
    # 1) RED->GREEN: normal ***** startup banner must NOT be killed
    py_banner = (
        "import sys, time\n"
        "print('**********************************************', flush=True)\n"
        "time.sleep(0.6)\n"
        "print('OK DONE', flush=True)\n"
    )
    rc, out, err, to = run_console_fail_fast([sys.executable, "-c", py_banner], timeout_sec=10, syntax_grace_sec=0.3)
    assert rc == 0 and err == "" and not to and "OK DONE" in out

    # 2) RED->GREEN: *** syntax error followed by interactive prompt hang must be killed <2s
    py_err = (
        "import sys, time\n"
        "print('pfc3d> energy mechanical on', flush=True)\n"
        "print('*** Bad conversion of parameter number 1 (energy).', flush=True)\n"
        "time.sleep(15)\n"
    )
    t0 = time.perf_counter()
    rc2, out2, err2, to2 = run_console_fail_fast([sys.executable, "-c", py_err], timeout_sec=10, syntax_grace_sec=0.4)
    dt = time.perf_counter() - t0
    assert rc2 == 66 and err2 == "CONSOLE_SYNTAX_ERROR_KILLED" and not to2 and dt < 3.0


def test_n4_ae_no_waveform_uses_r_regime_and_never_plots_fake_ms_per_v(tmp_path: Path) -> None:
    mt_events = [
        {"event_id": i, "m0": 1e3 * (i + 1), "mw": -5.2 + 0.05 * i, "r_val": 65.0 if i % 3 else (-55.0 if i % 2 else 10.0), "tau_mean": i / 25.0, "n_cracks": 1}
        for i in range(25)
    ]
    res_mt = compute_deterministic_ra_af(mt_events)
    assert res_mt["has_waveform"] is False
    assert res_mt["is_proxy"] is True
    assert res_mt["mode"] == "moment_tensor_r_regime_only"
    assert res_mt["r_regime"]["tensile_count"] > 0 and res_mt["r_regime"]["shear_implosive_count"] > 0

    wf_events = [
        {"event_id": 1, "m0": 1e4, "mw": -4.8, "r_val": 70.0, "tau_mean": 0.5, "rise_time_ms": 0.4, "amplitude_v": 0.05, "ring_counts": 40, "duration_ms": 0.5},
        {"event_id": 2, "m0": 2e4, "mw": -4.5, "r_val": -60.0, "tau_mean": 0.8, "rise_time_ms": 2.0, "amplitude_v": 0.01, "ring_counts": 20, "duration_ms": 1.0},
    ]
    res_wf = compute_deterministic_ra_af(wf_events)
    assert res_wf["has_waveform"] is True
    assert res_wf["is_proxy"] is False

    # Render check: MT-only 4-panel renders true-physics R-Mw (never fake ms/V)
    spec = build_ae_diagnostics_spec(mt_events, case_label="MT_Only", window=10, step=5)
    out_png = tmp_path / "ae_mt_only.png"
    r = render_ae_diagnostics_figure(spec, out_png=out_png)
    assert Path(r["path"]).is_file() and r["size_bytes"] > 5000
    assert r["panel_c_mode"] == "moment_tensor_r_mw"

    # Render check: true waveform events still render true waveform RA-AF
    wf_more = [
        {**wf_events[i % 2], "event_id": i, "tau_mean": i / 12.0, "mw": -5.0 + 0.05 * i}
        for i in range(12)
    ]
    spec_wf = build_ae_diagnostics_spec(wf_more, case_label="WF_Real", window=6, step=2)
    out_wf = tmp_path / "ae_wf_real.png"
    r_wf = render_ae_diagnostics_figure(spec_wf, out_png=out_wf)
    assert Path(r_wf["path"]).is_file() and r_wf["size_bytes"] > 5000
    assert r_wf["panel_c_mode"] == "waveform_ra_af"
