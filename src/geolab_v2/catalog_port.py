"""Progressive-disclosure L0/L1 catalog resource for geolab_v2 (itasca://catalog/{domain})."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .case_bridge import REPLAY_SCRIPT_TEMPLATE, VALID_V2_PRESETS

VALID_CATALOG_DOMAINS = ("theory", "code", "monitor", "postprocess", "plot")
_PERSONAL_SRC = Path(__file__).resolve().parents[1] / "itasca_geolab"


def _list_py_stems(subdir: str) -> list[str]:
    d = _PERSONAL_SRC / subdir
    if not d.is_dir():
        return []
    return sorted(p.stem for p in d.glob("*.py") if not p.name.startswith("__"))


def get_catalog_domain(domain: str) -> dict[str, Any]:
    dom = (domain or "").strip().lower()
    if dom not in VALID_CATALOG_DOMAINS:
        return {"ok": False, "error": "unknown_catalog_domain", "valid_domains": list(VALID_CATALOG_DOMAINS)}

    if dom == "theory":
        mods = _list_py_stems("bricks")
        return {
            "ok": True,
            "domain": "theory",
            "modules": mods,
            "count": len(mods),
            "l1_entrypoints": {
                "theory_oracle": "itasca_geolab.bricks.theory_oracle",
                "theory_workbench": "itasca_geolab.bricks.theory_workbench.run_theory_workbench",
                "parity_bricks": "itasca_geolab.bricks.engine",
                "promoter": "itasca_geolab.bricks.promoter.promote_calibration_to_ppc",
                "falsification": "itasca_geolab.bricks.falsification.record_physics_falsification",
            },
        }

    if dom == "code":
        mods = _list_py_stems("code")
        from itasca_geolab.code.s3_plugins import list_s3_plugins
        from itasca_geolab.code.slot_backbone import DIRECT_SHEAR_S5_CONTRACT, list_backbones
        return {
            "ok": True,
            "domain": "code",
            "modules": mods,
            "count": len(mods),
            "legacy_templates_policy": "preserve_8_templates_untouched_parallel_slot_library",
            "backbones": list_backbones(),
            "s3_plugins": list_s3_plugins(),
            "reserved_s5_contracts": [DIRECT_SHEAR_S5_CONTRACT],
            "l1_entrypoints": {
                "slot_compiler": "itasca_geolab.code.slot_compiler.compile_five_slot_script",
                "slot_backbone": "itasca_geolab.code.slot_backbone",
                "s3_plugins": "itasca_geolab.code.s3_plugins",
                "pfc_script_hygiene": "itasca_geolab.code.pfc_script_hygiene.write_p3dat_crlf",
                "rea151_linter": "itasca_geolab.code.rea151_linter.find_rea151_violations",
            },
        }

    if dom == "monitor":
        mods = _list_py_stems("monitor")
        from itasca_geolab.monitor.hook_probes import CANONICAL_PROBE_IDS, CRACK_INDEX_ALIGNMENT, list_hook_probes
        return {
            "ok": True,
            "domain": "monitor",
            "modules": mods,
            "count": len(mods),
            "canonical_probe_ids": list(CANONICAL_PROBE_IDS),
            "hook_probes": list_hook_probes(),
            "crack_index_alignment": CRACK_INDEX_ALIGNMENT,
            "l1_entrypoints": {
                "hook_probes": "itasca_geolab.monitor.hook_probes",
                "pb_classifier": "itasca_geolab.monitor.pb_classifier.classify_pb_event",
                "energy_budget": "itasca_geolab.monitor.energy_budget",
                "continuity_runner": "itasca_geolab.monitor.continuity_runner",
                "wave_m1_runner": "itasca_geolab.monitor.wave_m1_runner",
                "telemetry": "itasca_geolab.monitor.telemetry.build_monitor_snapshot",
            },
        }

    if dom == "postprocess":
        study_presets: list[str] = []
        catalog_warning: str | None = None
        try:
            from itasca_geolab.monitor import postprocess_presets as pp
            for attr in ("POST_PROCESS_RECIPES", "STUDY_PRESETS", "PRESETS", "POSTPROCESS_PRESETS"):
                val = getattr(pp, attr, None)
                if isinstance(val, dict):
                    study_presets = sorted(str(k) for k in val.keys())
                    break
        except Exception as exc:
            catalog_warning = f"{type(exc).__name__}: {exc}"
        return {
            "ok": True,
            "domain": "postprocess",
            "study_presets": study_presets,
            "catalog_warning": catalog_warning,
            "extract_profiles": ["energy", "wave_m1", "coupled_m1"],
            "l1_entrypoints": {
                "postprocess_presets": "itasca_geolab.monitor.postprocess_presets",
                "three_way_parity": "itasca_geolab.monitor.postprocess_presets.align_and_compare_three_way",
                "sav_extractor": "itasca_geolab.code.sav_extractor",
                "coupled_sav_extractor": "itasca_geolab.code.coupled_sav_extractor",
            },
        }

    mods = _list_py_stems("plot")
    return {
        "ok": True,
        "domain": "plot",
        "modules": mods,
        "count": len(mods),
        "l1_entrypoints": {"plot_router": "itasca_geolab.plot.plot_router.build_plot_plan"},
        "v2_render_presets": {k: list(v) for k, v in VALID_V2_PRESETS.items()},
        "replay_script_templates": dict(REPLAY_SCRIPT_TEMPLATE),
        "plot_boundary": (
            "Single-case 2D/3D contour/crack plots MUST use native GUI Sidecar via itasca_render "
            "(sav_origin='console'|'gui'|'replay_script', never matplotlib/PIL); "
            "multi-case comparison curves and panel grids use itasca_geolab.plot."
        ),
    }
