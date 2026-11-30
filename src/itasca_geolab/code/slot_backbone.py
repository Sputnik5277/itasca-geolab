"""M3 Dual-Engine (PFC3D & FLAC3D) Orthogonal Five-Slot Rock Mechanics Backbones."""
from __future__ import annotations

from typing import Any

from .slot_backbone_flac_presets import render_flac_init_velocity_block
from .slot_backbone_specs import (
    BACKBONE_REGISTRY,
    FIVE_BACKBONE_SLOTS,
    HOOK_ANCHORS,
    FiveSlotBackboneSpec,
    SlotBlockSpec,
)

DIRECT_SHEAR_S5_CONTRACT: dict[str, Any] = {
    "loading_mode": "direct_shear",
    "status": "RESERVED_CONTRACT",
    "supported_engines": ["pfc3d", "flac3d"],
    "required_params": ["normal_stress_pa", "shear_vel", "max_cycles", "shear_plane_z"],
    "expected_outputs": ["shear_stress_pa", "shear_disp_m", "normal_disp_m"],
}

__all__ = [
    "BACKBONE_REGISTRY", "DIRECT_SHEAR_S5_CONTRACT", "FIVE_BACKBONE_SLOTS",
    "FiveSlotBackboneSpec", "HOOK_ANCHORS", "SlotBlockSpec",
    "derive_backbone_computed_params", "get_backbone", "list_backbones",
]


def derive_backbone_computed_params(engine: str, loading_mode: str, params: dict[str, Any]) -> dict[str, Any]:
    """Derive geometric helpers (half_height, strip widths, boundary eps) without mutating caller params."""
    out = dict(params)
    r = float(out.get("radius", 0.025))
    h = float(out.get("height", 0.10))
    t = float(out.get("thickness", 0.025))
    out.setdefault("half_height", round(h / 2.0, 6))
    out.setdefault("half_height_pad", round(h / 2.0 + 0.01, 6))
    out.setdefault("vessel_height", round(h + 0.02, 6))
    out.setdefault("half_thick", round(t / 2.0, 6))
    out.setdefault("half_thick_pad", round(t / 2.0 + 0.005, 6))
    out.setdefault("vessel_thick", round(t + 0.01, 6))
    out.setdefault("height_minus_eps", round(h - 1e-6, 6))
    out.setdefault("height_plus_eps", round(h + 1e-6, 6))
    out.setdefault("radius_strip", round(r * 0.96, 6))
    out.setdefault("strip_half", round(r * 0.12, 6))
    out.setdefault("diameter", round(2.0 * r, 6))
    out.setdefault("bts_strip_half_y", round(t / 2.0 + 0.002, 6))
    out.setdefault("bts_platen_half_x", round(r * 1.05, 6))
    out["bts_platen_fric"] = max(0.20, float(out.get("platen_fric", 0.0) or 0.0))
    out.setdefault("ogrid_dim", round(r * 0.20, 6))
    out.setdefault("mesh_core", 5)
    out.setdefault("front_width", 0.0025)
    lv = float(out.get("load_vel", 1e-6))
    out.setdefault("load_vgrad", round(lv / max(h, 1e-9), 9))
    nu = float(out.get("poisson", 0.25))
    if not (0.0 <= nu < 0.5):
        raise ValueError(f"Physical Poisson's ratio must satisfy 0.0 <= poisson < 0.5, got {nu!r}")
    out.setdefault("load_vgrad_lat", round(nu * float(out["load_vgrad"]), 9))
    raw_mode = out.get("init_velocity_mode")
    if (not raw_mode or str(raw_mode).strip().lower() == "axial") and bool(out.get("ogrid_poisson_vgrad", False)):
        raw_mode = "triaxial_poisson"
    eff_vel_mode = str(raw_mode or "axial").strip().lower()
    out["init_velocity_mode"] = eff_vel_mode
    out.setdefault(
        "s5_init_vel_block",
        render_flac_init_velocity_block(
            eff_vel_mode,
            load_vgrad=float(out["load_vgrad"]),
            load_vgrad_lat=float(out["load_vgrad_lat"]),
        ),
    )
    if "dp_dilation" not in params and "dp_qphi" in out:
        out["dp_dilation"] = round(0.25 * float(out["dp_qphi"]), 6)
    if engine == "pfc3d" and loading_mode == "triaxial" and "confining_force_n" not in params:
        conf_pa = float(out.get("confining_pa", 5.0e6))
        out["confining_force_n"] = round(-conf_pa * 3.141592653589793 * (r ** 2), 4)
    out.setdefault("fj_nal", 3)
    out.setdefault("fj_ten_dry", float(out.get("pb_ten_dry", 8.0e6)))
    out.setdefault("fj_coh_dry", float(out.get("pb_coh_dry", 16.0e6)))
    out.setdefault("fj_fa", float(out.get("pb_fa", 35.0)))
    return out


def get_backbone(engine: str, loading_mode: str) -> FiveSlotBackboneSpec:
    key = ((engine or "").strip().lower(), (loading_mode or "").strip().lower())
    if key not in BACKBONE_REGISTRY:
        avail = [f"{e}:{m}" for e, m in sorted(BACKBONE_REGISTRY)]
        raise KeyError(f"Unsupported backbone ({key[0]!r}, {key[1]!r}); available: {avail}")
    return BACKBONE_REGISTRY[key]


def list_backbones() -> list[dict[str, Any]]:
    return [BACKBONE_REGISTRY[k].to_catalog_summary() for k in sorted(BACKBONE_REGISTRY)]
