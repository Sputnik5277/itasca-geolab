"""Three integration shafts connecting geolab_v2 kernel to Block 3 Plot, Block 6 Closeout, and own-library/cases."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

SAFE_CASE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,95}$")
DEFAULT_CASES_ROOT = Path(r"D:\CodexSidecars\itasca-mcp\own-library\cases")
DEFAULT_PARITY_BRICKS_ROOT = Path(r"D:\CodexSidecars\itasca-mcp\own-library\parity-bricks")
DEFAULT_ROADMAPS_ROOT = Path(r"D:\CodexSidecars\itasca-geolab\runtime\roadmaps")
_PROTECTED_CASE_PREFIX_RE = re.compile(r"^(?:V0[1-4]|S(?:0[2-9]|1[0-7]))(?:_|$)", re.IGNORECASE)
_MANIFEST_LOCK = threading.Lock()


def is_protected_formal_case(case_id: str, case_dir: Path | None = None) -> tuple[bool, str]:
    """Guard formal benchmark/published cases (V01..V04, S02..S17, closeout verdicts, or .case_lock) against overwrite."""
    cid = (case_id or "").strip()
    if _PROTECTED_CASE_PREFIX_RE.match(cid):
        return True, f"protected_formal_case_id:{cid}"
    if case_dir is not None:
        cdir = Path(case_dir)
        if (cdir / ".case_lock").exists():
            return True, "case_lock_present"
        if (cdir / "evidence" / "autoloop-closeout.json").is_file() or (cdir / "evidence" / "closeout_verdict.json").is_file():
            return True, "closeout_verdict_present"
    return False, ""


def validate_case_id(case_id: str) -> str:
    cid = (case_id or "").strip()
    if not SAFE_CASE_ID_RE.match(cid) or ".." in cid or "/" in cid or "\\" in cid:
        raise ValueError(f"Unsafe or invalid case_id: {case_id!r} (must match {SAFE_CASE_ID_RE.pattern})")
    return cid


def resolve_case_dir(case_id: str, *, cases_root: Path | None = None) -> Path:
    cid = validate_case_id(case_id)
    root_abs = os.path.abspath(str(cases_root or DEFAULT_CASES_ROOT))
    cdir_abs = os.path.abspath(os.path.join(root_abs, cid))
    if not os.path.normcase(cdir_abs).startswith(os.path.normcase(root_abs).rstrip("\\/") + os.sep):
        raise ValueError(f"Path traversal blocked for case_id: {case_id!r}")
    return Path(cdir_abs)


def mirror_job_outputs_to_case(
    *,
    case_id: str,
    job_id: str,
    product: str,
    operation: str,
    produced_files: dict[str, Path],
    cas_hashes: dict[str, str],
    work_dir: Path | None = None,
    trace_id: str | None = None,
    threads_assigned: int | None = None,
    cases_root: Path | None = None,
    status: str = "SUCCEEDED",
    mirror_files: bool = True,
    script_src: Path | None = None,
) -> dict[str, Any]:
    """Shaft 1: Mirror immutable CAS artifacts (and failed trial records) into case outputs/ with v2_manifest provenance."""
    from itasca_geolab.core.io_guards import is_pytest_live_target_blocked

    cdir = resolve_case_dir(case_id, cases_root=cases_root)
    if is_pytest_live_target_blocked(cdir):
        return {
            "case_dir": str(cdir),
            "mirrored": {},
            "manifest_path": None,
            "skipped_pytest_isolation": True,
        }
    sim_dir = cdir / "outputs" / "sim"
    plots_dir = cdir / "outputs" / "plots"
    sim_dir.mkdir(parents=True, exist_ok=True)
    plots_dir.mkdir(parents=True, exist_ok=True)

    mirrored: dict[str, str] = {}
    if mirror_files:
        for kind, src in produced_files.items():
            if not src.is_file():
                continue
            dst = (plots_dir / src.name) if kind in ("png", "prj") else (sim_dir / src.name)
            shutil.copy2(src, dst)
            mirrored[kind] = str(dst)

        # Also mirror results_summary.json if the headless solve script emitted one inside work_dir
        if work_dir is not None:
            src_sum = work_dir / "results_summary.json"
            if src_sum.is_file() and src_sum.stat().st_size > 0:
                dst_sum = cdir / "outputs" / "results_summary.json"
                shutil.copy2(src_sum, dst_sum)
                mirrored["results_summary"] = str(dst_sum)

    from .code_archive import archive_job_script_to_case
    code_arch = archive_job_script_to_case(
        cdir,
        job_id=job_id,
        product=product,
        operation=operation,
        status=status,
        trace_id=trace_id or "",
        script_src=script_src,
        work_dir=work_dir,
        cas_hashes=cas_hashes,
        mirrored_outputs=mirrored,
    )
    if code_arch.get("script_path"):
        mirrored["script"] = str(code_arch["script_path"])

    manifest_p = cdir / "outputs" / "v2_manifest.json"
    with _MANIFEST_LOCK:
        entries: list[dict[str, Any]] = []
        if manifest_p.is_file():
            try:
                old = json.loads(manifest_p.read_text(encoding="utf-8"))
                if isinstance(old, dict) and isinstance(old.get("runs"), list):
                    entries = list(old["runs"])
            except Exception:
                entries = []
        run_entry: dict[str, Any] = {
            "job_id": job_id,
            "trace_id": trace_id or "",
            "status": status,
            "threads_assigned": threads_assigned,
            "product": product,
            "operation": operation,
            "cas_hashes": dict(cas_hashes),
            "mirrored": dict(mirrored),
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        if code_arch:
            run_entry["script_rel_path"] = code_arch.get("script_rel_path")
            run_entry["script_sha256"] = code_arch.get("script_sha256")
            if code_arch.get("raw_script_rel_path"):
                run_entry["raw_script_rel_path"] = code_arch.get("raw_script_rel_path")
        entries.append(run_entry)
        manifest_doc: dict[str, Any] = {
            "schema": "geolab.v2_case_manifest@1.0",
            "case_id": case_id,
            "runs": entries[-500:],
        }
        if code_arch.get("code_index_rel_path"):
            manifest_doc["code_index_path"] = code_arch["code_index_rel_path"]
        elif (cdir / "outputs" / "code" / "runs" / "index.jsonl").is_file():
            manifest_doc["code_index_path"] = "outputs/code/runs/index.jsonl"
        tmp_p = manifest_p.with_name(f".v2_manifest.{job_id}.tmp")
        tmp_p.write_text(
            json.dumps(manifest_doc, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp_p, manifest_p)
    try:
        from .lineage_events import backfill_case_lineage_events
        backfill_case_lineage_events(cdir, trace_ids=[trace_id] if trace_id else None, canonical_only=True)
    except Exception:
        pass
    return {
        "case_dir": str(cdir),
        "mirrored": mirrored,
        "manifest_path": str(manifest_p),
        "code_archive": code_arch,
    }



VALID_V2_PRESETS: dict[str, tuple[str, ...]] = {
    "pfc3d": ("rock_mode_b", "displacement", "pfc_displacement", "velocity", "pfc_velocity", "pfc_cracks_red_blue", "pfc_cracks_frameless"),
    "pfc2d": ("rock_mode_b", "displacement", "pfc_displacement", "velocity", "pfc_velocity", "pfc_cracks_red_blue", "pfc_cracks_frameless"),
    "flac3d": ("rock_mode_b", "displacement", "flac_displacement", "flac_stress", "flac_plastic", "flac_pore_pressure", "flac_3quarter_cutaway", "flac_3quarter_frameless", "flac_s1_cutaway", "flac_s3_cutaway"),
    "flac2d": ("rock_mode_b", "displacement", "flac_displacement", "flac_stress", "flac_plastic", "flac_pore_pressure", "flac_3quarter_cutaway", "flac_s1_cutaway"),
    "3dec": ("rock_mode_b", "displacement", "3dec_displacement"),
}

REPLAY_SCRIPT_TEMPLATE: dict[str, str] = {
    "pfc3d": (
        "import itasca\n"
        "itasca.command(\"python-reset-state false\")\n"
        "# Note: 9.00.184 3D console .sav is unsafe; replay .p3dat endstate (or use sav_origin='gui' for GUI-saved .sav)\n"
        "itasca.command(\"program call 'D:/CodexSidecars/itasca-mcp/own-library/cases/<CASE_ID>/outputs/sim/replay_endstate.p3dat'\")\n"
        "try:\n    itasca.command(\"plot 'v2_pub' delete\")\nexcept Exception:\n    pass\n"
        "try:\n    itasca.command(\"plot create 'v2_pub'\")\nexcept Exception:\n    itasca.command(\"plot 'v2_pub' clear\")\n"
        "itasca.command(\"plot 'v2_pub' title-job active false\")\n"
        "itasca.command(\"plot 'v2_pub' item create ball active on color-by vector-attribute 'displacement'\")\n"
        "if '{prj_str}':\n"
        "    try:\n"
        "        itasca.command(\"project save '{prj_str}'\")\n"
        "    except Exception:\n"
        "        pass\n"
        "itasca.command(\"plot 'v2_pub' export bitmap filename '{png_str}' size 2400 1600\")\n"
    ),
    "flac3d": (
        "import itasca\n"
        "itasca.command(\"python-reset-state false\")\n"
        "# Note: 9.00.184 3D console .sav is unsafe; replay .f3dat endstate (or use sav_origin='gui' for GUI-saved .sav)\n"
        "itasca.command(\"program call 'D:/CodexSidecars/itasca-mcp/own-library/cases/<CASE_ID>/outputs/sim/replay_endstate.f3dat'\")\n"
        "try:\n    itasca.command(\"plot 'v2_pub' delete\")\nexcept Exception:\n    pass\n"
        "try:\n    itasca.command(\"plot create 'v2_pub'\")\nexcept Exception:\n    itasca.command(\"plot 'v2_pub' clear\")\n"
        "itasca.command(\"plot 'v2_pub' title-job active false\")\n"
        "itasca.command(\"plot 'v2_pub' item create zone active on contour displacement quantity mag\")\n"
        "if '{prj_str}':\n"
        "    try:\n"
        "        itasca.command(\"project save '{prj_str}'\")\n"
        "    except Exception:\n"
        "        pass\n"
        "itasca.command(\"plot 'v2_pub' export bitmap filename '{png_str}' size 2400 1600\")\n"
    ),
}


def validate_v2_preset(product: str, preset: str | None) -> str:
    """Validate preset strictly against VALID_V2_PRESETS for the target product (no silent velocity fallback)."""
    p_low = (product or "").strip().lower()
    allowed = VALID_V2_PRESETS.get(p_low, ("rock_mode_b", "displacement"))
    if preset is None or not str(preset).strip():
        return "rock_mode_b"
    cand = str(preset).strip().lower()
    if cand not in allowed:
        raise ValueError(f"Unknown preset {preset!r} for {p_low or 'unknown'}. Valid presets: {list(allowed)}")
    return cand


_FRAMELESS_PORTRAIT_PRESETS: frozenset[str] = frozenset({
    "pfc_cracks_frameless",
    "flac_3quarter_frameless",
    "flac_s1_cutaway",
    "flac_s3_cutaway",
})


def build_v2_preset_render_code(
    product: str,
    preset: str,
    sav_str: str,
    png_str: str,
    title: str,
    *,
    prj_str: str | None = None,
    bitmap_size: tuple[int, int] | None = None,
) -> str:
    """Shaft 2: Pure-codegen Block 3 Lego preset renderer (strict preset enum, TNR+STIX + project save)."""
    from itasca_geolab.plot.figure_spec import _style; from itasca_geolab.plot.plot_archetype_adapters import PFC_CLEAT_FRACTURE_COLOR_LABELS as _cleat_lbls

    p_low = product.lower()
    preset_low = validate_v2_preset(p_low, preset)
    _style_prod = "pfc3d" if p_low in ("pfc2d", "pfc3d") else "flac3d"
    style = _style("paper", _style_prod)
    safe_title = (title or "Itasca-GeoLab Publication Figure").replace("'", "").replace('"', "")
    font = "Times New Roman"
    is_3d = p_low in ("pfc3d", "flac3d", "3dec")

    is_frameless_portrait = preset_low in _FRAMELESS_PORTRAIT_PRESETS
    cmds: list[str] = [
        "plot 'v2_pub' clear",
        f"plot 'v2_pub' background '{style.background}'",
        "plot 'v2_pub' title-job active false",
        *(
            [
                "plot 'v2_pub' outline active off",
                "plot 'v2_pub' title active false",
                "plot 'v2_pub' legend active false",
            ]
            if is_frameless_portrait
            else [
                "plot 'v2_pub' outline active on width 2 color 'black'",
                f"plot 'v2_pub' title active true text '{safe_title}' size {15 if len(safe_title) > 54 else (18 if len(safe_title) > 40 else 22)} family '{font}' style bold color 'black'",
                "plot 'v2_pub' legend active true placement left size 26,55",
            ]
        ),
    ]

    pre_plot_py: list[str] = []
    _is_flac_3q_oblique = False
    if p_low in ("pfc3d", "pfc2d"):
        if preset_low in ("pfc_cracks_red_blue", "pfc_cracks_frameless"):
            frameless = preset_low == "pfc_cracks_frameless"
            if frameless:
                cmds.extend([
                    "plot 'v2_pub' outline active off",
                    "plot 'v2_pub' title active false",
                    "plot 'v2_pub' legend active false",
                ])
            cmds.append(
                "plot 'v2_pub' item create ball active on "
                "color-by text-attribute 'group' Any color-options named maximum-names 1000000 name-controls true "
                "colors global off clear label 'None' active on color 'wheat' "
                "label 'Default=rock' active on color 'wheat' label 'Default=coal' active on color 'wheat' "
                "transparency 84 legend active off"
            )
            frac_leg = (
                "legend active off"
                if frameless
                else f"legend active on title active true text 'Micro-Cracks (Red=Tension, Blue=Shear)' size 20 family '{font}' style bold color 'black'"
            )
            fracture_cmd = (
                "try:\n"
                "    itasca.command(\"plot 'v2_pub' item create fracture active on "
                "shape fracture shrink-factor target 0.05 value 1 fill on outline active on width 1 color 'black' "
                "color-by text-attribute 'group' Any color-options named maximum-names 1000000 name-controls true "
                "colors global off clear label 'Default=tension' active on color 'red' label 'Default=shear' active on color 'blue' "
                "label 'Default=Tension_Crack' active on color 'red' label 'Default=Shear_Crack' active on color 'blue' "
                "label 'tension' active on color 'red' label 'shear' active on color 'blue' label 'Tension_Crack' active on color 'red' label 'Shear_Crack' active on color 'blue' "
                f"{_cleat_lbls}"
                f"{frac_leg}\")\n"
                "except Exception as _frac_exc:\n"
                "    raise RuntimeError(f'pfc_cracks_red_blue fracture render failed: {_frac_exc}') from _frac_exc\n"
            )
        elif preset_low in ("rock_mode_b", "displacement", "pfc_displacement"):
            cmds.append(
                "plot 'v2_pub' item create ball active on color-by vector-attribute 'displacement' "
                f"legend active on title active true text 'Displacement |u| (m) [ISRM +Comp]' size 22 family '{font}' style bold color 'black' "
                f"scaled labels active true size 16 family '{font}' style normal color 'black' format 0 precision 4"
            )
            fracture_cmd = (
                "try:\n"
                "    itasca.command(\"plot 'v2_pub' item create fracture active on legend active off\")\n"
                "except Exception:\n"
                "    pass\n"
            )
        else:
            cmds.append(
                "plot 'v2_pub' item create ball active on color-by attribute 'velocity' "
                f"legend active on title active true text 'Velocity |v| (m/s)' size 22 family '{font}' style bold color 'black' "
                f"scaled labels active true size 16 family '{font}' style normal color 'black' format 0 precision 4"
            )
            fracture_cmd = ""
    elif p_low == "3dec":
        cmds.append("plot 'v2_pub' item create block active on contour displacement quantity mag")
        fracture_cmd = ""
    else:
        if preset_low == "flac_stress":
            cmds.append("plot 'v2_pub' item create zone active on contour stress quantity zz")
        elif preset_low == "flac_plastic":
            cmds.append("plot 'v2_pub' item create zone active on label state")
        elif preset_low == "flac_pore_pressure":
            cmds.append("plot 'v2_pub' item create zone active on contour pore-pressure")
        elif preset_low in ("flac_3quarter_cutaway", "flac_3quarter_frameless", "flac_s1_cutaway", "flac_s3_cutaway"):
            if p_low == "flac3d":
                _fish_3q = (
                    "fish define _v2_tag_3q\n"
                    "  local _sx = 0.0\n"
                    "  local _sy = 0.0\n"
                    "  local _sz = 0.0\n"
                    "  local _xmin = 1.0e30\n"
                    "  local _xmax = -1.0e30\n"
                    "  local _zmin = 1.0e30\n"
                    "  local _zmax = -1.0e30\n"
                    "  local _n = 0\n"
                    "  loop foreach local _z1 zone.list\n"
                    "    local _p1 = zone.pos(_z1)\n"
                    "    local _px = comp.x(_p1)\n"
                    "    local _py = comp.y(_p1)\n"
                    "    local _pz = comp.z(_p1)\n"
                    "    _sx = _sx + _px\n"
                    "    _sy = _sy + _py\n"
                    "    _sz = _sz + _pz\n"
                    "    if _px < _xmin then\n      _xmin = _px\n    endif\n"
                    "    if _px > _xmax then\n      _xmax = _px\n    endif\n"
                    "    if _pz < _zmin then\n      _zmin = _pz\n    endif\n"
                    "    if _pz > _zmax then\n      _zmax = _pz\n    endif\n"
                    "    _n = _n + 1\n"
                    "  endloop\n"
                    "  global _v2_cx = 0.0\n"
                    "  global _v2_cy = 0.0\n"
                    "  global _v2_cz = 0.0\n"
                    "  global _v2_dx = 0.05\n"
                    "  global _v2_dz = 0.10\n"
                    "  if _n > 0 then\n"
                    "    _v2_cx = _sx / _n\n"
                    "    _v2_cy = _sy / _n\n"
                    "    _v2_cz = _sz / _n\n"
                    "    _v2_dx = math.max(1.0e-4, _xmax - _xmin)\n"
                    "    _v2_dz = math.max(1.0e-4, _zmax - _zmin)\n"
                    "  endif\n"
                    "  loop foreach local _z2 zone.list\n"
                    "    local _p2 = zone.pos(_z2)\n"
                    "    if comp.x(_p2) > _v2_cx & comp.y(_p2) < _v2_cy then\n"
                    "      zone.group(_z2, 'v2_cutaway') = 'cut_1q'\n"
                    "    else\n"
                    "      zone.group(_z2, 'v2_cutaway') = 'keep_3q'\n"
                    "    endif\n"
                    "  endloop\n"
                    "end\n"
                    "[_v2_tag_3q]"
                )
                pre_plot_py.append(f"itasca.command({_fish_3q!r})")
                _is_flac_3q_oblique = True
                if preset_low == "flac_s1_cutaway":
                    cmds.extend(["plot 'v2_pub' outline active off", "plot 'v2_pub' title active false", "plot 'v2_pub' legend active false"])
                    cmds.append(
                        "plot 'v2_pub' item create zone active on contour stress quantity maximum method average "
                        "ramp rainbow range group 'keep_3q' slot 'v2_cutaway'"
                    )
                elif preset_low == "flac_s3_cutaway":
                    cmds.extend(["plot 'v2_pub' outline active off", "plot 'v2_pub' title active false", "plot 'v2_pub' legend active false"])
                    cmds.append(
                        "plot 'v2_pub' item create zone active on contour stress quantity minimum method average "
                        "ramp rainbow range group 'keep_3q' slot 'v2_cutaway'"
                    )
                elif preset_low == "flac_3quarter_frameless":
                    cmds.extend(["plot 'v2_pub' outline active off", "plot 'v2_pub' title active false", "plot 'v2_pub' legend active false"])
                    cmds.append(
                        "plot 'v2_pub' item create zone active on contour displacement quantity mag method average "
                        "ramp rainbow range group 'keep_3q' slot 'v2_cutaway'"
                    )
                else:
                    cmds.append(
                        "plot 'v2_pub' item create zone active on contour displacement quantity mag method average "
                        "range group 'keep_3q' slot 'v2_cutaway'"
                    )
            else:
                cmds.append("plot 'v2_pub' item create zone active on contour displacement quantity mag method average")
        else:
            cmds.append("plot 'v2_pub' item create zone active on contour displacement quantity mag")
        fracture_cmd = ""

    if not is_frameless_portrait:
        cmds.append("plot 'v2_pub' item create axes active on")
    if is_3d and not _is_flac_3q_oblique:
        cmds.append("plot 'v2_pub' view projection parallel")
    if not _is_flac_3q_oblique:
        cmds.append("plot 'v2_pub' view reset")
    cmds.extend([
        "plot 'v2_pub' current",
        "plot 'v2_pub' show",
        "plot 'v2_pub' update on",
    ])

    py_lines = [
        "import itasca",
        'itasca.command("python-reset-state false")',
        f'itasca.command("model restore \'{sav_str}\'")',
        *pre_plot_py,
        "try:\n    itasca.command(\"plot 'v2_pub' delete\")\nexcept Exception:\n    pass",
        "try:\n    itasca.command(\"plot create 'v2_pub'\")\nexcept Exception:\n    itasca.command(\"plot 'v2_pub' clear\")",
    ]
    for c in cmds:
        py_lines.append(f'itasca.command({c!r})')
    if _is_flac_3q_oblique:
        py_lines.extend([
            "itasca.command(\"plot 'v2_pub' item modify 1 polygons outline active off\")",
            "_cx, _cy, _cz = float(itasca.fish.get('_v2_cx')), float(itasca.fish.get('_v2_cy')), float(itasca.fish.get('_v2_cz'))",
            "_dx, _dz = float(itasca.fish.get('_v2_dx')), float(itasca.fish.get('_v2_dz'))",
            "_cam_r = max(_dx, _dz * 0.5) * 2.30",
            "itasca.command(f\"plot 'v2_pub' view projection perspective center ({_cx:.6g},{_cy:.6g},{_cz:.6g}) eye ({_cx + _cam_r:.6g},{_cy - _cam_r:.6g},{_cz + 0.48 * _dz:.6g}) magnification 0.96\")",
            "itasca.command(\"plot 'v2_pub' update on\")",
        ])
    if fracture_cmd:
        py_lines.append(fracture_cmd.rstrip())
    if prj_str:
        py_lines.append(f"try:\n    itasca.command(\"project save '{prj_str}'\")\nexcept Exception:\n    pass")
    exp_w, exp_h = bitmap_size if bitmap_size is not None else ((1200, 1600) if is_frameless_portrait else (2400, 1600))
    py_lines.append(f'itasca.command("plot \'v2_pub\' export bitmap filename \'{png_str}\' size {int(exp_w)} {int(exp_h)}")')
    return "\n".join(py_lines) + "\n"


def _update_closeout_receipt_file(
    receipt_path: Path,
    *,
    receipts_dicts: list[dict[str, Any]],
    pkg: dict[str, Any] | None,
    resolved_trace_id: str,
    write_back: bool | None = None,
) -> bool:
    from .lineage_events import _is_blocked_pytest_live_path
    if _is_blocked_pytest_live_path(receipt_path):
        return False
    existing: dict[str, Any] = {}
    if receipt_path.is_file():
        try:
            loaded = json.loads(receipt_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(loaded, dict):
                existing = loaded
        except Exception:
            existing = {}
    updated = dict(existing)
    updated["bi_level_closeout_version"] = "2.0"
    updated["closeout_trace_id"] = updated.get("closeout_trace_id") or resolved_trace_id
    if write_back is not None:
        updated["write_back"] = bool(write_back)
    updated["writeback_receipts"] = receipts_dicts
    if isinstance(pkg, dict) and pkg.get("ok"):
        updated["ro_crate_path"] = pkg.get("ro_crate_path")
        updated["metrics_lock_sha256"] = pkg.get("metrics_lock_sha256")
        updated["prov_used"] = pkg.get("used_assets") or []
        updated["prov_was_derived_from"] = pkg.get("derived_assets") or []
    # Deterministic idempotency: skip rewrite if content is already identical
    if existing == updated:
        return False
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = receipt_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(receipt_path)
    return True


def run_v2_case_closeout(
    case_id: str,
    *,
    mode: str = "full",
    write_back: bool = False,
    require_render_review: bool = False,
    product: str = "pfc2d",
    trace_id: str | None = None,
    cases_root: Path | None = None,
    db_path: Path | None = None,
    parity_bricks_root: Path | None = None,
    fts_db_path: Path | None = None,
    roadmap_root: Path | None = None,
    require_auditor_verdict: bool | None = None,
    require_audit_gallery: bool = False,
) -> dict[str, Any]:
    """Shaft 3: Bridge geolab_v2 itasca_artifact(action='closeout') to Block 6 bi-level closeout & RSI cycle."""
    from itasca_geolab.closeout.assertions import _collect_summary_blockers, _validate_results_summary, closeout_own_case
    from itasca_geolab.closeout.asset_packager import package_case_research_object
    from itasca_geolab.closeout.contracts import CloseoutInput
    from itasca_geolab.closeout.writeback import emit_closeout_writeback
    from itasca_geolab.code.env_fingerprint import collect_env_fingerprint
    from .lineage_events import (
        DEFAULT_WORKFLOW_DB_PATH,
        backfill_case_lineage_events,
        emit_lineage_event,
        extract_intake_used_ids,
        read_case_lineage_events,
    )

    cdir = resolve_case_dir(case_id, cases_root=cases_root)
    summary_p = cdir / "outputs" / "results_summary.json"
    if not summary_p.is_file():
        return {"accepted": False, "case_id": case_id, "error": f"Missing {summary_p}"}

    summary_data: dict[str, Any] = {}
    verdict_doc: dict[str, Any] = {"accepted": False, "mode": mode, "case_dir": str(cdir)}
    closeout_exc: Exception | None = None
    try:
        summary_data = _validate_results_summary(summary_p)
        if mode == "headless_numeric":
            blockers = _collect_summary_blockers(summary_data)
            if blockers:
                raise ValueError(f"Summary quality gate blocked headless closeout: {', '.join(blockers)}")
            receipt_p = cdir / "evidence" / "autoloop-closeout.json"
            if not receipt_p.is_file():
                raise ValueError(f"Missing evidence/autoloop-closeout.json in {cdir}")
            try:
                co_doc = json.loads(receipt_p.read_text(encoding="utf-8"))
            except Exception as exc:
                raise ValueError(f"Unreadable evidence/autoloop-closeout.json: {exc}") from exc
            if not isinstance(co_doc, dict):
                raise ValueError("Invalid evidence/autoloop-closeout.json: expected JSON object")
            if not (co_doc.get("accepted") is True or str(co_doc.get("status") or "").upper() in ("PASS", "PASSED", "CLOSED")):
                raise ValueError("Headless closeout blocked: autoloop-closeout.json is not accepted/PASS")
            manifest_p = cdir / "outputs" / "v2_manifest.json"
            runs = json.loads(manifest_p.read_text(encoding="utf-8")).get("runs", []) if manifest_p.is_file() else []
            verdict_doc = {
                "accepted": True,
                "mode": "headless_numeric",
                "case_dir": str(cdir),
                "v2_runs_recorded": len(runs),
                "png_count": 0,
                "paired_plots": 0,
            }
        else:
            verdict_doc = closeout_own_case(cdir, require_render_review=require_render_review, update_global_index=bool(write_back))
            from itasca_geolab.closeout.closeout_service import (
                check_contour_curve_peak_consistency,
                check_table2_stress_completeness,
                reconcile_plot_plan_with_disk,
            )
            pp_rec = reconcile_plot_plan_with_disk(cdir)
            if pp_rec["has_plan"]:
                verdict_doc["plot_plan_reconciliation"] = pp_rec
                if pp_rec["warnings"]:
                    verdict_doc.setdefault("closeout_warnings", []).extend(pp_rec["warnings"])
            t2_chk = check_table2_stress_completeness(cdir)
            if t2_chk.get("checked"):
                verdict_doc["table2_stress_check"] = t2_chk
                if t2_chk.get("warnings"):
                    verdict_doc.setdefault("closeout_warnings", []).extend(t2_chk["warnings"])
            pk_chk = check_contour_curve_peak_consistency(cdir)
            if pk_chk.get("checked"):
                verdict_doc["contour_curve_peak_check"] = pk_chk
                if pk_chk.get("warnings"):
                    verdict_doc.setdefault("closeout_warnings", []).extend(pk_chk["warnings"])
        from .rsi_live_hook import evaluate_auditor_verdict, record_live_failure_to_cluster_ledger
        from itasca_geolab.closeout.assertions import check_error_tiers_and_2x_redline
        # D6a: Enforce auditor_verdict.json presence on full-pipeline v2 cases (or when explicitly required),
        # while remaining backward-compatible with pre-v2 legacy formal backfills (V01-V04) and minimal unit fixtures.
        _is_legacy_formal = bool(_PROTECTED_CASE_PREFIX_RE.match((case_id or "").strip()))
        _has_v2_plot_exec = (cdir / "outputs" / "plot_execution_receipt.json").is_file()
        _req_aud = (
            bool(require_auditor_verdict)
            if require_auditor_verdict is not None
            else (mode == "full" and not _is_legacy_formal and _has_v2_plot_exec)
        )
        aud_chk = evaluate_auditor_verdict(cdir, require_present=(_req_aud and bool(verdict_doc.get("accepted"))))
        if aud_chk.get("checked") or aud_chk.get("present"):
            verdict_doc["auditor_verdict_check"] = aud_chk
            verdict_doc["effective_auditor_verdict"] = aud_chk.get("effective_verdict")
            if aud_chk.get("paper_discrepancy_certified"):
                verdict_doc["paper_discrepancy_certified"] = True
            if aud_chk.get("vetoed"):
                verdict_doc["accepted"] = False
                verdict_doc.setdefault("closeout_warnings", []).extend(aud_chk["reasons"])
        # D6b: Mechanically enforce 4-tier error thresholds and >2x formula-forensic redline
        _aud_raw = None
        _aud_p = cdir / "evidence" / "auditor_verdict.json"
        if _aud_p.is_file():
            try:
                _aud_raw = json.loads(_aud_p.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError):
                _aud_raw = None
        err_chk = check_error_tiers_and_2x_redline(
            summary_data,
            product=str(summary_data.get("product") or product or ""),
            auditor_doc=_aud_raw,
        )
        if err_chk.get("checked"):
            verdict_doc["error_tier_check"] = err_chk
            if err_chk.get("vetoed"):
                verdict_doc["accepted"] = False
                verdict_doc.setdefault("closeout_warnings", []).extend(err_chk.get("reasons") or [])
        from itasca_geolab.closeout.audit_gallery_gate import evaluate_audit_gallery_closeout
        gal_chk = evaluate_audit_gallery_closeout(cdir, require_present=bool(require_audit_gallery), expected_case_id=case_id)
        if gal_chk.get("checked"):
            verdict_doc["audit_gallery_check"] = gal_chk
            if gal_chk.get("vetoed"):
                verdict_doc["accepted"] = False
                verdict_doc.setdefault("closeout_warnings", []).extend(gal_chk.get("violations") or [])
        from itasca_geolab.closeout.conditional_gates import run_conditional_physics_and_gradient_gates
        cond_chk = run_conditional_physics_and_gradient_gates(cdir, summary_data)
        if cond_chk.get("checked"):
            verdict_doc["conditional_physics_gates"] = cond_chk
            if cond_chk.get("vetoed"):
                verdict_doc["accepted"] = False
                verdict_doc.setdefault("closeout_warnings", []).extend(cond_chk.get("blockers") or [])
        verdict = "PASS" if verdict_doc.get("accepted") else "FAIL"
        _soft_warns = list(verdict_doc.get("closeout_warnings") or [])
        if verdict == "FAIL" or _soft_warns:
            try:
                _rt = Path(__file__).resolve().parents[2] / "runtime" / "v2-supervisor"
                record_live_failure_to_cluster_ledger(
                    _rt,
                    job_id=str(trace_id or ""),
                    case_id=str(case_id),
                    product=str(verdict_doc.get("product") or "geolab_v2"),
                    error_text="; ".join(_soft_warns) if _soft_warns else f"closeout_verdict={verdict}",
                    source="closeout_soft_failure",
                )
            except Exception:
                pass
    except Exception as exc:
        closeout_exc = exc
        verdict = "FAIL"
        verdict_doc = {"accepted": False, "mode": mode, "case_dir": str(cdir), "error": str(exc)}

    manifest_p = cdir / "outputs" / "v2_manifest.json"
    manifest_product = ""
    manifest_trace_id = ""
    if manifest_p.is_file():
        try:
            _mruns = json.loads(manifest_p.read_text(encoding="utf-8")).get("runs", [])
            for _item in reversed(_mruns):
                if isinstance(_item, dict):
                    if not manifest_product and _item.get("product"):
                        manifest_product = str(_item["product"]).strip()
                    if not manifest_trace_id and _item.get("trace_id"):
                        manifest_trace_id = str(_item["trace_id"]).strip()
                    if manifest_product and manifest_trace_id:
                        break
        except Exception as exc:
            manifest_product = ""
            verdict_doc.setdefault("closeout_warnings", []).append(f"corrupt_closeout_metadata:v2_manifest.json:{exc}")
    co_p = cdir / "evidence" / "autoloop-closeout.json"
    co_existing: dict[str, Any] = {}
    if co_p.is_file():
        try:
            loaded_co = json.loads(co_p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(loaded_co, dict):
                co_existing = loaded_co
        except Exception as exc:
            co_existing = {}
            verdict_doc.setdefault("closeout_warnings", []).append(f"corrupt_closeout_metadata:autoloop-closeout.json:{exc}")
    pe_p = cdir / "outputs" / "paper_extraction.json"
    pe_data: dict[str, Any] = {}
    if pe_p.is_file():
        try:
            loaded_pe = json.loads(pe_p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(loaded_pe, dict):
                pe_data = loaded_pe
        except Exception as exc:
            pe_data = {}
            verdict_doc.setdefault("closeout_warnings", []).append(f"corrupt_closeout_metadata:paper_extraction.json:{exc}")

    co_trace_id = str(co_existing.get("closeout_trace_id") or "").strip()
    deterministic_trace = f"trc-case-{hashlib.sha256(case_id.encode('utf-8')).hexdigest()[:12]}"
    resolved_product = str(summary_data.get("product") or summary_data.get("engine") or manifest_product or product)
    resolved_trace_id = (trace_id or "").strip() or manifest_trace_id or co_trace_id or deterministic_trace
    resolved_paper_id = str(
        summary_data.get("paper_id") or pe_data.get("paper_id") or co_existing.get("paper_id") or ""
    ).strip() or None
    eff_db = db_path if db_path is not None else DEFAULT_WORKFLOW_DB_PATH
    is_formal_protected = bool(_PROTECTED_CASE_PREFIX_RE.match((case_id or "").strip())) or (cdir / ".case_lock").exists()

    if write_back or not is_formal_protected:
        try:
            backfill_case_lineage_events(cdir, db_path=eff_db, trace_ids=[resolved_trace_id], canonical_only=True)
        except Exception:
            pass
    events = read_case_lineage_events(cdir, db_path=eff_db, trace_ids=[resolved_trace_id])
    used_ids = extract_intake_used_ids(events)

    wb_extra: dict[str, Any] = {}
    if parity_bricks_root is not None:
        wb_extra["parity_bricks_root"] = parity_bricks_root
    if fts_db_path is not None:
        wb_extra["fts_db_path"] = fts_db_path
    if db_path is not None:
        wb_extra["db_path"] = db_path
    receipts = emit_closeout_writeback(
        CloseoutInput(
            case_id=case_id,
            case_dir=str(cdir),
            product=resolved_product,
            version=str(summary_data.get("version") or "9.00.184"),
            write_back=bool(write_back),
        ),
        verdict=verdict,
        summary_text=f"v2 closeout verified for {case_id} ({resolved_trace_id}): {json.dumps(summary_data, ensure_ascii=False)[:600]}",
        assertions=verdict_doc,
        **wb_extra,
    )

    def _expand_receipt_ids(rcpts: list[Any]) -> list[str]:
        ids: set[str] = set()
        for r in rcpts:
            if "SKIP" in r.status or "ERROR" in r.status:
                continue
            r_ids = getattr(r, "record_ids", None)
            if isinstance(r_ids, list) and r_ids:
                for item in r_ids:
                    s = str(item).strip()
                    if s:
                        ids.add(s)
            elif getattr(r, "record_id", None):
                for part in str(r.record_id).split(","):
                    s = part.strip()
                    if s:
                        ids.add(s)
        return sorted(ids)

    pkg: dict[str, Any] | None = None
    if cdir.is_dir() and (write_back or not is_formal_protected):
        derived_ids = _expand_receipt_ids(receipts)
        if write_back:
            ef = collect_env_fingerprint(solver_product=resolved_product)
            pkg = package_case_research_object(
                cdir,
                verdict=verdict,
                env_fingerprint=ef,
                paper_id=resolved_paper_id,
                used_assets=used_ids,
                derived_assets=derived_ids,
            )
            if pkg.get("ok"):
                for r in receipts:
                    if r.module_id == "M7" and r.substore == "postprocess_ro_crate":
                        r.status = "PACKAGED_RO_CRATE"
                        r.record_id = f"ROCRATE-{cdir.name}"
                        r.record_ids = [f"ROCRATE-{cdir.name}"]
                        r.record_path = pkg.get("ro_crate_path")
                        r.tier = "SILVER"
                        r.sha256 = pkg.get("ro_crate_sha256") or pkg.get("metrics_lock_sha256")
                        r.skip_reason = None
                derived_ids = _expand_receipt_ids(receipts)
        emit_lineage_event(
            event_type="CLOSEOUT_CONSOLIDATED",
            payload={
                "verdict": verdict,
                "write_back": bool(write_back),
                "used_assets": used_ids,
                "derived_assets": derived_ids,
                "ro_crate_sha256": (pkg or {}).get("ro_crate_sha256"),
            },
            trace_id=resolved_trace_id,
            case_id=case_id,
            case_dir=cdir,
            db_path=eff_db,
            event_id=f"closeout:{case_id}:{resolved_trace_id}",
        )
        if write_back or co_p.is_file():
            _update_closeout_receipt_file(
                co_p,
                receipts_dicts=[r.to_dict() if hasattr(r, 'to_dict') else dict(r.__dict__) for r in receipts],
                pkg=pkg,
                resolved_trace_id=resolved_trace_id,
                write_back=bool(write_back),
            )

    rsi_cycle: dict[str, Any] | None = None
    if write_back:
        from .rsi_promoter import _is_test_token, run_cycle as _run_rsi_cycle
        if not _is_test_token(case_id):
            try:
                rsi_cycle = _run_rsi_cycle(
                    closeout_case_id=case_id,
                    closeout_verdict=verdict,
                    closeout_trace_id=resolved_trace_id,
                    db_path=eff_db,
                    cases_root=cases_root or DEFAULT_CASES_ROOT,
                    parity_bricks_root=parity_bricks_root or DEFAULT_PARITY_BRICKS_ROOT,
                )
            except Exception as _rce:
                rsi_cycle = {"error": f"{type(_rce).__name__}: {_rce}"}
    fed_into_items: list[str] = []
    for r in receipts:
        if "SKIP" in r.status or "ERROR" in r.status:
            continue
        r_ids = getattr(r, "record_ids", None)
        if isinstance(r_ids, list) and r_ids:
            for item in r_ids:
                fed_into_items.append(f"{r.substore}:{item}")
        elif getattr(r, "record_id", None):
            fed_into_items.append(f"{r.substore}:{r.record_id}")
    lineage_receipt = {
        "trace_id": resolved_trace_id,
        "write_back": bool(write_back),
        "used_assets": used_ids,
        "fed_into": fed_into_items,
        "skipped": [r.substore for r in receipts if "SKIP" in r.status],
        **({"rsi_cycle": rsi_cycle} if rsi_cycle is not None else {}),
    }
    if closeout_exc is not None:
        return {
            "accepted": False,
            "trace_id": resolved_trace_id,
            "case_id": case_id,
            "case_dir": str(cdir),
            "error": str(closeout_exc),
            **({"closeout_warnings": verdict_doc["closeout_warnings"]} if "closeout_warnings" in verdict_doc else {}),
            "writeback_receipts": [r.to_dict() if hasattr(r, 'to_dict') else dict(r.__dict__) for r in receipts],
            "lineage_receipt": lineage_receipt,
        }

    roadmap_refresh: dict[str, Any] | None = None
    if pe_p.is_file() and pe_data and (write_back or not is_formal_protected):
        eff_rm_root = roadmap_root or DEFAULT_ROADMAPS_ROOT
        rm_dir = eff_rm_root / case_id
        from itasca_geolab.core.io_guards import is_pytest_live_target_blocked
        if is_pytest_live_target_blocked(rm_dir, protected_roots=(DEFAULT_ROADMAPS_ROOT,)):
            roadmap_refresh = {"ok": False, "skipped_pytest_isolation": True}
        else:
            try:
                from itasca_geolab.plot.roadmap_ir import build_ir_from_paper_extraction
                from itasca_geolab.plot.roadmap_render import render_roadmap
                rm_ir = build_ir_from_paper_extraction(pe_data, case_id)
                rm_res = render_roadmap(rm_ir, rm_dir)
                roadmap_refresh = {
                    "ok": bool(rm_res.get("ok", True)),
                    "png_path": str(rm_dir / str(rm_res.get("png") or "")),
                    "svg_path": str(rm_dir / str(rm_res.get("svg") or "")),
                    "ir_hash": rm_res.get("ir_hash"),
                }
            except Exception as _rme:
                roadmap_refresh = {"ok": False, "error": f"{type(_rme).__name__}: {_rme}"}

    pngs = sorted((cdir / "outputs" / "plots").glob("*.png")) if (cdir / "outputs" / "plots").is_dir() else []
    png_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in pngs}
    return {
        "accepted": bool(verdict_doc.get("accepted", True)),
        "trace_id": resolved_trace_id,
        "case_id": case_id,
        "case_dir": str(cdir),
        "closeout": verdict_doc,
        **({"plot_plan_reconciliation": verdict_doc["plot_plan_reconciliation"]} if "plot_plan_reconciliation" in verdict_doc else {}),
        **({"audit_gallery_check": verdict_doc["audit_gallery_check"]} if "audit_gallery_check" in verdict_doc else {}),
        **({"conditional_physics_gates": verdict_doc["conditional_physics_gates"]} if "conditional_physics_gates" in verdict_doc else {}),
        **({"closeout_warnings": verdict_doc["closeout_warnings"]} if "closeout_warnings" in verdict_doc else {}),
        "png_sha256": png_hashes,
        "writeback_receipts": [r.to_dict() if hasattr(r, 'to_dict') else dict(r.__dict__) for r in receipts],
        "lineage_receipt": lineage_receipt,
        **({"roadmap_refresh": roadmap_refresh} if roadmap_refresh is not None else {}),
        **({"ro_crate": pkg} if pkg else {}),
    }
