"""Unified MCP runner wiring all Wave M1 monitor/plot modules + Block 4 telemetry/pb_classifier."""
from __future__ import annotations

import csv
import json
import math
import time
from pathlib import Path
from typing import Any, Sequence

from ..code.coupled_sav_extractor import assert_native_3c_verified
from ..execution.timing_ledger import build_envelope_timing, record_timing_span, resolve_ledger_path
from ..execution_contract import new_request_id
from .ae_statistics import (
    compute_aki_mle_b,
    compute_deterministic_ra_af,
    compute_lsq_b,
    compute_rolling_b_precursor,
)
from .contact_fabric_rose import analyze_contact_network, load_contacts_csv
from .contact_rose_3d import analyze_contact_rose_3d
from .contracts import MonitorQuery
from .energy_budget import render_energy_budget_figure, summarize_energy_suite
from .measure_crosshair import (
    compute_measure_principal_stresses,
    load_measures_csv,
    render_measure_crosshair_figure,
    validate_measure_grid,
)
from .moment_tensor_ae import invert_cracks_to_ae_events, load_ae_events_csv
from .pb_classifier import classify_pb_event
from .sff_anisotropy import analyze_sff_and_coordination, load_contacts_sff_csv
from .telemetry import build_monitor_snapshot

CORE_WAVE_M1_MODULES = ("ae", "rose_3d", "sff", "energy")
VALID_WAVE_M1_MODULES = ("ae", "rose_3d", "sff", "energy", "kde", "stereonet", "crosshair")


def _resolve_extract_dir(extract_dir: Path) -> Path:
    if (extract_dir / "wave_m1_manifest.json").is_file() or (extract_dir / "cracks_dfn.csv").is_file():
        return extract_dir
    for pat in ("*/wave_m1_manifest.json", "*/cracks_dfn.csv", "*/ae_events.csv"):
        for cand in sorted(extract_dir.glob(pat)):
            return cand.parent
    return extract_dir


def _resolve_render_review(extract_dir: Path, render_review_path: str | Path | None) -> Path | None:
    if render_review_path:
        return Path(render_review_path)
    for base in (extract_dir, extract_dir.parent, extract_dir.parent.parent):
        for rel in ("evidence/render-review.json", "render-review.json"):
            cand = base / rel
            if cand.is_file():
                return cand
    return None


def _write_ae_events_csv(events: Sequence[dict[str, Any]], csv_path: Path) -> None:
    cols = [
        "event_id", "n_cracks", "tension_cracks", "shear_cracks", "dominant_type",
        "x", "y", "z", "age_s", "tau_mean", "duration_s", "m0", "mw", "r_val",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for ev in events:
            w.writerow(ev)


def _build_block4_snapshot(
    exec_id: str,
    manifest: dict[str, Any],
    cracks: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    pb_events = []
    for ck in cracks:
        mode_raw = 1 if str(ck.get("mode", "")).lower().startswith("ten") else 2
        pb_events.append(classify_pb_event("linearpbond", [0, mode_raw, None, None]))
    orphan_cnt = int(manifest.get("n_balls_c0", 0) or 0)
    snap = build_monitor_snapshot(
        MonitorQuery(run_id=exec_id),
        step=int(manifest.get("step", 0) or 0),
        live_refresh=True,
        orphan_ball_cnt=orphan_cnt,
        pb_events=pb_events,
        channels={
            "n_balls": manifest.get("n_balls"),
            "n_cracks": len(cracks),
            "n_contacts_exported": manifest.get("n_contacts_exported"),
            "n_measures": manifest.get("n_measures"),
        },
    )
    return snap.to_dict()




def compute_wet_shell_enrichment(
    cracks: Sequence[dict[str, Any]],
    *,
    r_front: float,
    specimen_radius: float = 0.025,
    peak_step: int | float | None = None,
    peak_age_s: float | None = None,
    peak_strain: float | None = None,
) -> dict[str, Any]:
    """Compute pre-peak and full-history area-normalized wet-shell crack enrichment ratios."""
    rf = float(r_front)
    rad = float(specimen_radius)
    if rad <= 0.0 or rf <= 0.0 or rf >= rad:
        return {"ok": False, "reason": f"invalid_geometry(r_front={rf}, specimen_radius={rad})"}
    wet_area_frac = 1.0 - (rf / rad) ** 2

    def _stats(subset: Sequence[dict[str, Any]]) -> dict[str, Any]:
        n_tot = len(subset)
        n_wet = 0
        for ck in subset:
            cx = float(ck.get("x", 0.0) or 0.0)
            cy = float(ck.get("y", 0.0) or 0.0)
            if math.hypot(cx, cy) >= rf:
                n_wet += 1
        wet_frac = (n_wet / n_tot) if n_tot > 0 else 0.0
        enr = (wet_frac / wet_area_frac) if (n_tot > 0 and wet_area_frac > 1e-12) else 0.0
        return {
            "n_total": n_tot,
            "n_wet": n_wet,
            "n_dry": n_tot - n_wet,
            "wet_fraction": round(wet_frac, 4),
            "wet_area_fraction": round(wet_area_frac, 4),
            "enrichment_ratio": round(enr, 4),
        }

    cutoff_src = "none"
    prepeak_cracks: list[dict[str, Any]] = []
    if peak_step is not None and any(ck.get("step") is not None for ck in cracks):
        cutoff_src = "peak_step"
        prepeak_cracks = [ck for ck in cracks if ck.get("step") is not None and float(ck["step"]) <= float(peak_step)]
    elif peak_age_s is not None and any((ck.get("age_s") is not None or ck.get("age") is not None) for ck in cracks):
        cutoff_src = "peak_age_s"
        prepeak_cracks = [
            ck for ck in cracks
            if (ck.get("age_s") if ck.get("age_s") is not None else ck.get("age")) is not None
            and float(ck.get("age_s") if ck.get("age_s") is not None else ck.get("age")) <= float(peak_age_s)
        ]
    elif peak_strain is not None and any(ck.get("strain") is not None for ck in cracks):
        cutoff_src = "peak_strain"
        prepeak_cracks = [ck for ck in cracks if ck.get("strain") is not None and float(ck["strain"]) <= float(peak_strain)]
    elif cracks:
        key_name = next((k for k in ("step", "age_s", "age") if all(ck.get(k) is not None for ck in cracks)), None)
        if key_name:
            vals = sorted(float(ck[key_name]) for ck in cracks)
            q_val = vals[max(0, int(0.40 * (len(vals) - 1)))]
            cutoff_src = f"fallback_40pct_{key_name}"
            prepeak_cracks = [ck for ck in cracks if float(ck[key_name]) <= q_val]
        else:
            cutoff_src = "fallback_40pct_order"
            prepeak_cracks = list(cracks[: max(1, int(math.ceil(0.40 * len(cracks))))])

    return {
        "ok": True,
        "r_front_m": rf,
        "specimen_radius_m": rad,
        "wet_area_fraction": round(wet_area_frac, 4),
        "peak_cutoff_source": cutoff_src,
        "prepeak": _stats(prepeak_cracks),
        "full": _stats(cracks),
    }


def run_wave_m1_analysis(
    extract_dir: str | Path,
    out_dir: str | Path | None = None,
    *,
    modules: Sequence[str] | None = None,
    render_plots: bool = True,
    render_review_path: str | Path | None = None,
    require_native_3c: bool = True,
    case_label: str = "case",
    plane: str = "xz",
    young_modulus: float = 10e9,
    poisson_ratio: float = 0.25,
    d_thresh: float = 0.008,
    dt_thresh: float = 0.05,
    r_front: float | None = None,
    specimen_radius: float | None = None,
    peak_step: int | float | None = None,
    peak_age_s: float | None = None,
) -> dict[str, Any]:
    """Run deterministic Wave M1 monitor/plot modules + Block 4 snapshot on extract_sav outputs."""
    from ..plot.ae_diagnostics_plot import build_ae_diagnostics_spec, render_ae_diagnostics_figure
    from ..plot.contact_rose_3d_plot import build_contact_rose_3d_spec, render_contact_rose_3d_suite
    from ..plot.crack_aperture_kde import (
        load_cracks_csv,
        prepare_crack_openslip_segments,
        render_crack_openslip_kde_figure,
    )
    from ..plot.sff_anisotropy_plot import build_sff_suite_spec, render_sff_coordination_figure
    from ..plot.stereonet_dfn import compute_fisher_cluster_stats, normal_to_dip_ddir, render_stereonet_suite
    t0 = time.monotonic()
    exec_id = new_request_id()
    src_dir = _resolve_extract_dir(Path(extract_dir))
    if not src_dir.is_dir():
        raise FileNotFoundError(f"extract_dir not found: {src_dir}")

    req_mods = list(modules) if modules else ["ae"]
    invalid = [m for m in req_mods if m not in VALID_WAVE_M1_MODULES]
    if invalid:
        raise ValueError(f"Unsupported Wave M1 module(s): {invalid}; valid={list(VALID_WAVE_M1_MODULES)}")

    # Native 3c ordering gate before rendering secondary Wave M1 figures.
    if render_plots and require_native_3c:
        rr_path = _resolve_render_review(src_dir, render_review_path)
        gate = assert_native_3c_verified(rr_path) if rr_path else {
            "ok": False, "reason": "missing_verified_native_3c_2curve", "native_3c_verified": 0,
        }
        if not gate.get("ok"):
            return {
                "ok": False,
                "state": "FAILED",
                "execution_id": exec_id,
                "error_code": "missing_verified_native_3c_2curve",
                "error_message": f"Native 3c_2curve must PASS read_file review before rendering Wave M1 plots ({gate.get('reason')}).",
                "gate": gate,
            }

    dest_dir = Path(out_dir) if out_dir else (src_dir / "wave_m1_analysis")
    dest_dir.mkdir(parents=True, exist_ok=True)

    manifest_p = src_dir / "wave_m1_manifest.json"
    manifest = json.loads(manifest_p.read_text(encoding="utf-8")) if manifest_p.is_file() else {}
    if manifest.get("n_balls") is None:
        npz_p = src_dir / "balls_endstate.npz"
        if npz_p.is_file():
            try:
                import numpy as _np
                with _np.load(npz_p) as _npz:
                    if "pos" in _npz.files:
                        manifest["n_balls"] = int(_npz["pos"].shape[0])
            except Exception:
                pass
    cracks_p = Path(manifest.get("cracks_csv") or (src_dir / "cracks_dfn.csv"))
    contacts_p = Path(manifest.get("contacts_csv") or (src_dir / "contacts.csv"))
    energies_p = Path(manifest.get("energies_json") or (src_dir / "energies.json"))
    measures_p = Path(manifest.get("measures_csv") or (src_dir / "measures.csv"))

    cracks = load_cracks_csv(cracks_p) if cracks_p.is_file() else []
    monitor_snapshot = _build_block4_snapshot(exec_id, manifest, cracks)

    monitor_used: set[str] = {"pb_classifier", "telemetry", "contracts"}
    plot_used: set[str] = set()
    rendered_pngs: list[str] = []
    mod_results: dict[str, Any] = {}

    if "ae" in req_mods:
        ae_csv_in = src_dir / "ae_events.csv"
        if cracks_p.is_file():
            if cracks:
                events = invert_cracks_to_ae_events(
                    cracks, d_thresh=d_thresh, dt_thresh=dt_thresh,
                    young_modulus=young_modulus, poisson_ratio=poisson_ratio,
                )
                source_kind = "cracks_dfn_inverted"
            else:
                events = []
                source_kind = "cracks_dfn_zero"
        elif ae_csv_in.is_file():
            events = load_ae_events_csv(ae_csv_in)
            source_kind = "ae_events_csv"
        else:
            raise FileNotFoundError(f"Neither cracks_dfn.csv nor ae_events.csv found in {src_dir}")

        ae_csv_out = dest_dir / "ae_events.csv"
        _write_ae_events_csv(events, ae_csv_out)
        monitor_used.update({"moment_tensor_ae", "ae_statistics"})
        if not events:
            mod_results["ae"] = {
                "source": source_kind, "status": "zero_cracks", "n_events": 0,
                "ae_events_csv": str(ae_csv_out),
                "aki_mle": None, "lsq": None, "rolling_precursor": None, "ra_af": None,
            }
        else:
            mags = [float(e["mw"]) for e in events]
            ae_collapsed = len(cracks) >= 200 and len(events) < 10
            if ae_collapsed:
                monitor_snapshot.setdefault("anomalies", []).append({
                    "code": "AE_CLUSTERING_COLLAPSED",
                    "n_cracks": len(cracks),
                    "n_events": len(events),
                    "reason": "High crack count collapsed into <10 AE events; verify physical dt_thresh/d_thresh.",
                })
            ae_out: dict[str, Any] = {
                "source": source_kind,
                "status": "AE_CLUSTERING_COLLAPSED" if ae_collapsed else "ok",
                "n_events": len(events),
                "ae_events_csv": str(ae_csv_out),
                "aki_mle": compute_aki_mle_b(mags),
                "lsq": compute_lsq_b(mags),
                "rolling_precursor": compute_rolling_b_precursor(events),
                "ra_af": {k: v for k, v in compute_deterministic_ra_af(events).items() if k != "points"},
            }
            if render_plots:
                spec = build_ae_diagnostics_spec(events, case_label=case_label)
                png_p = dest_dir / "ae_diagnostics.png"
                render_ae_diagnostics_figure(spec, out_png=png_p)
                plot_used.add("ae_diagnostics_plot")
                rendered_pngs.append(str(png_p))
                ae_out["png"] = str(png_p)
            mod_results["ae"] = ae_out

    if "rose_3d" in req_mods:
        if not contacts_p.is_file():
            raise FileNotFoundError(f"contacts.csv not found in {src_dir}")
        contacts = load_contacts_csv(contacts_p)
        net_2d = analyze_contact_network(contacts, plane=plane, n_balls=manifest.get("n_balls"))
        rose3d = analyze_contact_rose_3d(contacts)
        monitor_used.update({"contact_fabric_rose", "contact_rose_3d"})
        r_out: dict[str, Any] = {
            "n_contacts": len(contacts),
            "kanatani_ac_all": rose3d["all_fabric"]["anisotropy_ac"],
            "kanatani_ac_strong": rose3d["strong_fabric"]["anisotropy_ac"],
            "fabric_2d_anisotropy": (net_2d.get("all_fabric") or net_2d.get("all", {}).get("fabric", {})).get("anisotropy_ac"),
        }
        if render_plots:
            spec = build_contact_rose_3d_spec(contacts, case_label=case_label)
            png_p = dest_dir / "contact_rose_3d.png"
            render_contact_rose_3d_suite([spec], png_p)
            plot_used.add("contact_rose_3d_plot")
            rendered_pngs.append(str(png_p))
            r_out["png"] = str(png_p)
        mod_results["rose_3d"] = r_out

    if "sff" in req_mods:
        if not contacts_p.is_file():
            raise FileNotFoundError(f"contacts.csv not found in {src_dir}")
        c_sff = load_contacts_sff_csv(contacts_p)
        analysis = analyze_sff_and_coordination(
            c_sff,
            n_balls=manifest.get("n_balls"),
            coord_hist=manifest.get("coord_hist"),
        )
        monitor_used.add("sff_anisotropy")
        s_out: dict[str, Any] = {
            "eta_sff": analysis["sff"]["eta_sff"],
            "a_c": analysis["sff"]["a_c"],
            "a_n": analysis["sff"]["a_n"],
            "a_t": analysis["sff"]["a_t"],
            "coordination": analysis["coordination"],
        }
        if render_plots:
            spec = build_sff_suite_spec([{"case_label": case_label, "analysis": analysis}])
            png_p = dest_dir / "sff_anisotropy.png"
            render_sff_coordination_figure(spec, png_p)
            plot_used.add("sff_anisotropy_plot")
            rendered_pngs.append(str(png_p))
            s_out["png"] = str(png_p)
        mod_results["sff"] = s_out

    if "energy" in req_mods:
        from .wave_m1_fallbacks import load_energies_doc_with_csv_fallback
        e_doc = load_energies_doc_with_csv_fallback(src_dir, energies_p)
        e_doc.setdefault("case_label", case_label)
        suite = summarize_energy_suite([e_doc])
        monitor_used.add("energy_budget")
        e_out: dict[str, Any] = {
            "all_quasi_static_ok": suite["all_quasi_static_ok"],
            "max_ekin_estrain_pct": suite["max_ekin_estrain_pct"],
            "max_closure_error_pct": suite["max_closure_error_pct"],
            "item": suite["items"][0] if suite["items"] else {},
        }
        if render_plots:
            png_p = dest_dir / "energy_budget.png"
            render_energy_budget_figure(suite, png_p)
            rendered_pngs.append(str(png_p))
            e_out["png"] = str(png_p)
        mod_results["energy"] = e_out

    if "kde" in req_mods:
        if not cracks_p.is_file():
            raise FileNotFoundError(f"cracks_dfn.csv not found in {src_dir}")
        if not cracks:
            mod_results["kde"] = {"status": "zero_cracks", "n_cracks": 0, "plane": plane}
        else:
            segs = prepare_crack_openslip_segments(cracks, plane=plane)
            plot_used.add("crack_aperture_kde")
            k_out: dict[str, Any] = {"status": "ok", "n_cracks": segs["n_cracks"], "max_opening_mm": segs["max_opening_mm"], "max_slip_mm": segs["max_slip_mm"], "plane": plane}
            if render_plots:
                png_p = dest_dir / "crack_aperture_kde.png"
                render_crack_openslip_kde_figure(cracks, png_p, case_label=case_label, plane=plane)
                rendered_pngs.append(str(png_p))
                k_out["png"] = str(png_p)
            mod_results["kde"] = k_out

    if "stereonet" in req_mods:
        if not cracks_p.is_file():
            raise FileNotFoundError(f"cracks_dfn.csv not found in {src_dir}")
        if not cracks:
            mod_results["stereonet"] = {"status": "zero_cracks", "n_poles": 0}
        else:
            pairs = []
            for ck in cracks:
                if ck.get("dip") is not None and ck.get("ddir") is not None:
                    pairs.append((float(ck["dip"]), float(ck["ddir"])))
                else:
                    pairs.append(normal_to_dip_ddir(float(ck.get("nx", 0.0)), float(ck.get("ny", 0.0)), float(ck.get("nz", 1.0))))
            stats = compute_fisher_cluster_stats(pairs)
            plot_used.add("stereonet_dfn")
            st_out: dict[str, Any] = {"status": "ok", "n_poles": len(pairs), "stats": stats}
            if render_plots:
                png_p = dest_dir / "stereonet_dfn.png"
                render_stereonet_suite([{"label": case_label, "dip_ddir_pairs": pairs}], png_p)
                rendered_pngs.append(str(png_p))
                st_out["png"] = str(png_p)
            mod_results["stereonet"] = st_out

    if "crosshair" in req_mods:
        if not measures_p.is_file():
            raise FileNotFoundError(f"measures.csv not found in {src_dir}")
        measures = load_measures_csv(measures_p)
        res_ch = compute_measure_principal_stresses(measures, plane=plane)
        monitor_used.add("measure_crosshair")
        c_out: dict[str, Any] = {
            "n_measures": res_ch["n_measures"],
            "max_sigma1_mpa": res_ch["max_sigma1_mpa"],
            "mean_sigma1_mpa": res_ch["mean_sigma1_mpa"],
        }
        bounds_m = manifest.get("bounds_m")
        if isinstance(bounds_m, list) and len(bounds_m) == 6:
            b_2d = (bounds_m[0], bounds_m[1], bounds_m[4], bounds_m[5]) if plane == "xz" else (bounds_m[0], bounds_m[1], bounds_m[2], bounds_m[3])
            c_out["grid_audit"] = validate_measure_grid(measures, bounds=b_2d, plane=plane, min_balls=1)
        if render_plots:
            png_p = dest_dir / "measure_crosshair.png"
            render_measure_crosshair_figure([{"label": case_label, "result": res_ch}], png_p)
            rendered_pngs.append(str(png_p))
            c_out["png"] = str(png_p)
        mod_results["crosshair"] = c_out

    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    ledger_p = resolve_ledger_path(dest_dir)
    span = record_timing_span(
        ledger_p,
        case_id=case_label or dest_dir.name,
        source_tool="itasca_console_batch.analyze_wave_m1",
        phase="post_analysis",
        duration_ms=elapsed_ms,
        status="SUCCEEDED",
        execution_id=exec_id,
        artifacts=rendered_pngs,
        breakdown={"n_modules": len(req_mods), "n_pngs": len(rendered_pngs)},
    )
    timing = build_envelope_timing(
        ledger_p,
        span_ids=[str(span.get("span_id", ""))] if span.get("span_id") else None,
        phase="post_analysis",
        duration_ms=elapsed_ms,
    )

    has_ae_collapse = any(
        (a.get("code") == "AE_CLUSTERING_COLLAPSED")
        for a in (monitor_snapshot.get("anomalies") or [])
        if isinstance(a, dict)
    )
    eff_rf = r_front if r_front is not None else manifest.get("r_front")
    eff_rad = specimen_radius if specimen_radius is not None else (manifest.get("specimen_radius") or 0.025)
    wet_enr = None
    if cracks and eff_rf is not None and 0.0 < float(eff_rf) < float(eff_rad):
        wet_enr = compute_wet_shell_enrichment(
            cracks,
            r_front=float(eff_rf),
            specimen_radius=float(eff_rad),
            peak_step=peak_step if peak_step is not None else manifest.get("peak_step"),
            peak_age_s=peak_age_s if peak_age_s is not None else manifest.get("peak_age_s"),
        )
        mod_results["wet_shell_enrichment"] = wet_enr

    summary = {
        "ok": True,
        **({"wet_shell_enrichment": wet_enr} if wet_enr is not None else {}),
        "state": "DEGRADED" if has_ae_collapse else "SUCCEEDED",
        "has_blocking_anomaly": has_ae_collapse,
        "execution_id": exec_id,
        "extract_dir": str(src_dir),
        "out_dir": str(dest_dir),
        "case_label": case_label,
        "modules": mod_results,
        "monitor_snapshot": monitor_snapshot,
        "monitor_modules_used": sorted(monitor_used),
        "plot_modules_used": sorted(plot_used),
        "rendered_pngs": rendered_pngs,
        "timing": timing,
    }
    summary_p = dest_dir / "wave_m1_analysis_summary.json"
    summary_p.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    summary["summary_path"] = str(summary_p)
    return summary
