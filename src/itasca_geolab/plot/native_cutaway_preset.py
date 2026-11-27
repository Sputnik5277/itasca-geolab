"""FLAC3D 9.00.184 native 3/4 cutaway 1:1 reproduction preset builder (Anchors #6 & #9)."""
from __future__ import annotations

from pathlib import Path
from typing import Any


def build_flac3d_cutaway_parity_recipe(
    *,
    plot_name: str,
    field_kind: str = "extra",
    extra_index: int = 1,
    stress_quantity: str = "maximum",
    min_val: float | None = None,
    max_val: float | None = None,
    interval: float = 0.01,
    reversed_ramp: bool = True,
    smooth_gp: bool = True,
    use_zone_constant: bool = False,
    eye: tuple[float, float, float] = (0.190, -0.145, 0.218),
    center: tuple[float, float, float] = (0.0, 0.0, 0.05),
    magnification: float = 1.24,
    keep_group: str = "keep",
    out_png: str = "",
    out_f3prj: str = "",
    size_px: tuple[int, int] = (1400, 1260),
) -> dict[str, Any]:
    """Generate verified FLAC3D 9.00.184 native 3/4 cutaway commands with 1:1 visual parity guards.

    Enforces:
    - Named plot view (forbids bare 'Default' per rule #71);
    - Mutually exclusive smooth GP interpolation vs piecewise-constant zone method;
    - Official 9.0 syntax: ``polygons fill on outline active off``, ``ramp rainbow [reversed on]``;
    - Unique per-field ``.f3prj`` paired to ``out_png`` stem (prevents overwriting shared project files).
    """
    pname = str(plot_name or "").strip()
    if not pname or pname.lower() == "default":
        raise ValueError("plot_name must be an explicit non-Default name (e.g. 'p13_sr')")
    if smooth_gp and use_zone_constant:
        raise ValueError("smooth_gp and use_zone_constant cannot both be True; choose GP smooth OR zone constant")
    if field_kind not in ("extra", "stress-principal"):
        raise ValueError(f"Unsupported field_kind={field_kind!r}; expected 'extra' or 'stress-principal'")
    if interval <= 0.0:
        raise ValueError(f"interval must be > 0, got {interval}")

    # Enforce per-field paired .f3prj naming when out_png is provided
    resolved_prj = str(out_f3prj or "").strip()
    if out_png and not resolved_prj:
        resolved_prj = str(Path(out_png).with_suffix(".f3prj")).replace("\\", "/")
    elif out_png and resolved_prj:
        if Path(out_png).stem.lower() != Path(resolved_prj).stem.lower():
            raise ValueError(
                f"Per-field .f3prj stem mismatch: {Path(resolved_prj).name} vs {Path(out_png).name}"
            )

    if field_kind == "extra":
        contour_tok = f"contour extra index {int(extra_index)}"
    else:
        contour_tok = f"contour stress-principal quantity {stress_quantity}"
    if use_zone_constant:
        contour_tok += " method constant"

    ramp_tok = "ramp rainbow reversed on" if reversed_ramp else "ramp rainbow"
    bounds_tok = ""
    if min_val is not None and max_val is not None:
        bounds_tok = f" minimum {float(min_val):.6g} maximum {float(max_val):.6g}"
    interval_tok = f" interval {float(interval):.6g}"
    range_tok = f" range group '{keep_group}'" if keep_group else ""

    lines = [
        f"plot create '{pname}'",
        f"plot '{pname}' view projection perspective",
        f"plot '{pname}' view center ({center[0]:.6g}, {center[1]:.6g}, {center[2]:.6g})",
        f"plot '{pname}' view eye ({eye[0]:.6g}, {eye[1]:.6g}, {eye[2]:.6g})",
        f"plot '{pname}' view magnification {float(magnification):.4g}",
        (
            f"plot '{pname}' item create zone active on {contour_tok} {ramp_tok}"
            f"{bounds_tok}{interval_tok} polygons fill on outline active off{range_tok}"
        ),
    ]
    if resolved_prj:
        lines.append(f"project save '{resolved_prj}'")
    if out_png:
        png_posix = str(out_png).replace("\\", "/")
        lines.append(
            f"plot '{pname}' export bitmap filename '{png_posix}' size {int(size_px[0])} {int(size_px[1])}"
        )

    return {
        "plot_name": pname,
        "field_kind": field_kind,
        "contour_mode": "zone_constant" if use_zone_constant else "gp_smooth",
        "reversed_ramp": bool(reversed_ramp),
        "out_png": out_png,
        "out_f3prj": resolved_prj,
        "commands": lines,
        "script_text": "\n".join(lines) + "\n",
    }
