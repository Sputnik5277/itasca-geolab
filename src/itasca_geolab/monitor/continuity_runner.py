"""Multi-case / multi-stage Wave M1 continuity runner (background all-monitors + foreground <=2 selected plots)."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Sequence

from ..code.coupled_sav_extractor import assert_native_3c_verified
from ..execution.timing_ledger import build_envelope_timing, record_timing_span, resolve_ledger_path
from ..execution_contract import new_request_id
from .contact_fabric_rose import load_contacts_csv
from .energy_budget import render_energy_budget_figure, summarize_energy_suite
from .measure_crosshair import (
    compute_measure_principal_stresses,
    load_measures_csv,
    render_measure_crosshair_figure,
)
from .moment_tensor_ae import load_ae_events_csv
from .postprocess_presets import resolve_study_preset
from .sff_anisotropy import analyze_sff_and_coordination, load_contacts_sff_csv
from .wave_m1_runner import _resolve_extract_dir, _resolve_render_review, run_wave_m1_analysis


def run_wave_m1_continuity_suite(
    extract_dirs: Sequence[str | Path],
    out_dir: str | Path | None = None,
    *,
    case_labels: Sequence[str] | None = None,
    study_preset: str = "moisture_diffusion_ucs",
    render_modules: Sequence[str] | None = None,
    render_plots: bool = True,
    render_review_path: str | Path | None = None,
    require_native_3c: bool = True,
    plane: str = "xz",
    young_modulus: float = 10e9,
    poisson_ratio: float = 0.25,
    d_thresh: float = 0.008,
    dt_thresh: float = 0.05,
) -> dict[str, Any]:
    """Run background all-monitor extraction across multiple cases/stages, then render <=2 continuous comparison PNGs."""
    from ..plot.ae_diagnostics_plot import build_ae_diagnostics_spec, render_ae_diagnostics_figure
    from ..plot.contact_rose_3d_plot import build_contact_rose_3d_spec, render_contact_rose_3d_suite
    from ..plot.crack_aperture_kde import load_cracks_csv, render_crack_openslip_kde_figure
    from ..plot.sff_anisotropy_plot import build_sff_suite_spec, render_sff_coordination_figure
    from ..plot.stereonet_dfn import normal_to_dip_ddir, render_stereonet_suite

    t0 = time.monotonic()
    exec_id = new_request_id()
    if not extract_dirs:
        raise ValueError("extract_dirs must contain at least 1 directory")

    recipe = resolve_study_preset(study_preset)
    dirs = [_resolve_extract_dir(Path(d)) for d in extract_dirs]
    labels = list(case_labels) if case_labels and len(case_labels) == len(dirs) else [d.name for d in dirs]

    if render_plots and require_native_3c:
        rr_p = _resolve_render_review(dirs[0], render_review_path)
        gate = assert_native_3c_verified(rr_p) if rr_p else {
            "ok": False, "reason": "missing_verified_native_3c_2curve", "native_3c_verified": 0,
        }
        if not gate.get("ok"):
            return {
                "ok": False,
                "state": "FAILED",
                "execution_id": exec_id,
                "error_code": "missing_verified_native_3c_2curve",
                "error_message": f"Native 3c_2curve must PASS read_file review before rendering Wave M1 continuity plots ({gate.get('reason')}).",
                "gate": gate,
            }

    dest = Path(out_dir) if out_dir else (dirs[0].parent / f"wave_m1_continuity_{study_preset}")
    dest.mkdir(parents=True, exist_ok=True)

    bg_mods = list(recipe["always_compute_monitors"])
    fg_mods = list(render_modules) if render_modules else list(recipe["default_render_modules"])
    if len(fg_mods) > 2:
        fg_mods = fg_mods[:2]

    cases_out: list[dict[str, Any]] = []
    continuity_table: list[dict[str, Any]] = []
    all_mon_used: set[str] = set()
    all_plot_used: set[str] = set()

    for idx, (sdir, lbl) in enumerate(zip(dirs, labels)):
        sub_out = dest / f"case_{idx:02d}_{lbl.replace('=', '').replace('/', '_')}"
        r = run_wave_m1_analysis(
            extract_dir=sdir,
            out_dir=sub_out,
            modules=bg_mods,
            render_plots=False,
            require_native_3c=False,
            case_label=lbl,
            plane=plane,
            young_modulus=young_modulus,
            poisson_ratio=poisson_ratio,
            d_thresh=d_thresh,
            dt_thresh=dt_thresh,
        )
        all_mon_used.update(r.get("monitor_modules_used") or [])
        mods = r.get("modules") or {}
        compact_mods = {
            "ae": {"n_events": (mods.get("ae") or {}).get("n_events"), "aki_b": ((mods.get("ae") or {}).get("aki_mle") or {}).get("b_value"), "ra_af_tensile_pct": ((mods.get("ae") or {}).get("ra_af") or {}).get("tensile_pct")} if "ae" in mods else None,
            "rose_3d": mods.get("rose_3d"),
            "sff": {"eta_sff": (mods.get("sff") or {}).get("eta_sff"), "a_c": (mods.get("sff") or {}).get("a_c"), "a_n": (mods.get("sff") or {}).get("a_n"), "a_t": (mods.get("sff") or {}).get("a_t")} if "sff" in mods else None,
            "energy": {"all_quasi_static_ok": (mods.get("energy") or {}).get("all_quasi_static_ok"), "max_ekin_estrain_pct": (mods.get("energy") or {}).get("max_ekin_estrain_pct")} if "energy" in mods else None,
        }
        cases_out.append({
            "case_label": lbl,
            "extract_dir": str(sdir),
            "sub_out_dir": str(sub_out),
            "monitors": {k: v for k, v in compact_mods.items() if v is not None},
            "n_anomalies": len((r.get("monitor_snapshot") or {}).get("anomalies") or []),
        })
        ae = mods.get("ae") or {}
        r3 = mods.get("rose_3d") or {}
        sf = mods.get("sff") or {}
        en = mods.get("energy") or {}
        continuity_table.append({
            "case_label": lbl,
            "ae_n_events": ae.get("n_events"),
            "ae_b_aki": (ae.get("aki_mle") or {}).get("b_value"),
            "ae_ra_af_tensile_pct": (ae.get("ra_af") or {}).get("tensile_pct"),
            "kanatani_ac_strong": r3.get("kanatani_ac_strong"),
            "eta_sff": sf.get("eta_sff"),
            "quasi_static_ok": en.get("all_quasi_static_ok"),
            "n_anomalies": len((r.get("monitor_snapshot") or {}).get("anomalies") or []),
        })

    rendered_pngs: list[str] = []
    if render_plots:
        import matplotlib.pyplot as _plt
        _plt.close("all")
        for fm in fg_mods:
            if fm == "ae":
                specs = []
                for c in cases_out:
                    ae_csv = Path(c["sub_out_dir"]) / "ae_events.csv"
                    evs = load_ae_events_csv(ae_csv) if ae_csv.is_file() else []
                    if evs:
                        specs.append(build_ae_diagnostics_spec(evs, case_label=c["case_label"]))
                if specs:
                    png_p = dest / "continuity_ae_diagnostics.png"
                    render_ae_diagnostics_figure(specs[0], compare_specs=specs[1:], out_png=png_p)
                    rendered_pngs.append(str(png_p))
                    all_plot_used.add("ae_diagnostics_plot")
            elif fm == "rose_3d":
                specs = []
                for sdir, lbl in zip(dirs, labels):
                    cp = sdir / "contacts.csv"
                    if cp.is_file():
                        specs.append(build_contact_rose_3d_spec(load_contacts_csv(cp), case_label=lbl))
                if specs:
                    png_p = dest / "continuity_contact_rose_3d.png"
                    render_contact_rose_3d_suite(specs, png_p)
                    rendered_pngs.append(str(png_p))
                    all_plot_used.add("contact_rose_3d_plot")
            elif fm == "sff":
                sff_cases = []
                for sdir, lbl in zip(dirs, labels):
                    cp = sdir / "contacts.csv"
                    mf = json.loads((sdir / "wave_m1_manifest.json").read_text(encoding="utf-8")) if (sdir / "wave_m1_manifest.json").is_file() else {}
                    if cp.is_file():
                        an = analyze_sff_and_coordination(load_contacts_sff_csv(cp), n_balls=mf.get("n_balls"), coord_hist=mf.get("coord_hist"))
                        sff_cases.append({"case_label": lbl, "analysis": an})
                if sff_cases:
                    png_p = dest / "continuity_sff_anisotropy.png"
                    render_sff_coordination_figure(build_sff_suite_spec(sff_cases), png_p)
                    rendered_pngs.append(str(png_p))
                    all_plot_used.add("sff_anisotropy_plot")
            elif fm == "energy":
                recs = []
                for sdir, lbl in zip(dirs, labels):
                    ep = sdir / "energies.json"
                    if ep.is_file():
                        d0 = json.loads(ep.read_text(encoding="utf-8"))
                        d0["case_label"] = lbl
                        recs.append(d0)
                if recs:
                    png_p = dest / "continuity_energy_budget.png"
                    render_energy_budget_figure(summarize_energy_suite(recs), png_p)
                    rendered_pngs.append(str(png_p))
            elif fm == "stereonet":
                panels = []
                for sdir, lbl in zip(dirs, labels):
                    cp = sdir / "cracks_dfn.csv"
                    if cp.is_file():
                        cks = load_cracks_csv(cp)
                        pairs = [(float(c["dip"]), float(c["ddir"])) if c.get("dip") is not None else normal_to_dip_ddir(float(c.get("nx", 0.0)), float(c.get("ny", 0.0)), float(c.get("nz", 1.0))) for c in cks]
                        if pairs:
                            panels.append({"label": lbl, "dip_ddir_pairs": pairs})
                if panels:
                    png_p = dest / "continuity_stereonet_dfn.png"
                    render_stereonet_suite(panels, png_p)
                    rendered_pngs.append(str(png_p))
                    all_plot_used.add("stereonet_dfn")
            elif fm == "crosshair":
                panels = []
                for sdir, lbl in zip(dirs, labels):
                    mp = sdir / "measures.csv"
                    if mp.is_file():
                        res_ch = compute_measure_principal_stresses(load_measures_csv(mp), plane=plane)
                        panels.append({"label": lbl, "result": res_ch})
                if panels:
                    png_p = dest / "continuity_measure_crosshair.png"
                    render_measure_crosshair_figure(panels, png_p)
                    rendered_pngs.append(str(png_p))
            elif fm == "kde":
                # Render primary/final stage KDE (most damaged case)
                for sdir, lbl in reversed(list(zip(dirs, labels))):
                    cp = sdir / "cracks_dfn.csv"
                    if cp.is_file():
                        cks = load_cracks_csv(cp)
                        if cks:
                            png_p = dest / "continuity_crack_aperture_kde.png"
                            render_crack_openslip_kde_figure(cks, png_p, case_label=lbl, plane=plane)
                            rendered_pngs.append(str(png_p))
                            all_plot_used.add("crack_aperture_kde")
                            break

    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    ledger_p = resolve_ledger_path(dest)
    span = record_timing_span(
        ledger_p, case_id=f"continuity_{study_preset}", source_tool="itasca_console_batch.analyze_wave_m1",
        phase="post_analysis", duration_ms=elapsed_ms, status="SUCCEEDED", execution_id=exec_id,
        artifacts=rendered_pngs, breakdown={"n_cases": len(dirs), "n_pngs": len(rendered_pngs)},
    )
    timing = build_envelope_timing(
        ledger_p, span_ids=[str(span.get("span_id", ""))] if span.get("span_id") else None,
        phase="post_analysis", duration_ms=elapsed_ms,
    )
    summary = {
        "ok": True,
        "state": "SUCCEEDED",
        "mode": "multi_case_continuity",
        "execution_id": exec_id,
        "study_preset": study_preset,
        "recipe": recipe,
        "out_dir": str(dest),
        "cases": cases_out,
        "continuity_table": continuity_table,
        "monitor_modules_used": sorted(all_mon_used),
        "plot_modules_used": sorted(all_plot_used),
        "rendered_pngs": rendered_pngs,
        "timing": timing,
    }
    sp = dest / "wave_m1_continuity_summary.json"
    sp.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    summary["summary_path"] = str(sp)
    return summary
