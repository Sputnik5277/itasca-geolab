"""Figure specification facade, command builder & engine script compiler (sliced <= 500 L)."""
from __future__ import annotations

import json
import math
import os
import re
import struct
import tempfile
from pathlib import Path
from typing import Any

from .figure_styles import *  # noqa: F401, F403
from .figure_styles import (  # noqa: F401
    _BAD,
    _BAD_PATH,
    _CHART_ARRANGEMENTS,
    _KNOWN_UNVERIFIED,
    _LEGEND_PLACEMENTS,
    _LINE_STYLES,
    _MULTI_CURVE_LAYOUTS,
    _PANEL_VIEW_PRESETS,
    _SAFE_COLOR,
    _SAFE_ID,
    _SENT,
    _check_product,
    _fail,
    _inside,
    _own_product,
    _protected_dirs,
    _style,
    _uf_call,
    _uf_var,
    _unverified_products,
)
from .figure_slots import *  # noqa: F401, F403
from .figure_slots import (  # noqa: F401
    _check_slots,
    _check_tab_path,
    _clean_color,
    _clean_id,
    _clean_text,
    _clean_vec,
    _clean_view,
    _expand_group_color_labels,
)
from .figure_presets import *  # noqa: F401, F403
from .figure_presets import (  # noqa: F401
    _auto_chart_rects,
    _auto_y_range_from_series,
    _ensure_tab_starts_at_origin,
    _expand_3cloud,
    _expand_multi_curve,
    _expand_preset,
)
from .panel_grid import (  # noqa: F401
    _crop_nonwhite,
    render_panel_grid,
)

def _check_source(model_source: dict[str, Any]) -> tuple[str, Path | None]:
    if not isinstance(model_source, dict) or model_source.get("kind") not in {"current", "sav"}:
        raise FigureError("invalid_model_source", "model_source.kind must be 'current' or 'sav'.")
    if model_source["kind"] == "current":
        # The engine exposes no query for "which file is the loaded model from" (see revision-2/evidence/01),
        # and neither this server's cwd nor the engine's cwd says anything about it. Unprovable -> refuse.
        raise FigureError("current_source_unverified",
                          "The live model's origin cannot be verified (the engine cannot report which file or project "
                          "it was loaded from), so it cannot be shown to be outside the registered official cases. "
                          "Save your model to an absolute .sav and use model_source.kind='sav'.",
                          {"verifiable": False})
    raw = str(model_source.get("path") or "")
    path = Path(raw)
    if not path.is_absolute() or path.suffix.lower() != ".sav" or _BAD_PATH.search(raw):
        raise FigureError("invalid_model_source", "model_source.path must be an absolute .sav path without quotes.")
    if not path.is_file() or not path.stat().st_size:
        raise FigureError("model_source_missing", f"Model file not found or empty: {raw}", {"path": raw})
    resolved = path.resolve()
    for root in _uf_call('_protected_dirs', _protected_dirs):
        if _inside(resolved, root):
            raise FigureError("protected_case_source",
                              "This model belongs to a registered official case; use its registered render entry.",
                              {"path": raw, "protected_dir": str(root)})
    return "sav", resolved


def _backup_dir() -> Path:
    raw = os.environ.get(_uf_var('BACKUP_DIR_ENV', BACKUP_DIR_ENV)) or _uf_var('DEFAULT_BACKUP_DIR', DEFAULT_BACKUP_DIR)
    d = Path(raw)
    if not d.is_absolute() or _BAD_PATH.search(raw) or not d.is_dir():
        raise FigureError("backup_dir_unavailable", "The controlled backup directory is missing; refusing to replace the model.",
                          {"backup_dir": raw})
    probe = d / (".probe-" + uuid.uuid4().hex)
    try:
        with open(probe, "xb"):
            pass
        probe.unlink()
    except OSError as exc:
        raise FigureError("backup_dir_unavailable", "The controlled backup directory is not writable.",
                          {"backup_dir": raw, "reason": str(exc)}) from None
    return d.resolve()


def _check_content(content: dict[str, Any], product: str = "pfc3d") -> tuple[list[dict[str, str]], str, dict | None]:
    items = (content or {}).get("items")
    if not isinstance(items, list) or not items:
        raise FigureError("invalid_content", "content.items must be a non-empty list.")
    clean: list[dict[str, str]] = []
    allowed = backend_verified_families(product)
    for item in items:
        family = (item or {}).get("family") if isinstance(item, dict) else None
        if family not in allowed:
            raise FigureError("invalid_content", f"Unsupported family {family!r}.", {"allowed": list(allowed)})
        color = item.get("color_by", "none")
        if color not in COLOR_BY[family]:
            raise FigureError("invalid_content", f"color_by {color!r} is not verified for {family}.",
                              {"allowed": sorted(COLOR_BY[family])})
        clean.append({"family": family, "color_by": color})
    title = str(content.get("title") or "")
    if _BAD.search(title) or len(title) > 120:
        raise FigureError("invalid_content", "title must be <=120 chars without quotes, backslashes, ';' or newlines.")
    view = content.get("view")
    if view is not None:
        try:
            raw_vals = list(view["eye"]) + list(view["center"])
            assert len(view["eye"]) == 3 and len(view["center"]) == 3
            assert not any(isinstance(v, bool) for v in raw_vals)
            eye, center = [float(v) for v in view["eye"]], [float(v) for v in view["center"]]
            assert all(math.isfinite(v) and abs(v) <= 1e9 for v in eye + center)
        except Exception:
            raise FigureError("invalid_content",
                              "content.view needs finite numeric 3-vectors 'eye' and 'center' (no NaN/Infinity, |v|<=1e9).") from None
        view = {"eye": eye, "center": center}
    return clean, title, view


def _check_output(output_path: str) -> Path:
    path = Path(output_path or "")
    if not path.is_absolute() or path.suffix.lower() != ".png" or _BAD_PATH.search(output_path):
        raise FigureError("invalid_output_path", "output_path must be an absolute .png path without quotes.")
    if not path.parent.is_dir():
        raise FigureError("invalid_output_path", f"Output directory does not exist: {path.parent}")
    if path.exists() or path.is_symlink():
        raise FigureError("output_exists", "Refusing to overwrite an existing file.", {"output_path": output_path})
    return path


def _check_size(size: list[int] | None, style: FigureStyle) -> tuple[int, int]:
    width, height = size if size else style.default_size
    ok = all(isinstance(v, int) and not isinstance(v, bool) for v in (width, height))
    if not ok or not (MIN_SIZE[0] <= width <= MAX_SIZE[0] and MIN_SIZE[1] <= height <= MAX_SIZE[1]):
        raise FigureError("invalid_size", f"size must be integers within {MIN_SIZE}..{MAX_SIZE}.")
    return width, height


def build_commands(style: FigureStyle, plot: str, items: list[dict[str, str]], title: str,
                   view: dict | None, out: str, size: tuple[int, int]) -> list[str]:
    """The only engine commands this entry ever issues (apart from the read-back)."""
    cmds = [
        f"plot create '{plot}'",
        f"plot '{plot}' clear",
        f"plot '{plot}' background '{style.background}'",
        f"plot '{plot}' legend active true placement {style.legend_placement}",
    ]
    # Captions go through the per-item legend title: a plot-level 'title text' does not
    # reach the exported bitmap (shipped recipes note the same).
    for index, item in enumerate(items, start=1):
        cmds.append(f"plot '{plot}' item create {item['family']}")
        if item["family"] == "wall" and style.wall_transparency:
            cmds.append(f"plot '{plot}' item modify {index} transparency {style.wall_transparency}")
        color = COLOR_BY[item["family"]][item["color_by"]]
        if color:
            cmds.append(f"plot '{plot}' item modify {index} {color}")
        caption = item["family"] if item["color_by"] == "none" else f"{item['family']} {item['color_by']}"
        if index == 1 and style.show_title and title:
            caption = title + " - " + caption
        cmds.append(f"plot '{plot}' item modify {index} legend title text "
                    f"'{caption}' family '{style.legend_family}' size {style.legend_size}")
    if view:
        cmds.append(f"plot '{plot}' view center ({','.join(map(str, view['center']))})")
        cmds.append(f"plot '{plot}' view eye ({','.join(map(str, view['eye']))})")
    else:
        cmds.append(f"plot '{plot}' view reset")
    cmds.append(f"plot '{plot}' export bitmap filename '{out}' size {size[0]} {size[1]}")
    return cmds






























def _slot_3d_cmds(plot: str, slot: dict[str, Any], style: FigureStyle) -> list[str]:
    parts = [f"plot '{plot}' item create {slot['kind']} active on"]
    if slot["translate"] is not None:
        tx, ty, tz = slot["translate"]
        parts.append(f"map axis xyz rotate (0,0,0) translate ({tx},{ty},{tz}) scale (1,1,1)")
    color_frag = LEGO_3D_COLOR_BY[slot["kind"]][slot["color_by"]]
    if color_frag:
        if slot.get("color_min") is not None:
            color_frag = color_frag.replace("minimum automatic", f"minimum {float(slot['color_min']):.6g}")
        if slot.get("color_max") is not None:
            color_frag = color_frag.replace("maximum automatic", f"maximum {float(slot['color_max']):.6g}")
        parts.append(color_frag)
        if slot.get("group_colors"):
            parts.append("colors global off clear")
            for label, col in _expand_group_color_labels(slot["group_colors"]):
                parts.append(f'label "{label}" active on color \'{col}\'')
    if slot["transparency"]:
        parts.append(f"transparency {slot['transparency']}")
    if slot["legend_active"]:
        leg = ["legend active on"]
        if slot["legend_title"]:
            leg.append(
                f"title active true text \"{slot['legend_title']}\" "
                f"size {style.legend_size} family '{style.legend_family}' style bold color 'black'"
            )
        if slot["color_by"] in ("displacement", "velocity", "force"):
            scale_sz = max(14, style.legend_size - 4)
            leg.append(
                f"scaled labels active true size {scale_sz} family 'Arial' style normal color 'black' format 0 precision 2"
            )
        parts.extend(leg)
    else:
        parts.append("legend active off")
    return [" ".join(parts)]


def _slot_fracture_cmds(plot: str, slot: dict[str, Any], style: FigureStyle) -> list[str]:
    parts = [
        f"plot '{plot}' item create fracture active on",
        "shape fracture shrink-factor target 0.05 value 1 fill on outline active on width 1 color 'black'",
    ]
    if slot["translate"] is not None:
        tx, ty, tz = slot["translate"]
        parts.append(f"map axis xyz rotate (0,0,0) translate ({tx},{ty},{tz}) scale (1,1,1)")
    if slot["color_by"] == "group":
        parts.append('color-by text-attribute "group" Any color-options named maximum-names 1000000 name-controls true colors global off clear')
        for label, col in _expand_group_color_labels(slot["group_colors"]):
            parts.append(f'label "{label}" active on color \'{col}\'')
    elif slot["color_by"] == "dip":
        parts.append('color-by numeric-attribute "dip"')
    elif slot["color_by"] in ("age", "age_norm"):
        ramp_kw = str(slot.get("ramp") or "blue-cyan-white-yellow-red")
        parts.append(
            f'color-by numeric-property "{slot["color_by"]}" '
            f"color-options scaled ramp {ramp_kw} minimum automatic maximum automatic"
        )
    if slot["transparency"]:
        parts.append(f"transparency {slot['transparency']}")
    if slot["legend_active"]:
        leg = ["legend active on"]
        if slot["legend_title"]:
            leg.append(
                f"title active true text \"{slot['legend_title']}\" "
                f"size {style.legend_size} family '{style.legend_family}' style bold color 'black'"
            )
        if slot["color_by"] in ("age", "age_norm", "dip"):
            scale_sz = max(14, style.legend_size - 4)
            leg.append(
                f"scaled labels active true size {scale_sz} family 'Arial' style normal color 'black' format 0 precision 3"
            )
        parts.extend(leg)
    else:
        parts.append("legend active off")
    return [" ".join(parts)]


def _slot_chart_table_cmds(plot: str, slot: dict[str, Any]) -> list[str]:
    parts = [f"plot '{plot}' item create chart-table active on"]
    for s in slot["series"]:
        parts.append(
            f"table '{s['table']}' name \"{s['name']}\" style line "
            f"style-line width {s['width']} style {s['style']} color '{s['color']}' "
            f"alias \"{s['alias']}\""
        )
    if slot["x_range"] is not None:
        parts.append(f"axis-x log off minimum {slot['x_range'][0]} maximum {slot['x_range'][1]} inside on label \"{slot['x_label']}\"")
    else:
        parts.append(f"axis-x log off minimum auto maximum auto inside on label \"{slot['x_label']}\"")
    if slot["y_range"] is not None:
        parts.append(f"axis-y log off minimum {slot['y_range'][0]} maximum {slot['y_range'][1]} inside on label \"{slot['y_label']}\"")
    else:
        parts.append(f"axis-y log off minimum auto maximum auto inside on label \"{slot['y_label']}\"")
    if slot["title"]:
        parts.append(f"title active true text \"{slot['title']}\" size 8 family 'Arial' style bold")
    parts.append("labels active true size 9 family 'Microsoft YaHei' style bold")
    parts.append("marks active true size 9 family 'Arial' style normal")
    px, py = slot["position"]
    sw, sh = slot["size"]
    grid_kw = "on" if slot["grid"] else "off"
    parts.append(f"chart width 2 box off color 'black' position {px:g} {py:g} size {sw:g} {sh:g} grid active {grid_kw}")
    parts.append("transparency 0")
    parts.append(f"legend active {'on' if slot['legend_active'] else 'off'}")
    return [" ".join(parts)]


def build_lego_commands(
    style: FigureStyle,
    plot: str,
    spec: dict[str, Any],
    out: str,
    size: tuple[int, int],
    *,
    project_path: str | None = None,
) -> list[str]:
    """Compile validated declarative Lego slots into verified PFC3D/FLAC3D plot commands."""
    cmds: list[str] = []
    seen_tables: set[str] = set()
    for slot in spec["slots"]:
        if slot["kind"] == "chart_table":
            for s in slot["series"]:
                if s["table"] not in seen_tables:
                    seen_tables.add(s["table"])
                    cmds.append(f"table '{s['table']}' delete")
                    cmds.append(f"table '{s['table']}' import '{s['tab_path']}'")
                    if s.get("x_scale") not in (None, 1, 1.0):
                        cmds.append(f"table '{s['table']}' scale-x {float(s['x_scale']):g}")
                    eff_y = float(s.get("y_scale") or 1.0) * float(s.get("y_sign") or 1.0)
                    if eff_y != 1.0:
                        cmds.append(f"table '{s['table']}' scale-y {eff_y:g}")

    leg_w = max(25, min(50, int(spec.get("legend_width", 25))))
    leg_h = max(20, min(80, int(spec.get("legend_height", 45))))
    leg_place = spec.get("legend_placement") or style.legend_placement
    legend_cmd = (
        f"plot '{plot}' legend active true placement {leg_place} size {leg_w},{leg_h} "
        "copyright size 12 color 'gray' step active false time-real active false "
        "time-model active false title-customer active false view-info active false"
        if spec["plot_legend"]
        else f"plot '{plot}' legend active false"
    )
    cmds.extend([
        f"plot create '{plot}'",
        f"plot '{plot}' current",
        f"plot '{plot}' clear",
        f"plot '{plot}' active on",
        f"plot '{plot}' background '{spec['background']}'",
        f"plot '{plot}' outline active on width 2 color 'black'",
        legend_cmd,
        "plot '{0}' title active false".format(plot),
        "plot '{0}' title-job active false".format(plot),
    ])

    view = spec.get("view")
    if view:
        c = ",".join(map(str, view["center"]))
        e = ",".join(map(str, view["eye"]))
        cmds.append(
            f"plot '{plot}' view projection {view['projection']} magnification {view['magnification']} "
            f"center ({c}) eye ({e}) roll {view['roll']} clip-front -10000000000 clip-back 10000000000"
        )
    else:
        cmds.append(f"plot '{plot}' view reset")

    for slot in spec["slots"]:
        kind = slot["kind"]
        if kind == "fracture":
            cmds.extend(_slot_fracture_cmds(plot, slot, style))
        elif kind == "chart_table":
            cmds.extend(_slot_chart_table_cmds(plot, slot))
        else:
            cmds.extend(_slot_3d_cmds(plot, slot, style))

    if project_path:
        cmds.append(f"project save '{project_path}'")
    cmds.append(f"plot '{plot}' export bitmap filename '{out}' size {size[0]} {size[1]}")
    return cmds




FINGERPRINT_SCOPE_PFC3D = {
    "hashed_full_precision": ["ball: id, pos, radius, vel, force_contact", "wall: id, pos, vel, force_contact"],
    "count_only": ["clump", "contact"],
    "scalar": ["cycle"],
    "not_covered": ["ball spin/force_app/props", "wall facets/vertices", "clump geometry",
                    "contact force values", "everything that is not ball/wall/clump/contact"],
}
FINGERPRINT_SCOPE_FLAC3D = {
    "hashed_full_precision": ["zone: id, pos, stress (6 components)",
                              "gridpoint: id, pos, vel, disp"],
    "count_only": ["structure"],
    "scalar": ["cycle"],
    "not_covered": ["zone state variables/properties/models", "gridpoint fixity/force", "structure geometry",
                    "everything that is not zone/gridpoint/structure"],
}
FINGERPRINT_SCOPE = FINGERPRINT_SCOPE_PFC3D  # backward-compatible name
FINGERPRINT_SCOPES = {"pfc3d": FINGERPRINT_SCOPE_PFC3D, "flac3d": FINGERPRINT_SCOPE_FLAC3D}
ENGINE_SCRIPT = Path(__file__).resolve().parent.parent / "user_figure_engine_script.py"


def build_engine_code(source_kind: str, sav: Path | None, plot: str, families: list[str],
                      commands: list[str], backup: Path | None = None, product: str = "pfc3d",
                      delete_plot: bool = True, color_max_percentile: float | None = None) -> str:
    """Header (data only, built with repr) + the engine script text. For a .sav the script takes a fingerprint,
    backs the live model up (aborting if that fails), restores, draws, and verifies any rollback by read-back."""
    header = (f"SRC = {source_kind!r}\nSAV = {(sav.as_posix() if sav else '')!r}\n"
              f"BAK = {(backup.as_posix() if backup else '')!r}\n"
              f"PLOT = {plot!r}\nFAMILIES = {families!r}\nCMDS = {commands!r}\nPRODUCT = {product!r}\n"
              f"DELETE_PLOT = {bool(delete_plot)!r}\n")
    if color_max_percentile is not None:
        header += f"COLOR_MAX_PERCENTILE = {float(color_max_percentile)!r}\n"
    return header + ENGINE_SCRIPT.read_text(encoding="utf-8")


def png_info(path: Path) -> dict[str, Any]:
    """Decode-level check using only the standard library: signature, IHDR, IDAT, IEND, CRCs."""
    import zlib
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise FigureError("output_not_png", "Exported file is not a PNG.", {"path": str(path)})
    pos, width, height, idat, end = 8, 0, 0, bytearray(), False
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        tail = data[pos + 8 + length:pos + 12 + length]
        if len(body) != length or len(tail) != 4:
            raise FigureError("output_corrupt", "PNG is truncated.", {"path": str(path)})
        crc = struct.unpack(">I", tail)[0]
        if zlib.crc32(kind + body) & 0xFFFFFFFF != crc:
            raise FigureError("output_corrupt", f"PNG chunk {kind!r} CRC mismatch.", {"path": str(path)})
        if kind == b"IHDR":
            width, height = struct.unpack(">II", body[:8])
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            end = True
            break
        pos += 12 + length
    if not (width and height and idat and end):
        raise FigureError("output_corrupt", "PNG is truncated.", {"path": str(path)})
    zlib.decompress(bytes(idat))
    return {"width": width, "height": height, "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}


