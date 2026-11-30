"""PFC render preset builders (pfc_3c_2curve, pfc_displacement_frameless, cracks, replay) <= 350L."""
from __future__ import annotations

from pathlib import Path


def build_pfc_preset_commands(
    preset_low: str,
    font: str,
    cleat_lbls: str,
    safe_title: str,
) -> tuple[list[str], list[str], str, tuple[int, int], bool]:
    """Return (cmds, pre_plot_py, post_plot_py, default_bitmap_size, add_axes) for PFC presets."""
    cmds: list[str] = []
    pre_plot_py: list[str] = []
    post_plot_py = ""
    default_size: tuple[int, int] = (2400, 1600)
    add_axes = True

    if preset_low in ("pfc_cracks_red_blue", "pfc_cracks_frameless"):
        frameless = preset_low == "pfc_cracks_frameless"
        if frameless:
            default_size = (1200, 1600)
            add_axes = False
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
        post_plot_py = (
            "try:\n"
            "    itasca.command(\"plot 'v2_pub' item create fracture active on "
            "shape fracture shrink-factor target 0.05 value 1 fill on outline active on width 1 color 'black' "
            "color-by text-attribute 'group' Any color-options named maximum-names 1000000 name-controls true "
            "colors global off clear label 'Default=tension' active on color 'red' label 'Default=shear' active on color 'blue' "
            "label 'Default=Tension_Crack' active on color 'red' label 'Default=Shear_Crack' active on color 'blue' "
            "label 'tension' active on color 'red' label 'shear' active on color 'blue' label 'Tension_Crack' active on color 'red' label 'Shear_Crack' active on color 'blue' "
            f"{cleat_lbls}"
            f"{frac_leg}\")\n"
            "except Exception as _frac_exc:\n"
            "    raise RuntimeError(f'pfc_cracks_red_blue fracture render failed: {_frac_exc}') from _frac_exc\n"
        )
    elif preset_low == "pfc_displacement_frameless":
        default_size = (1200, 1600)
        add_axes = False
        cmds.extend([
            "plot 'v2_pub' outline active off",
            "plot 'v2_pub' title active false",
            "plot 'v2_pub' legend active false",
        ])
        pre_plot_py.extend([
            "_u_vals = sorted(float(b.disp().mag()) for b in itasca.ball.list() if len(b.contacts()) > 0)",
            "if not _u_vals:",
            "    _u_vals = sorted(float(b.disp().mag()) for b in itasca.ball.list())",
            "_p98_u = _u_vals[min(len(_u_vals) - 1, int(0.98 * len(_u_vals)))] if _u_vals else 1.0",
            "_p98_u = max(float(_p98_u), 1e-12)",
        ])
        post_plot_py = (
            "itasca.command(f\"plot 'v2_pub' item create ball active on color-by vector-attribute 'displacement' quantity mag "
            "color-options scaled ramp rainbow minimum 0.0 maximum {_p98_u:.6g} legend active off\")\n"
        )
    elif preset_low == "pfc_3c_2curve":
        add_axes = False
        pre_plot_py.extend([
            "_balls = list(itasca.ball.list())",
            "_xs = [float(b.pos()[0]) for b in _balls] or [0.0]",
            "_ys = [float(b.pos()[1]) for b in _balls] or [0.0]",
            "_zs = [float(b.pos()[2]) for b in _balls] or [0.0]",
            "_cx = 0.5 * (min(_xs) + max(_xs)); _cy = 0.5 * (min(_ys) + max(_ys)); _cz = 0.5 * (min(_zs) + max(_zs))",
            "_dx = max(max(_xs) - min(_xs), 0.05); _dz = max(max(_zs) - min(_zs), 0.05)",
            "_z_off = round(1.35 * max(_dx, _dz), 6)",
            "_eye_y = _cy - 6.8 * max(_dx, _dz)",
            "_u_vals = sorted(float(b.disp().mag()) for b in _balls if len(b.contacts()) > 0) or sorted(float(b.disp().mag()) for b in _balls)",
            "_p98_u = max(float(_u_vals[min(len(_u_vals) - 1, int(0.98 * len(_u_vals)))]) if _u_vals else 1.0, 1e-12)",
            "_has_ex1 = any(abs(float(b.extra(1) or 0.0)) > 0.0 for b in _balls)",
        ])
        post_plot_py = (
            "itasca.command(\"plot 'v2_pub' legend active true placement left size 25,55 copyright size 12 color 'gray' step active false time-real active false time-model active false title-customer active false view-info active false\")\n"
            f"itasca.command(\"plot 'v2_pub' title active true text '{safe_title}' size 14 family '{font}' style bold color 'black'\")\n"
            "itasca.command(f\"plot 'v2_pub' view projection perspective magnification 1.0 center ({_cx + 0.72 * _dx:.6g},{_cy:.6g},{_cz:.6g}) eye ({_cx + 0.72 * _dx:.6g},{_eye_y:.6g},{_cz:.6g}) roll 0.0\")\n"
            f"itasca.command(f\"plot 'v2_pub' item create ball active on map axis xyz rotate (0,0,0) translate (0.0,0.0,{{_z_off:.6g}}) scale (1,1,1) color-by vector-attribute 'displacement' quantity mag color-options scaled ramp rainbow minimum 0.0 maximum {{_p98_u:.6g}} legend active on title active true text 'Displacement |u| (m)' size 36 family '{font}' style bold color 'black' scaled labels active true size 30 family '{font}' style normal color 'black' format 0 precision 4\")\n"
            "if _has_ex1:\n"
            f"    itasca.command(\"plot 'v2_pub' item create ball active on map axis xyz rotate (0,0,0) translate (0.0,0.0,0.0) scale (1,1,1) color-by numeric-attribute 'extra' 1 color-options scaled ramp rainbow minimum automatic maximum automatic legend active on title active true text 'Local Field (extra 1)' size 36 family '{font}' style bold color 'black'\")\n"
            "else:\n"
            "    itasca.command(\"plot 'v2_pub' item create ball active on map axis xyz rotate (0,0,0) translate (0.0,0.0,0.0) scale (1,1,1) color-by text-attribute 'group' Any color-options named maximum-names 1000000 name-controls true colors global off clear label 'None' active on color 'wheat' label 'Default=None' active on color 'wheat' transparency 84 legend active off\")\n"
            "try:\n"
            "    itasca.command(f\"plot 'v2_pub' item create fracture active on shape fracture shrink-factor target 0.05 value 1 fill on outline active on width 1 color 'black' map axis xyz rotate (0,0,0) translate (0.0,0.0,{-_z_off:.6g}) scale (1,1,1) "
            "color-by text-attribute 'group' Any color-options named maximum-names 1000000 name-controls true colors global off clear label 'Default=tension' active on color 'red' label 'tension' active on color 'red' label 'Default=shear' active on color 'blue' label 'shear' active on color 'blue' "
            f"{cleat_lbls}"
            f"legend active on title active true text 'Micro-Cracks (Red=Tension, Blue=Shear)' size 36 family '{font}' style bold color 'black'\")\n"
            "except Exception:\n"
            "    pass\n"
            "itasca.command(f\"plot 'v2_pub' item create ball active on map axis xyz rotate (0,0,0) translate (0.0,0.0,{-_z_off:.6g}) scale (1,1,1) color-by text-attribute 'group' Any color-options named maximum-names 1000000 name-controls true colors global off clear label 'None' active on color 'wheat' label 'Default=None' active on color 'wheat' transparency 88 legend active off\")\n"
            "_tabs = [str(t.id()) for t in itasca.table.list()]\n"
            "if _tabs:\n"
            "    _t_str = next((t for t in _tabs if 'STR' in t.upper()), _tabs[0])\n"
            f"    itasca.command(f\"plot 'v2_pub' item create chart-table active on table '{{_t_str}}' name 'Stress-Strain' style line style-line width 3 style solid color 'black' axis-x log off minimum auto maximum auto inside on label 'Strain' axis-y log off minimum 0.0 maximum auto inside on label 'Stress (MPa)' title active true text 'Stress-Strain Curve' size 11 family '{font}' style bold labels active true size 11 family '{font}' style bold marks active true size 10 family '{font}' style normal chart width 2 box off color 'black' position 52 51 size 46 44 grid active on legend active off\")\n"
            "    _t_crk = [t for t in _tabs if any(k in t.upper() for k in ('C_TOT', 'C_TEN', 'C_SHR', 'CRACK'))]\n"
            "    if _t_crk:\n"
            "        _c_clauses = ' '.join(f\"table '{tn}' name '{tn}' style line style-line width 2 style solid color '{col}'\" for tn, col in zip(_t_crk[:3], ('black', 'red', 'blue')))\n"
            f"        itasca.command(f\"plot 'v2_pub' item create chart-table active on {{_c_clauses}} axis-x log off minimum auto maximum auto inside on label 'Strain' axis-y log off minimum 0.0 maximum auto inside on label 'Cumulative Cracks' title active true text 'Micro-Crack Evolution' size 11 family '{font}' style bold labels active true size 11 family '{font}' style bold marks active true size 10 family '{font}' style normal chart width 2 box off color 'black' position 52 4 size 46 44 grid active on legend active off\")\n"
        )
    elif preset_low in ("rock_mode_b", "displacement", "pfc_displacement"):
        cmds.append(
            "plot 'v2_pub' item create ball active on color-by vector-attribute 'displacement' "
            f"legend active on title active true text 'Displacement |u| (m) [ISRM +Comp]' size 22 family '{font}' style bold color 'black' "
            f"scaled labels active true size 16 family '{font}' style normal color 'black' format 0 precision 4"
        )
        post_plot_py = (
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

    return cmds, pre_plot_py, post_plot_py, default_size, add_axes


def build_pfc_extract_replay_3c_2curve_code(
    extract_dir: str,
    png_str: str,
    *,
    prj_str: str | None = None,
    title: str = "Han2022 STD-01 3c+2curve",
    exp_peak_mpa: float | None = None,
) -> str:
    """Zero-recompute PFC9 GUI replay script for STD-01 3c+2curve from outputs/extract/<cond>/ (no model new/restore)."""
    ext_posix = Path(extract_dir).as_posix()
    png_posix = Path(png_str).as_posix()
    prj_posix = Path(prj_str).as_posix() if prj_str else ""
    safe_title = (title or "STD-01 3c+2curve").replace("'", "").replace('"', "")
    exp_val = "None" if exp_peak_mpa is None else f"{float(exp_peak_mpa):.6g}"

    return f"""import csv
from pathlib import Path
import numpy as np
import itasca as it

it.command("python-reset-state false")
EXT_DIR = Path({ext_posix!r})
PNG_PATH = Path({png_posix!r})
PRJ_PATH = {prj_posix!r}
EXP_PEAK = {exp_val}

npz = np.load(EXT_DIR / "balls_endstate.npz")
pos = npz["pos"]
rad = npz["radius"] if "radius" in npz.files else npz["rad"]
umag = npz["u_mag"]
coord = npz["coord"]

rr = np.hypot(pos[:, 0], pos[:, 2])
r_lim = float(np.percentile(rr[coord > 0], 99.5)) * 1.06 if np.any(coord > 0) else float(rr.max()) * 1.02
mask = (coord > 0) & (rr <= max(r_lim, 1e-6))
pos, rad, umag, coord_m = pos[mask], rad[mask], umag[mask], coord[mask]

p98 = float(np.percentile(umag, 98)) if len(umag) else 1e-4
p98 = max(p98, 1e-9)
u_clamped = np.minimum(umag, p98)

cx = float(0.5 * (pos[:, 0].min() + pos[:, 0].max()))
cy = float(0.5 * (pos[:, 1].min() + pos[:, 1].max()))
cz = float(0.5 * (pos[:, 2].min() + pos[:, 2].max()))
dx = float(max(pos[:, 0].max() - pos[:, 0].min(), 0.05))
dz = float(max(pos[:, 2].max() - pos[:, 2].min(), 0.05))
dom_r = max(dx, dz) * 1.35
z_off = round(1.18 * max(dx, dz), 6)
eye_y = cy - 5.1 * max(dx, dz)

it.command(f"model domain extent {{-dom_r:.4f}} {{dom_r:.4f}} {{-dom_r:.4f}} {{dom_r:.4f}} {{-dom_r:.4f}} {{dom_r:.4f}}")
it.command("ball delete")
it.command("fracture delete")
for idx in range(len(rad)):
    b = it.ball.create(float(rad[idx]), (float(pos[idx, 0]), float(pos[idx, 1]), float(pos[idx, 2])), idx + 1)
    b.set_disp((0.0, 0.0, float(u_clamped[idx])))
    b.set_extra(1, float(coord_m[idx]))

d_ten = it.dfn.create("v3_crack_tension")
d_shr = it.dfn.create("v3_crack_shear")
n_ten, n_shr = 0, 0
with (EXT_DIR / "cracks_dfn.csv").open("r", encoding="utf-8") as fh:
    for r in csv.DictReader(fh):
        mode = str(r.get("mode") or "tension").strip().lower()
        dp = d_ten if mode == "tension" else d_shr
        fr = dp.create_fracture(
            pos=(float(r["x"]), float(r["y"]), float(r["z"])),
            size=2.0 * float(r.get("radius") or r.get("rad") or 0.001),
            dip=float(r["dip"]),
            dipdir=float(r["ddir"]),
        )
        if mode == "tension":
            fr.set_group("tension")
            n_ten += 1
        else:
            fr.set_group("shear")
            n_shr += 1

tab_dir = PNG_PATH.parent / "_std01_tabs"
tab_dir.mkdir(parents=True, exist_ok=True)
strains, stresses, c_tot, c_ten, c_shr = [], [], [], [], []
with (EXT_DIR / "stress_strain_table.csv").open("r", encoding="utf-8") as fh:
    for r in csv.DictReader(fh):
        strains.append(float(r["axial_strain"]))
        stresses.append(float(r["axial_stress_mpa"]))
        c_tot.append(float(r.get("crack_total", 0)))
        c_ten.append(float(r.get("crack_tension", 0)))
        c_shr.append(float(r.get("crack_shear", 0)))

def _write_tab(fname: str, x_lbl: str, y_lbl: str, xs: list[float], ys: list[float]) -> str:
    tp = tab_dir / fname
    lines = [f"{{x_lbl}} {{y_lbl}}", f"{{len(xs)}} 0.0"] + [f"{{x:.8g}} {{y:.8g}}" for x, y in zip(xs, ys)]
    tp.write_text("\\n".join(lines) + "\\n", encoding="utf-8")
    return tp.as_posix()

def _load_tab(tname: str, fpath: str) -> None:
    try:
        it.command(f"table '{{tname}}' delete")
    except Exception:
        pass
    it.command(f"table '{{tname}}' import '{{fpath}}'")

p_str = _write_tab("v3_stress.tab", "Strain", "Stress_MPa", strains, stresses)
p_tot = _write_tab("v3_ctot.tab", "Strain", "Cracks_Total", strains, c_tot)
p_ten = _write_tab("v3_cten.tab", "Strain", "Cracks_Tension", strains, c_ten)
p_shr = _write_tab("v3_cshr.tab", "Strain", "Cracks_Shear", strains, c_shr)
_load_tab("V3_STD_STR", p_str)
_load_tab("V3_C_TOT", p_tot)
_load_tab("V3_C_TEN", p_ten)
_load_tab("V3_C_SHR", p_shr)
if EXP_PEAK is not None and strains:
    p_exp = _write_tab("v3_exp.tab", "Strain", "Exp_Peak_MPa", [min(strains), max(strains)], [EXP_PEAK, EXP_PEAK])
    _load_tab("V3_STD_EXP", p_exp)

peak_mpa = max(stresses) if stresses else 0.0
max_crk = max(c_tot) if c_tot else max(n_ten + n_shr, 1)

try:
    it.command("plot 'v2_pub' delete")
except Exception:
    pass
it.command("plot create 'v2_pub'")
it.command("plot 'v2_pub' current")
it.command("plot 'v2_pub' clear")
it.command("plot 'v2_pub' active on")
it.command("plot 'v2_pub' background 'white'")
it.command("plot 'v2_pub' outline active on width 2 color 'black'")
it.command("plot 'v2_pub' legend active true placement left size 25,55 copyright size 12 color 'gray' step active false time-real active false time-model active false title-customer active false view-info active false")
it.command("plot 'v2_pub' title-job active false")
it.command(f"plot 'v2_pub' title active true text '{safe_title}' size 14 family 'Microsoft YaHei' style bold color 'black'")
it.command(f"plot 'v2_pub' view projection perspective magnification 1.0 center ({{cx + 0.56 * dx:.6g}},{{cy:.6g}},{{cz:.6g}}) eye ({{cx + 0.56 * dx:.6g}},{{eye_y:.6g}},{{cz:.6g}}) roll 0.0")

it.command(f"plot 'v2_pub' item create ball active on map axis xyz rotate (0,0,0) translate (0.0,0.0,{{z_off:.6g}}) scale (1,1,1) color-by vector-attribute 'displacement' quantity mag color-options scaled ramp rainbow minimum 0.0 maximum {{p98:.6g}} legend active on title active true text '颗粒位移 |u| (m, P98)' size 36 family 'Microsoft YaHei' style bold color 'black' scaled labels active true size 30 family 'Arial' style normal color 'black' format 0 precision 5")
it.command(f"plot 'v2_pub' item create ball active on map axis xyz rotate (0,0,0) translate (0.0,0.0,0.0) scale (1,1,1) color-by numeric-attribute 'extra' 1 color-options scaled ramp rainbow minimum automatic maximum automatic legend active on title active true text '配位数 Coord (损伤场)' size 36 family 'Microsoft YaHei' style bold color 'black' scaled labels active true size 30 family 'Arial' style normal color 'black' format 0 precision 1")
it.command(f"plot 'v2_pub' item create fracture active on shape fracture shrink-factor target 0.05 value 1 fill on outline active on width 1 color 'black' map axis xyz rotate (0,0,0) translate (0.0,0.0,{{-z_off:.6g}}) scale (1,1,1) color-by text-attribute 'group' Any color-options named maximum-names 1000000 name-controls true colors global off clear label 'Default=tension' active on color 'red' label 'tension' active on color 'red' label 'Default=shear' active on color 'blue' label 'shear' active on color 'blue' legend active on title active true text '微裂纹 (红:张拉 蓝:剪切)' size 36 family 'Microsoft YaHei' style bold color 'black'")
it.command(f"plot 'v2_pub' item create ball active on map axis xyz rotate (0,0,0) translate (0.0,0.0,{{-z_off:.6g}}) scale (1,1,1) color-by text-attribute 'group' Any color-options named maximum-names 1000000 name-controls true colors global off clear label 'None' active on color 'wheat' label 'Default=None' active on color 'wheat' transparency 88 legend active off")

exp_clause = f" table 'V3_STD_EXP' name 'Exp Peak ({{EXP_PEAK:.2f}} MPa)' style line style-line width 2 style dash color 'red'" if EXP_PEAK is not None else ""
it.command(f"plot 'v2_pub' item create chart-table active on table 'V3_STD_STR' name 'PFC3D Sim ({{peak_mpa:.3f}} MPa)' style line style-line width 3 style solid color 'black'{{exp_clause}} axis-x log off minimum auto maximum auto inside on label '径向压缩应变 ε_d' axis-y log off minimum 0.0 maximum {{max(peak_mpa, EXP_PEAK or 0.0) * 1.15:.6g}} inside on label '抗拉应力 σ_t (MPa)' title active true text '间接抗拉应力-应变 (黑:PFC3D {{peak_mpa:.3f}} MPa)' size 11 family 'Microsoft YaHei' style bold labels active true size 11 family 'Microsoft YaHei' style bold marks active true size 10 family 'Arial' style normal chart width 2 box off color 'black' position 52 51 size 46 44 grid active on legend active off")
it.command(f"plot 'v2_pub' item create chart-table active on table 'V3_C_TOT' name 'Total ({{int(max_crk)}})' style line style-line width 3 style solid color 'black' table 'V3_C_TEN' name 'Tension' style line style-line width 2 style solid color 'red' table 'V3_C_SHR' name 'Shear' style line style-line width 2 style dash color 'blue' axis-x log off minimum auto maximum auto inside on label '径向压缩应变 ε_d' axis-y log off minimum 0.0 maximum {{max(max_crk * 1.1, 10.0):.6g}} inside on label '累计微裂纹数 (条)' title active true text '微裂纹演化 (黑:总 红:张拉 蓝虚:剪切)' size 11 family 'Microsoft YaHei' style bold labels active true size 11 family 'Microsoft YaHei' style bold marks active true size 10 family 'Arial' style normal chart width 2 box off color 'black' position 52 4 size 46 44 grid active on legend active off")

if PRJ_PATH:
    try:
        it.command(f"project save '{{PRJ_PATH}}'")
    except Exception:
        pass
it.command(f"plot 'v2_pub' export bitmap filename '{{PNG_PATH.as_posix()}}' size 2400 1600")
print(f"STD01_3C_2CURVE_OK: balls={{len(rad)}} ten={{n_ten}} shr={{n_shr}} peak={{peak_mpa:.4f}} p98={{p98:.6f}}", flush=True)
"""
