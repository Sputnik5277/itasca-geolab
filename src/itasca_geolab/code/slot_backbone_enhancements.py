"""Composable Track-B physical enhancements for Five-Slot Backbones (<=220L)."""
from __future__ import annotations

from typing import Any

from .slot_backbone_specs import SlotBlockSpec


def build_pfc_s4_bts_loading_strips(brick_id: str) -> SlotBlockSpec:
    """4-wall Brazilian disc loading strips (top/bot curved-width strips + lateral stabilizing guard walls)."""
    return SlotBlockSpec(
        slot="S4_boundary",
        brick_id=brick_id,
        required_params=("bts_strip_half_x", "bts_strip_half_y", "emod_dry", "bts_platen_fric", "radius"),
        lines=(
            "; [Track-B S4] 4-wall BTS loading strips + lateral guard walls with servo clearance",
            "fish define _s4_bts_create_strips",
            "  local z_bot = 1e9",
            "  local z_top = -1e9",
            "  local x_min = 1e9",
            "  local x_max = -1e9",
            "  loop foreach local bp ball.list",
            "    local bz = ball.pos.z(bp)",
            "    local bx = ball.pos.x(bp)",
            "    local br = ball.radius(bp)",
            "    if (bz - br) < z_bot then",
            "      z_bot = bz - br",
            "    endif",
            "    if (bz + br) > z_top then",
            "      z_top = bz + br",
            "    endif",
            "    if (bx - br) < x_min then",
            "      x_min = bx - br",
            "    endif",
            "    if (bx + br) > x_max then",
            "      x_max = bx + br",
            "    endif",
            "  end_loop",
            "  local x_guard_l = x_min - 0.002",
            "  local x_guard_r = x_max + 0.002",
            "  command",
            "    wall generate id 2 name 'bot_strip' polygon (-{bts_strip_half_x},-{bts_strip_half_y},[z_bot]) ({bts_strip_half_x},-{bts_strip_half_y},[z_bot]) ({bts_strip_half_x},{bts_strip_half_y},[z_bot]) (-{bts_strip_half_x},{bts_strip_half_y},[z_bot])",
            "    wall generate id 3 name 'top_strip' polygon (-{bts_strip_half_x},-{bts_strip_half_y},[z_top]) ({bts_strip_half_x},-{bts_strip_half_y},[z_top]) ({bts_strip_half_x},{bts_strip_half_y},[z_top]) (-{bts_strip_half_x},{bts_strip_half_y},[z_top])",
            "    wall generate id 4 name 'left_guard' polygon ([x_guard_l],-{bts_strip_half_y},[z_bot]) ([x_guard_l],{bts_strip_half_y},[z_bot]) ([x_guard_l],{bts_strip_half_y},[z_top]) ([x_guard_l],-{bts_strip_half_y},[z_top])",
            "    wall generate id 5 name 'right_guard' polygon ([x_guard_r],-{bts_strip_half_y},[z_bot]) ([x_guard_r],{bts_strip_half_y},[z_bot]) ([x_guard_r],{bts_strip_half_y},[z_top]) ([x_guard_r],-{bts_strip_half_y},[z_top])",
            "  end_command",
            "end",
            "[_s4_bts_create_strips]",
            "contact cmat default type 'ball-facet' model linear method deform emod {emod_dry} kratio 1.5",
            "contact cmat default type 'ball-facet' property fric {bts_platen_fric} lin_mode 0 dp_nratio 0.5",
            "contact property fric {bts_platen_fric} lin_mode 0 range contact type 'ball-facet'",
            "ball attribute displacement (0,0,0) velocity (0,0,0)",
            "model solve ratio-average 1e-5 or cycles 1500",
        ),
    )


def build_pfc_s5_two_stage_axial(
    brick_id: str,
    *,
    mode_label: str,
    gauge_param: str = "height",
) -> SlotBlockSpec:
    """Two-stage post-peak FISH halt: auto-save at checkpoint (0.70*peak) then continue to residual (0.30*peak)."""
    req = ("load_vel", "max_cycles", "radius", "post_peak_checkpoint_ratio", "post_peak_residual_ratio") if gauge_param == "diameter" else ("load_vel", "max_cycles", "height", "post_peak_checkpoint_ratio", "post_peak_residual_ratio")
    return SlotBlockSpec(
        slot="S5_loading",
        brick_id=brick_id,
        required_params=req,
        lines=(
            f"; [Track-B S5] {mode_label} two-stage post-peak loading (0.70 checkpoint save -> 0.30 residual)",
            "fish define _s5_isrm_init",
            "  global s5_isrm_sign = 1.0",
            "  global s5_ax_force_n = 0.0",
            "  global s5_eps_ax = 0.0",
            "  global s5_peak_force_n = 0.0",
            "  global s5_peak_eps = 0.0",
            "  global s5_ckpt_saved = 0",
            "  global s5_start_step = global.step",
            "end",
            "fish define _s5_reset_step_budget",
            "  s5_start_step = global.step",
            "end",
            "[_s5_isrm_init]",
            "@hook:pre_load",
            "wall attribute velocity-z -{load_vel} range id 3",
            "wall attribute velocity-z {load_vel} range id 2",
            "fish define _s5_isrm_axial_metrics",
            "  local f_top = wall.force.contact.z(wall.find(3))",
            "  local f_bot = -wall.force.contact.z(wall.find(2))",
            f"  ; {mode_label} ISRM compression-positive axial/diametral force & strain",
            "  s5_isrm_sign = 1.0",
            "  s5_ax_force_n = 0.5 * (f_top + f_bot)",
            f"  s5_eps_ax = -2.0 * wall.disp.z(wall.find(3)) / {{{gauge_param}}}",
            "end",
            "fish define _s5_load_halt",
            "  _s5_isrm_axial_metrics",
            "  _s5_load_halt = 0",
            "  if s5_ax_force_n > s5_peak_force_n then",
            "    s5_peak_force_n = s5_ax_force_n",
            "    s5_peak_eps = s5_eps_ax",
            "  endif",
            "  if (global.step - s5_start_step) >= {max_cycles} then",
            "    _s5_load_halt = 1",
            "  endif",
            "  if s5_eps_ax >= 0.05 then",
            "    _s5_load_halt = 1",
            "  endif",
            "  if s5_peak_force_n > 100.0 then",
            "    if s5_eps_ax > (s5_peak_eps + 0.0003) then",
            "      if s5_ckpt_saved == 0 then",
            "        if s5_ax_force_n <= ({post_peak_checkpoint_ratio} * s5_peak_force_n) then",
            "          s5_ckpt_saved = 1",
            "          s5_start_step = global.step",
            "          command",
            "            model save 'postpeak_70_checkpoint'",
            "          end_command",
            "        endif",
            "      endif",
            "      if s5_ax_force_n <= ({post_peak_residual_ratio} * s5_peak_force_n) then",
            "        _s5_load_halt = 1",
            "      endif",
            "    endif",
            "  endif",
            "end",
            "@hook:during_step",
            "model solve fish-halt @_s5_load_halt or cycles {max_cycles}",
            "@hook:post_stop",
        ),
    )


def apply_track_b_param_enhancements(
    merged_params: dict[str, Any],
    strategy_plan: dict[str, Any],
) -> dict[str, Any]:
    """Apply Track-B alpha_e modulus weakening, mesh_tier sizing, strip width, and 0.70->0.30 defaults."""
    out = dict(merged_params)
    tb = strategy_plan.get("track_b") or {}
    pp = tb.get("post_peak") or {}
    out.setdefault("post_peak_checkpoint_ratio", float(pp.get("checkpoint_ratio", 0.70)))
    out.setdefault("post_peak_residual_ratio", float(pp.get("continue_to_ratio", 0.30)))
    rad = float(out.get("radius", 0.025) or 0.025)
    out.setdefault("bts_strip_half_x", round(rad * 0.22, 6))
    out.setdefault("bts_strip_half_y", round(float(out.get("thickness", 0.025) or 0.025) * 0.65, 6))
    out.setdefault("bts_platen_fric", float((tb.get("loading_strips") or {}).get("platen_fric", 0.15)))

    tier = str(out.get("mesh_tier") or "").strip().lower()
    if tier == "fine":
        out["r_min"] = min(float(out.get("r_min", 0.0014)), 0.00095)
        out["r_max"] = min(float(out.get("r_max", 0.0021)), 0.00145)
        out["max_cycles"] = max(int(out.get("max_cycles") or 180000), 360000)
    elif tier == "coarse":
        out["r_min"] = max(float(out.get("r_min", 0.0014)), 0.0014)
        out["r_max"] = max(float(out.get("r_max", 0.0021)), 0.0021)

    alpha_e = float(out.get("alpha_e", (tb.get("water_weakening") or {}).get("alpha_e", 0.0)) or 0.0)
    wd = float(out.get("water_damage_factor", 0.0) or 0.0)
    if alpha_e > 0.0 and wd > 0.0:
        scale = max(0.25, 1.0 - alpha_e * wd)
        out["emod_dry"] = round(float(out.get("emod_dry", 6.5e9)) * scale, 2)
    return out
