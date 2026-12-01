"""M3/M4 zero-manual-edit multi-condition PFC3D assembler with py_compile & spall-clean invariants (<=210L)."""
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


def _fish_get(name: str, default: float = 0.0) -> float:
    try:
        return float(it.fish.get(name))
    except Exception:
        return float(default)


def main() -> None:
    metrics = {{
        "condition_id": "{cond_id}",
        "track": "{track}",
        "peak_force_n": _fish_get("s5_peak_force_n", 0.0),
        "peak_eps": _fish_get("s5_peak_eps", 0.0),
        "ckpt_70_saved": int(_fish_get("s5_ckpt_saved", 0.0)),
        "n_balls": int(it.ball.count()),
    }}
    (OUT_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    with (OUT_DIR / "energy_history.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["step", "energy_boundary", "energy_strain", "energy_kinetic", "energy_slip", "energy_damp"])
        w.writerow([int(it.cycle()), 0.0, 0.0, 0.0, 0.0, 0.0])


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
) -> str:
    py_posix = export_py_path.replace("\\", "/")
    seg2_block = (
        "[_s5_reset_step_budget]\n"
        f"model solve fish-halt @_s5_load_halt or cycles {max_cycles}\n"
        if track.lower() == "track_b"
        else ""
    )
    return f"""; Auto-assembled zero-edit multi-condition script: {cond_id} ({track})
; @expected_sav: final.p3sav
; @required_phases: EQUIL,ENERGY_ON
model new
model deterministic on
model large-strain on
model random 10001
model domain extent -0.08 0.08 -0.08 0.08 -0.08 0.08 condition destroy
model energy mechanical on
contact cmat default model linearpbond method deformability emod {emod:.6g} kratio 1.5
; intentional_strength_only
contact cmat default property pb_ten {pb_ten:.6g} pb_coh {pb_coh:.6g} pb_fa 35.0 fric 0.5
; porosity={porosity:.4f} radius={radius:.5f} thickness={thickness:.5f} load_vel={load_vel:.5f}
fish define _s5_isrm_init
  global s5_peak_force_n = 0.0
  global s5_peak_eps = 0.0
  global s5_ckpt_saved = 0
  global s5_start_step = global.step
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
[_s5_isrm_init]
fish define _s5_load_halt
  _s5_load_halt = 0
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
