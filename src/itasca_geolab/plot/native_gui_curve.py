"""Pure native PFC3D 9.0 GUI chart-table standalone curve exporter (zero Matplotlib basic curves)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

HIGH_SAT_COLORS = ("black", "blue", "green", "red", "darkorange", "magenta")
_PFC9_LINE_STYLES = {
    "solid": "solid",
    "dash": "dash",
    "dashed": "dash",
    "--": "dash",
    "dot": "dot",
    "dotted": "dot",
    ":": "dot",
    "dashdot": "dashdot",
    "-.": "dashdot",
}


def normalize_pfc9_line_style(style: str) -> str:
    """Map common Matplotlib/CSS line styles to valid PFC3D 9.0 chart-table keywords."""
    return _PFC9_LINE_STYLES.get(str(style).strip().lower(), "solid")


def split_cyclic_stages(
    points: Sequence[tuple[float, float]],
    stage_peaks: Sequence[float],
    *,
    unload_floor: float = 5.05,
    peak_tol: float = 0.05,
) -> list[list[tuple[float, float]]]:
    """Split a continuous multilevel cyclic (strain, stress) series at exact peak->unload valleys."""
    pts = list(points)
    if not pts:
        return []
    splits = [0]
    cur = 0
    n = len(pts)
    for tgt in stage_peaks:
        while cur < n and pts[cur][1] < (float(tgt) - peak_tol):
            cur += 1
        if cur >= n:
            break
        while cur < n and pts[cur][1] > unload_floor:
            cur += 1
        if cur >= n:
            break
        while cur + 1 < n and pts[cur + 1][1] <= pts[cur][1]:
            cur += 1
        if cur > splits[-1]:
            splits.append(cur)
    if splits[-1] < n - 1:
        splits.append(n - 1)
    return [pts[splits[i] : splits[i + 1] + 1] for i in range(len(splits) - 1)]


def _is_official_itasca_table_lines(lines: Sequence[str]) -> bool:
    """Return True if lines match official PFC3D 9.0 `table export` format: `<name> <label>\n<N> 0.0\n...`."""
    if len(lines) < 3:
        return False
    p2 = lines[1].strip().split()
    if len(p2) != 2:
        return False
    try:
        n_pts = int(p2[0])
        float(p2[1])
    except ValueError:
        return False
    return n_pts > 0 and n_pts == (len(lines) - 2)


def _parse_tab_points(path: Path) -> list[tuple[float, float]]:
    if not path.is_file():
        return []
    raw_lines = [ln for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    start_idx = 2 if _is_official_itasca_table_lines(raw_lines) else 0
    pts: list[tuple[float, float]] = []
    for ln in raw_lines[start_idx:]:
        s = ln.strip()
        if not s or s.startswith(("#", ";", "Table", "History", "---")):
            continue
        parts = s.split()
        if len(parts) >= 2:
            try:
                pts.append((float(parts[0]), float(parts[1])))
            except ValueError:
                pass
    return pts


def write_itasca_table_file(
    out_path: str | Path,
    points: Sequence[tuple[float, float]],
    *,
    table_name: str = "curve",
) -> Path:
    """Write a table file in the verified official PFC3D 9.0 `table import` format."""
    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    safe_name = str(table_name).replace(" ", "_") or "curve"
    with out_p.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"{safe_name} {safe_name}\n")
        fh.write(f"{len(points)} 0.0\n")
        for x, y in points:
            fh.write(f" {float(x):.6e}  {float(y):.6e}\n")
    return out_p


def _scan_tab_max(path: Path) -> tuple[float, float]:
    pts = _parse_tab_points(path)
    if not pts:
        return 0.0, 0.0
    return max(p[0] for p in pts), max(p[1] for p in pts)


def build_native_gui_curve_commands(
    *,
    plot_name: str,
    series: Sequence[dict[str, Any]],
    x_label: str,
    y_label: str,
    title: str,
    out_png: str | Path,
    size: tuple[int, int] = (2400, 1600),
    x_max: float | None = None,
    y_min: float = 0.0,
    y_max: float | None = None,
    show_legend: bool = True,
    legend_size: tuple[int, int] = (26, 42),
) -> list[str]:
    """Generate REA-151-compliant native PFC3D 9.0 chart-table commands for standalone high-res curve plots."""
    if not series:
        raise ValueError("series must contain at least one table curve")
    use_right_legend = bool(show_legend) and len(series) > 1
    leg_w = max(25, min(50, int(legend_size[0])))
    leg_h = max(20, min(80, int(legend_size[1])))
    legend_cmd = (
        f"plot '{plot_name}' legend active true placement right size {leg_w},{leg_h} "
        "copyright size 8 color 'white' step active false time-real active false "
        "time-model active false title-customer active false view-info active false"
        if use_right_legend
        else f"plot '{plot_name}' legend active false"
    )
    cmds: list[str] = [
        f"plot create '{plot_name}'",
        f"plot '{plot_name}' clear",
        f"plot '{plot_name}' active on",
        f"plot '{plot_name}' background 'white'",
        f"plot '{plot_name}' outline active off",
        f"plot '{plot_name}' title active false",
        f"plot '{plot_name}' title-job active false",
        legend_cmd,
    ]
    calc_ymax = 0.0
    curve_parts: list[str] = []
    for idx, s in enumerate(series):
        tname = str(s["table"])
        tpath = Path(s["tab_path"])
        _, ym = _scan_tab_max(tpath)
        calc_ymax = max(calc_ymax, ym)
        cmds.append(f"table '{tname}' import '{tpath.as_posix()}'")
        cname = str(s.get("name") or tname)
        col = str(s.get("color") or HIGH_SAT_COLORS[idx % len(HIGH_SAT_COLORS)])
        width = int(s.get("width", 4))
        style = normalize_pfc9_line_style(str(s.get("style", "solid")))
        curve_parts.append(
            f"table '{tname}' name \"{cname}\" style line style-line width {width} style {style} color '{col}' alias \"{cname}\""
        )

    eff_ymax = float(y_max) if y_max is not None else max(calc_ymax * 1.14, 1.0)
    xmax_tok = f"{float(x_max):.4f}" if x_max is not None else "auto"
    leg_tok = "on" if show_legend else "off"
    chart_cmd = (
        f"plot '{plot_name}' item create chart-table active on "
        + " ".join(curve_parts)
        + f" axis-x log off minimum 0.0 maximum {xmax_tok} inside on label \"{x_label}\""
        + f" axis-y log off minimum {y_min:.4f} maximum {eff_ymax:.4f} inside on label \"{y_label}\""
        + f" title active true text \"{title}\" size 15 family 'Arial' style bold"
        + " labels active true size 14 family 'Arial' style bold"
        + " marks active true size 12 family 'Arial' style normal"
        + f" chart width 2 box on color 'black' position 4 4 size 92 90 grid active on transparency 0 legend active {leg_tok}"
    )
    cmds.append(chart_cmd)
    out_p = Path(out_png)
    cmds.append(f"plot '{plot_name}' export bitmap filename '{out_p.as_posix()}' size {size[0]} {size[1]}")
    return cmds


def write_native_gui_curve_bundle(
    *,
    work_dir: str | Path,
    stem: str,
    plot_name: str,
    series: Sequence[dict[str, Any]],
    x_label: str,
    y_label: str,
    title: str,
    out_png: str | Path,
    size: tuple[int, int] = (2400, 1600),
    x_max: float | None = None,
    y_min: float = 0.0,
    y_max: float | None = None,
    show_legend: bool = True,
    legend_size: tuple[int, int] = (26, 42),
    normalize_tables: bool = True,
) -> tuple[Path, Path]:
    """Write a Session-1-ready (.p3dat + .py) bundle (pure stdlib inside PFC9, zero model reset inside Python)."""
    wdir = Path(work_dir)
    wdir.mkdir(parents=True, exist_ok=True)
    eff_series: list[dict[str, Any]] = []
    for idx, s in enumerate(series):
        item = dict(s)
        tpath = Path(item["tab_path"])
        if normalize_tables and tpath.is_file():
            raw_lines = [ln for ln in tpath.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            if not _is_official_itasca_table_lines(raw_lines):
                pts = _parse_tab_points(tpath)
                if pts:
                    norm_p = wdir / f"{stem}_s{idx}_pfc9.tab"
                    write_itasca_table_file(norm_p, pts, table_name=str(item["table"]))
                    item["tab_path"] = str(norm_p)
        eff_series.append(item)

    cmds = build_native_gui_curve_commands(
        plot_name=plot_name, series=eff_series, x_label=x_label, y_label=y_label,
        title=title, out_png=out_png, size=size, x_max=x_max, y_min=y_min, y_max=y_max,
        show_legend=show_legend, legend_size=legend_size,
    )
    py_p = wdir / f"{stem}_native_curve.py"
    dat_p = wdir / f"{stem}_native_curve.p3dat"
    err_p = wdir / f"{stem}_native_curve_err.log"
    py_lines = [
        "import traceback",
        "import itasca as it",
        "try:",
    ] + [f"    it.command({c!r})" for c in cmds] + [
        "except Exception:",
        f"    open({err_p.as_posix()!r}, 'w', encoding='utf-8').write(traceback.format_exc())",
        "finally:",
        "    it.command('program exit')",
    ]
    py_p.write_text("\n".join(py_lines) + "\n", encoding="utf-8", newline="\n")
    dat_p.write_text(
        "model new\n"
        f"program call '{py_p.as_posix()}'\n",
        encoding="utf-8", newline="\n",
    )
    return dat_p, py_p
