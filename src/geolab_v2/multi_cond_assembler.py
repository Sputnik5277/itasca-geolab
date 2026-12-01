"""M3/M4 zero-manual-edit multi-condition PFC3D assembler with real 3D packing, py_compile & spall-clean invariants (<=260L)."""
from __future__ import annotations

import py_compile
from pathlib import Path
from typing import Any

from itasca_geolab.code.rea151_linter import find_rea151_violations


def _render_export_py(cond_id: str, extract_dir: str, track: str) -> str:
    return f"""# Auto-generated zero-edit metrics/CSV exporter for {cond_id} ({track}).
import csv, json
from pathlib import Path
import itasca as it

OUT_DIR = Path(r"{extract_dir}")
OUT_DIR.mkdir(parents=True, exist_ok=True)
it.command("model energy mechanical on")


def _fish_get(name: str, default: float = 0.0) -> float:
    try:
        return float(it.fish.get(name))
    except Exception:
        return float(default)


def main() -> None:
    fish_lines = [
        "fish define _s5_export_en",
        "  global s5_e_bound = mech.energy('energy-boundary')",
        "  global s5_e_strain = mech.energy('energy-strain')",
        "  global s5_e_pbstrain = mech.energy('energy-pbstrain')",
        "  global s5_e_kin = mech.energy('energy-kinetic')",
        "  global s5_e_slip = mech.energy('energy-slip')",
        "  global s5_e_damp = mech.energy('energy-damp')",
        "end",
        "[_s5_export_en]",
    ]
    it.command(chr(10).join(fish_lines))
    eb = _fish_get("s5_e_bound", 0.0)
    es = _fish_get("s5_e_strain", 0.0)
    epb = _fish_get("s5_e_pbstrain", 0.0)
    ek = _fish_get("s5_e_kin", 0.0)
    eslip = _fish_get("s5_e_slip", 0.0)
    edamp = _fish_get("s5_e_damp", 0.0)
    ek_eb_pct = (abs(ek) / max(abs(eb), 1e-12)) * 100.0
    bonded = sum(
        1 for c in it.contact.list()
        if type(c).__name__ == "BallBallContact" and c.prop("pb_state") == 3
    )
    metrics = {{
        "condition_id": "{cond_id}",
        "track": "{track}",
        "peak_force_n": _fish_get("s5_peak_force_n", 0.0),
        "peak_eps": _fish_get("s5_peak_eps", 0.0),
        "ckpt_70_saved": int(_fish_get("s5_ckpt_saved", 0.0)),
        "n_balls": int(it.ball.count()),
        "bonded_contacts": int(bonded),
        "energy_boundary_j": round(eb, 6),
        "energy_strain_j": round(es, 6),
        "energy_pbstrain_j": round(epb, 6),
        "energy_kinetic_j": round(ek, 6),
        "energy_slip_j": round(eslip, 6),
        "energy_damp_j": round(edamp, 6),
        "ek_eb_pct": round(ek_eb_pct, 6),
    }}
    (OUT_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    with (OUT_DIR / "energy_history.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["step", "energy_boundary", "energy_strain", "energy_pbstrain", "energy_kinetic", "energy_slip", "energy_damp"])
        w.writerow([int(it.cycle()), round(eb, 6), round(es, 6), round(epb, 6), round(ek, 6), round(eslip, 6), round(edamp, 6)])


if __name__ == "__main__":
    main()
"""


def _render_cond_p3dat(
    cond_id: str,
    *,
    export_py_path: str,
    track: str,
    emod: float,
    pb_ten: float,
    pb_coh: float,
    porosity: float,
    max_cycles: int,
    load_vel: float,
    radius: float,
    thickness: float,
    height: float | None = None,
    ball_r_min: float = 0.0026,
    ball_r_max: float = 0.0038,
) -> str:
    py_posix = export_py_path.replace("\\", "/")
    h_val = float(height) if (height is not None and float(height) > 0) else max(float(thickness), 2.0 * float(radius))
    half_h = 0.5 * h_val
    dom_xy = max(0.06, float(radius) * 2.4)
    dom_z = max(0.08, half_h * 1.6)
    seg2_block = (
        "[_s5_reset_step_budget]\n"
        f"model solve fish-halt @_s5_load_halt or cycles {max_cycles}\n"
        if track.lower() == "track_b"
        else ""
    )
    return f"""; Auto-assembled zero-edit multi-condition 3D PFC3D script: {cond_id} ({track})
; @expected_sav: final.p3sav
; @required_phases: EQUIL,ENERGY_ON
model new
model deterministic on
model large-strain on
model random 10001
model domain extent -{dom_xy:.4f} {dom_xy:.4f} -{dom_xy:.4f} {dom_xy:.4f} -{dom_z:.4f} {dom_z:.4f} condition destroy
model energy mechanical on
contact cmat default model linearpbond method deformability emod {emod:.6g} kratio 1.5
contact cmat default method pb_deformability emod {emod:.6g} kratio 1.5
; intentional_strength_only
contact cmat default property pb_ten {pb_ten:.6g} pb_coh {pb_coh:.6g} pb_fa 35.0 fric 0.5 dp_nratio 0.2
contact cmat add 1 model linear method deformability emod {emod:.6g} kratio 1.5 property fric 0.0 range contact type 'ball-facet'
; porosity={porosity:.4f} radius={radius:.5f} thickness={thickness:.5f} height={h_val:.5f} load_vel={load_vel:.5f}
wall generate name 'sleeve' cylinder base (0,0,-{half_h:.5f}) axis (0,0,1) height {h_val:.5f} radius {radius:.5f} cap false false one-wall
wall generate name 'top' plane position (0,0,{half_h:.5f}) dip 0 dip-direction 0
wall generate name 'bot' plane position (0,0,-{half_h:.5f}) dip 0 dip-direction 0
ball distribute porosity {porosity:.4f} radius {ball_r_min:.5f} {ball_r_max:.5f} box -{radius:.5f} {radius:.5f} -{radius:.5f} {radius:.5f} -{half_h:.5f} {half_h:.5f} range cylinder end-1 (0,0,-{half_h:.5f}) end-2 (0,0,{half_h:.5f}) radius {radius:.5f}
ball attribute density 2500.0 damp 0.7
model cycle 200 calm 50
model solve ratio-average 1e-4 or cycles 2000
wall delete walls range name 'sleeve'
contact property lin_force (0,0,0) lin_mode 1
ball attribute velocity (0,0,0) spin (0,0,0)
contact method bond gap 2.0e-4
fish define _s5_isrm_init
  global s5_peak_force_n = 0.0
  global s5_peak_eps = 0.0
  global s5_ckpt_saved = 0
  global s5_start_step = global.step
  global s5_w_top = wall.find('top')
  global s5_w_bot = wall.find('bot')
end
fish define _s5_reset_step_budget
  s5_start_step = global.step
end
fish define _post_clean_spall
  loop foreach local bp ball.list
    if ball.contactnum(bp) == 0 then
      ball.delete(bp)
    endif
  end_loop
end
[_post_clean_spall]
model save 'base_bonded.p3sav'
[_s5_isrm_init]
wall attribute velocity-z -{load_vel:.5f} range name 'top'
wall attribute velocity-z  {load_vel:.5f} range name 'bot'
fish define _s5_load_halt
  _s5_load_halt = 0
  local f_now = 0.5 * (wall.force.contact.z(s5_w_top) - wall.force.contact.z(s5_w_bot))
  if f_now > s5_peak_force_n then
    s5_peak_force_n = f_now
    s5_peak_eps = (math.abs(wall.disp.z(s5_w_top)) + math.abs(wall.disp.z(s5_w_bot))) / {h_val:.5f}
  endif
  if (global.step - s5_start_step) >= {max_cycles} then
    _s5_load_halt = 1
  endif
end
model solve fish-halt @_s5_load_halt or cycles {max_cycles}
{seg2_block}[_post_clean_spall]
model save 'final.p3sav'
python-reset-state false
python exec("exec(open('{py_posix}', encoding='utf-8').read())")
; trailing comment 1 for PFC9 program call safety (Rule #48)
; trailing comment 2 for PFC9 program call safety (Rule #48)
"""


def assemble_multi_condition_bundle(
    *,
    case_id: str,
    target_dir: Path,
    conditions: list[dict[str, Any]],
    track: str = "track_a",
) -> dict[str, Any]:
    if not conditions:
        return {"ok": False, "case_id": case_id, "error": "conditions list must be non-empty"}
    artifacts: list[dict[str, Any]] = []
    for cond in conditions:
        cid = str(cond.get("condition_id") or cond.get("id") or "cond_0").strip()
        sim_dir = target_dir / "outputs" / ("sim_track_b" if track.lower() == "track_b" else "sim") / cid
        ext_dir = target_dir / "outputs" / ("extract_track_b" if track.lower() == "track_b" else "extract") / cid
        sim_dir.mkdir(parents=True, exist_ok=True)
        ext_dir.mkdir(parents=True, exist_ok=True)
        exp_py = sim_dir / f"export_{cid}.py"
        exp_py.write_text(_render_export_py(cid, str(ext_dir), track), encoding="utf-8")
        py_compile.compile(str(exp_py), doraise=True)

        dat_p = sim_dir / f"run_{cid}.p3dat"
        dat_txt = _render_cond_p3dat(
            cid,
            export_py_path=str(exp_py),
            track=track,
            emod=float(cond.get("emod", 5.0e9)),
            pb_ten=float(cond.get("pb_ten", 9.17e6)),
            pb_coh=float(cond.get("pb_coh", 18.34e6)),
            porosity=float(cond.get("porosity", 0.16)),
            max_cycles=int(cond.get("max_cycles", 180000)),
            load_vel=float(cond.get("load_vel", 0.0125)),
            radius=float(cond.get("radius", 0.025)),
            thickness=float(cond.get("thickness", 0.030)),
            height=cond.get("height"),
            ball_r_min=float(cond.get("ball_r_min", 0.0026)),
            ball_r_max=float(cond.get("ball_r_max", 0.0038)),
        )
        dat_p.write_text(dat_txt, encoding="utf-8")
        crits = [v for v in find_rea151_violations(dat_txt, filename=dat_p.name) if v.get("severity") == "CRITICAL"]
        if crits:
            return {"ok": False, "case_id": case_id, "condition_id": cid, "critical_violations": crits}
        artifacts.append({
            "condition_id": cid,
            "dat_path": str(dat_p),
            "export_py_path": str(exp_py),
            "extract_dir": str(ext_dir),
            "py_compile_ok": True,
            "rea151_critical_count": 0,
        })
    return {
        "ok": True,
        "case_id": case_id,
        "track": track,
        "condition_count": len(artifacts),
        "artifacts": artifacts,
    }
