"""PFC3D & FLAC3D Five-Slot Gold Backbone Specs (sliced from slot_backbone.py <= 500L)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

FIVE_BACKBONE_SLOTS: tuple[str, ...] = (
    "S1_geometry",
    "S2_constitutive",
    "S3_field_or_defect_plugin",
    "S4_boundary",
    "S5_loading",
)
HOOK_ANCHORS: tuple[str, ...] = ("pre_load", "during_step", "post_stop")


@dataclass(frozen=True)
class SlotBlockSpec:
    slot: str
    brick_id: str
    required_params: tuple[str, ...] = ()
    required_phases: tuple[str, ...] = ()
    lines: tuple[str, ...] = ()


@dataclass(frozen=True)
class FiveSlotBackboneSpec:
    backbone_id: str
    engine: str
    loading_mode: str
    title: str
    default_params: dict[str, Any] = field(default_factory=dict)
    slots: dict[str, SlotBlockSpec] = field(default_factory=dict)
    tier: str = "PROMOTED"

    def to_catalog_summary(self) -> dict[str, Any]:
        return {
            "backbone_id": self.backbone_id,
            "engine": self.engine,
            "loading_mode": self.loading_mode,
            "title": self.title,
            "tier": self.tier,
            "slots": list(FIVE_BACKBONE_SLOTS),
            "hooks": list(HOOK_ANCHORS),
            "default_params": dict(self.default_params),
        }


def _pfc_s1_cylinder(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S1_geometry",
        brick_id=brick_id,
        required_params=("threads", "seed", "radius", "height", "porosity", "density", "r_min", "r_max"),
        required_phases=("EQUIL",),
        lines=(
            "program threads {threads}",
            "model new",
            "model deterministic on",
            "model large-strain on",
            "model random {seed}",
            "model domain extent -0.08 0.08 -0.08 0.08 -0.12 0.12 condition destroy",
            "contact cmat default model linear method deform emod 5.0e9 kratio 1.5",
            "contact cmat default property fric 0.0",
            "wall generate id 1 name 'vessel' cylinder axis (0,0,1) base (0,0,-{half_height_pad}) height {vessel_height} radius {radius} cap false false",
            "wall generate id 2 name 'bot_platen' plane position (0,0,-{half_height}) dip 0 dip-direction 0",
            "wall generate id 3 name 'top_platen' plane position (0,0,{half_height}) dip 0 dip-direction 0",
            "ball distribute porosity {porosity} radius {r_min} {r_max} box -{radius} {radius} -{radius} {radius} -{half_height} {half_height}",
            "fish define _s1_trim_cylinder",
            "  local r_lim = {radius} - 0.25 * {r_min}",
            "  loop foreach local bp ball.list",
            "    if math.sqrt(ball.pos.x(bp)^2 + ball.pos.y(bp)^2) > r_lim then",
            "      ball.delete(bp)",
            "    endif",
            "  end_loop",
            "end",
            "[_s1_trim_cylinder]",
            "ball attribute density {density} damp 0.7",
            "model cycle 1000 calm 50",
            "model solve ratio-average 1e-4 or cycles 2000",
            "model save 'base_specimen.p3sav'",
        ),
    )


def _pfc_s1_brazilian_disc(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S1_geometry",
        brick_id=brick_id,
        required_params=("threads", "seed", "radius", "thickness", "porosity", "density", "r_min", "r_max"),
        required_phases=("EQUIL",),
        lines=(
            "program threads {threads}",
            "model new",
            "model deterministic on",
            "model large-strain on",
            "model random {seed}",
            "model domain extent -0.08 0.08 -0.08 0.08 -0.08 0.08 condition destroy",
            "contact cmat default model linear method deform emod 5.0e9 kratio 1.5",
            "contact cmat default property fric 0.0",
            "wall generate id 1 name 'disc_vessel' cylinder axis (0,1,0) base (0,-{half_thick},0) height {thickness} radius {radius} cap true true one-wall",
            "ball distribute porosity {porosity} radius {r_min} {r_max} box -{radius} {radius} -{half_thick} {half_thick} -{radius} {radius}",
            "fish define _s1_trim_disc",
            "  loop foreach local bp ball.list",
            "    if math.sqrt(ball.pos.x(bp)^2 + ball.pos.z(bp)^2) + ball.radius(bp) > {radius} then",
            "      ball.delete(bp)",
            "    endif",
            "  end_loop",
            "end",
            "[_s1_trim_disc]",
            "ball attribute density {density} damp 0.7",
            "model cycle 1000 calm 50",
            "model solve ratio-average 1e-4 or cycles 2000",
            "model save 'base_bts_disc.p3sav'",
        ),
    )


def _pfc_s2_pbond(brick_id: str, *, delete_vessel: bool = False) -> SlotBlockSpec:
    pre_delete = ("wall delete walls range id 1",) if delete_vessel else ()
    return SlotBlockSpec(
        slot="S2_constitutive",
        brick_id=brick_id,
        required_params=("emod_dry", "krat", "pb_ten_dry", "pb_coh_dry", "pb_fa", "fric", "platen_fric", "het_spread", "bond_gap"),
        lines=(
            *pre_delete,
            "contact cmat default type 'ball-ball' model linearpbond method deform emod {emod_dry} kratio {krat}",
            "contact cmat default type 'ball-ball' property fric {fric} dp_nratio 0.5",
            "contact cmat default type 'ball-facet' model linear method deform emod {emod_dry} kratio 1.5",
            "contact cmat default type 'ball-facet' property fric {platen_fric} dp_nratio 0.5",
            "contact cmat apply",
            "contact property lin_force (0,0,0) lin_mode 1",
            "contact method bond gap {bond_gap} range contact type 'ball-ball'",
            "contact method pb_deform emod {emod_dry} kratio {krat} range contact type 'ball-ball'",
            "contact property pb_ten {pb_ten_dry} pb_coh {pb_coh_dry} pb_fa {pb_fa} fric {fric} dp_nratio 0.5 range contact type 'ball-ball'",
            "fish define _s2_apply_het",
            "  ; intentional_strength_only (dry natural bond-strength heterogeneity)",
            "  if {het_spread} > 0.0 then",
            "    loop foreach local cp contact.list('ball-ball')",
            "      if contact.prop(cp, 'pb_state') == 3 then",
            "        local fac = math.max(0.25, 1.0 + {het_spread} * (2.0 * math.random.uniform - 1.0))",
            "        contact.prop(cp, 'pb_ten') = {pb_ten_dry} * fac",
            "        contact.prop(cp, 'pb_coh') = {pb_coh_dry} * fac",
            "      endif",
            "    end_loop",
            "  endif",
            "end",
            "[_s2_apply_het]",
        ),
    )



def _pfc_s2_flatjoint(brick_id: str, *, delete_vessel: bool = False) -> SlotBlockSpec:
    pre_delete = ("wall delete walls range id 1",) if delete_vessel else ()
    return SlotBlockSpec(
        slot="S2_constitutive",
        brick_id=brick_id,
        required_params=("emod_dry", "krat", "fj_ten_dry", "fj_coh_dry", "fj_fa", "fj_nal", "fric", "platen_fric", "het_spread", "bond_gap"),
        lines=(
            *pre_delete,
            "contact cmat default type 'ball-ball' model flatjoint property fj_nal {fj_nal} fj_track on",
            "contact cmat default type 'ball-ball' method deformability emod {emod_dry} kratio {krat}",
            "contact cmat default type 'ball-facet' model linear method deform emod {emod_dry} kratio 1.5",
            "contact cmat default type 'ball-facet' property fric {platen_fric} dp_nratio 0.5",
            "contact cmat apply",
            "contact property lin_force (0,0,0) lin_mode 1",
            "contact method bond gap {bond_gap} range contact type 'ball-ball'",
            "contact method deformability emod {emod_dry} kratio {krat} range contact type 'ball-ball'",
            "contact property fj_ten {fj_ten_dry} fj_coh {fj_coh_dry} fj_fa {fj_fa} fj_fric {fric} range contact type 'ball-ball'",
            "fish define _s2_apply_het",
            "  ; intentional_strength_only (dry natural flatjoint bond-strength heterogeneity)",
            "  if {het_spread} > 0.0 then",
            "    loop foreach local cp contact.list('ball-ball')",
            "      if contact.model(cp) == 'flatjoint' then",
            "        local fac = math.max(0.25, 1.0 + {het_spread} * (2.0 * math.random.uniform - 1.0))",
            "        contact.prop(cp, 'fj_ten') = {fj_ten_dry} * fac",
            "        contact.prop(cp, 'fj_coh') = {fj_coh_dry} * fac",
            "      endif",
            "    end_loop",
            "  endif",
            "end",
            "[_s2_apply_het]",
        ),
    )

def _pfc_s4_unconfined(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S4_boundary",
        brick_id=brick_id,
        required_params=("platen_fric",),
        required_phases=("EQUIL",),
        lines=(
            "fish define _s4_clean_orphans",
            "  local orphan_cnt = 0",
            "  loop foreach local bp ball.list",
            "    if ball.contactnum(bp) == 0 then",
            "      ball.delete(bp)",
            "      orphan_cnt = orphan_cnt + 1",
            "    endif",
            "  end_loop",
            "  _s4_clean_orphans = orphan_cnt",
            "end",
            "[_s4_clean_orphans]",
            "wall attribute velocity-z 0.0 range id 2 3",
            "contact property fric {platen_fric} range contact type 'ball-facet'",
            "ball attribute displacement (0,0,0) velocity (0,0,0)",
            "model solve ratio-average 1e-5 or cycles 1500",
        ),
    )


def _pfc_s4_triaxial(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S4_boundary",
        brick_id=brick_id,
        required_params=("confining_pa", "servo_vmax", "servo_gain", "platen_fric"),
        required_phases=("EQUIL",),
        lines=(
            "fish define _s4_clean_orphans",
            "  local orphan_cnt = 0",
            "  loop foreach local bp ball.list",
            "    if ball.contactnum(bp) == 0 then",
            "      ball.delete(bp)",
            "      orphan_cnt = orphan_cnt + 1",
            "    endif",
            "  end_loop",
            "  _s4_clean_orphans = orphan_cnt",
            "end",
            "[_s4_clean_orphans]",
            "contact property fric {platen_fric} range contact type 'ball-facet'",
            "wall servo force (0,0,{confining_force_n}) velocity-max {servo_vmax} gain-factor {servo_gain} activate on range id 1",
            "ball attribute displacement (0,0,0) velocity (0,0,0)",
            "model solve ratio-average 1e-5 or cycles 2500",
        ),
    )


def _pfc_s4_bts_platens(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S4_boundary",
        brick_id=brick_id,
        required_params=("radius", "platen_fric", "emod_dry"),
        required_phases=("EQUIL",),
        lines=(
            "fish define _s4_clean_orphans",
            "  local orphan_cnt = 0",
            "  loop foreach local bp ball.list",
            "    if ball.contactnum(bp) == 0 then",
            "      ball.delete(bp)",
            "      orphan_cnt = orphan_cnt + 1",
            "    endif",
            "  end_loop",
            "  _s4_clean_orphans = orphan_cnt",
            "end",
            "[_s4_clean_orphans]",
            "fish define _s4_bts_create_platens",
            "  local z_bot = 1.0e9",
            "  local z_top = -1.0e9",
            "  loop foreach local bp ball.list",
            "    local bz = ball.pos.z(bp)",
            "    local br = ball.radius(bp)",
            "    if (bz - br) < z_bot then",
            "      z_bot = bz - br",
            "    endif",
            "    if (bz + br) > z_top then",
            "      z_top = bz + br",
            "    endif",
            "  end_loop",
            "  command",
            "    wall generate id 2 name 'bot_platen' polygon (-{bts_platen_half_x},-{bts_strip_half_y},[z_bot]) ({bts_platen_half_x},-{bts_strip_half_y},[z_bot]) ({bts_platen_half_x},{bts_strip_half_y},[z_bot]) (-{bts_platen_half_x},{bts_strip_half_y},[z_bot])",
            "    wall generate id 3 name 'top_platen' polygon (-{bts_platen_half_x},-{bts_strip_half_y},[z_top]) ({bts_platen_half_x},-{bts_strip_half_y},[z_top]) ({bts_platen_half_x},{bts_strip_half_y},[z_top]) (-{bts_platen_half_x},{bts_strip_half_y},[z_top])",
            "  end_command",
            "end",
            "[_s4_bts_create_platens]",
            "contact cmat default type 'ball-facet' model linear method deform emod {emod_dry} kratio 1.5",
            "contact cmat default type 'ball-facet' property fric {bts_platen_fric} lin_mode 0 dp_nratio 0.5",
            "contact property fric {bts_platen_fric} lin_mode 0 range contact type 'ball-facet'",
            "ball attribute displacement (0,0,0) velocity (0,0,0)",
            "model solve ratio-average 1e-5 or cycles 1500",
        ),
    )


def _pfc_s5_axial(brick_id: str, *, mode_label: str, gauge_param: str = "height") -> SlotBlockSpec:
    req = ("load_vel", "max_cycles", "radius") if gauge_param == "diameter" else ("load_vel", "max_cycles", "height")
    return SlotBlockSpec(
        slot="S5_loading",
        brick_id=brick_id,
        required_params=req,
        lines=(
            "fish define _s5_isrm_init",
            "  global s5_isrm_sign = 1.0",
            "  global s5_ax_force_n = 0.0",
            "  global s5_eps_ax = 0.0",
            "  global s5_peak_force_n = 0.0",
            "  global s5_peak_eps = 0.0",
            "  global s5_start_step = global.step",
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
            "      if s5_ax_force_n <= (0.70 * s5_peak_force_n) then",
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


from .slot_backbone_flac_presets import DEFAULT_FLAC_PARAMS as _DEFAULT_FLAC_PARAMS
from .slot_backbone_flac_presets import build_flac_slot_helpers as _build_flac_slot_helpers

_FLAC_HELPERS = _build_flac_slot_helpers(SlotBlockSpec)
_flac_s1_cylinder = _FLAC_HELPERS["_flac_s1_cylinder"]
_flac_s1_bts_disc = _FLAC_HELPERS["_flac_s1_bts_disc"]
_flac_s2_mohr = _FLAC_HELPERS["_flac_s2_mohr"]
_flac_s4_uniaxial = _FLAC_HELPERS["_flac_s4_uniaxial"]
_flac_s4_triaxial = _FLAC_HELPERS["_flac_s4_triaxial"]
_flac_s4_bts = _FLAC_HELPERS["_flac_s4_bts"]
_flac_s5_loading = _FLAC_HELPERS["_flac_s5_loading"]


def _empty_s3(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(slot="S3_field_or_defect_plugin", brick_id=brick_id, lines=())


_DEFAULT_PFC_PARAMS: dict[str, Any] = {
    "threads": 8, "seed": 10001, "radius": 0.025, "height": 0.10, "thickness": 0.025,
    "porosity": 0.15, "density": 2600.0, "r_min": 0.0014, "r_max": 0.0021, "het_spread": 0.30,
    "emod_dry": 6.5e9, "krat": 1.5, "pb_ten_dry": 8.0e6, "pb_coh_dry": 16.0e6, "pb_fa": 35.0,
    "fj_nal": 3, "bond_gap": 3e-4,
    "fric": 0.5, "platen_fric": 0.0, "confining_pa": 5.0e6, "confining_force_n": -9817.477,
    "servo_vmax": 0.05, "servo_gain": 1e-7, "load_vel": 0.01, "max_cycles": 4000,
}

BACKBONE_REGISTRY: dict[tuple[str, str], FiveSlotBackboneSpec] = {
    ("pfc3d", "ucs"): FiveSlotBackboneSpec(
        backbone_id="BB-PFC3D-UCS-V1",
        engine="pfc3d",
        loading_mode="ucs",
        title="PFC3D 9.0 Five-Slot Standard UCS Cylinder Backbone",
        default_params=dict(_DEFAULT_PFC_PARAMS),
        slots={
            "S1_geometry": _pfc_s1_cylinder("BB-PFC3D-UCS-S1"),
            "S2_constitutive": _pfc_s2_pbond("BB-PFC3D-UCS-S2", delete_vessel=True),
            "S3_field_or_defect_plugin": _empty_s3("BB-PFC3D-UCS-S3-EMPTY"),
            "S4_boundary": _pfc_s4_unconfined("BB-PFC3D-UCS-S4"),
            "S5_loading": _pfc_s5_axial("BB-PFC3D-UCS-S5", mode_label="UCS"),
        },
    ),
    ("pfc3d", "triaxial"): FiveSlotBackboneSpec(
        backbone_id="BB-PFC3D-TRIAX-V1",
        engine="pfc3d",
        loading_mode="triaxial",
        title="PFC3D 9.0 Five-Slot Servo Triaxial Backbone",
        default_params=dict(_DEFAULT_PFC_PARAMS),
        slots={
            "S1_geometry": _pfc_s1_cylinder("BB-PFC3D-TRIAX-S1"),
            "S2_constitutive": _pfc_s2_pbond("BB-PFC3D-TRIAX-S2"),
            "S3_field_or_defect_plugin": _empty_s3("BB-PFC3D-TRIAX-S3-EMPTY"),
            "S4_boundary": _pfc_s4_triaxial("BB-PFC3D-TRIAX-S4"),
            "S5_loading": _pfc_s5_axial("BB-PFC3D-TRIAX-S5", mode_label="Triaxial"),
        },
    ),
    ("pfc3d", "bts"): FiveSlotBackboneSpec(
        backbone_id="BB-PFC3D-BTS-V1",
        engine="pfc3d",
        loading_mode="bts",
        title="PFC3D 9.0 Five-Slot Brazilian Splitting Disc Backbone",
        default_params=dict(_DEFAULT_PFC_PARAMS),
        slots={
            "S1_geometry": _pfc_s1_brazilian_disc("BB-PFC3D-BTS-S1"),
            "S2_constitutive": _pfc_s2_pbond("BB-PFC3D-BTS-S2", delete_vessel=True),
            "S3_field_or_defect_plugin": _empty_s3("BB-PFC3D-BTS-S3-EMPTY"),
            "S4_boundary": _pfc_s4_bts_platens("BB-PFC3D-BTS-S4"),
            "S5_loading": _pfc_s5_axial("BB-PFC3D-BTS-S5", mode_label="BTS", gauge_param="diameter"),
        },
    ),
    ("flac3d", "ucs"): FiveSlotBackboneSpec(
        backbone_id="BB-FLAC3D-UCS-V1",
        engine="flac3d",
        loading_mode="ucs",
        title="FLAC3D 9.0 Five-Slot Standard UCS Cylinder Backbone",
        default_params=dict(_DEFAULT_FLAC_PARAMS),
        slots={
            "S1_geometry": _flac_s1_cylinder("BB-FLAC3D-UCS-S1"),
            "S2_constitutive": _flac_s2_mohr("BB-FLAC3D-UCS-S2"),
            "S3_field_or_defect_plugin": _empty_s3("BB-FLAC3D-UCS-S3-EMPTY"),
            "S4_boundary": _flac_s4_uniaxial("BB-FLAC3D-UCS-S4"),
            "S5_loading": _flac_s5_loading("BB-FLAC3D-UCS-S5", face_group="TopFace", isrm_note="UCS"),
        },
    ),
    ("flac3d", "triaxial"): FiveSlotBackboneSpec(
        backbone_id="BB-FLAC3D-TRIAX-V1",
        engine="flac3d",
        loading_mode="triaxial",
        title="FLAC3D 9.0 Five-Slot Confined Triaxial Backbone",
        default_params=dict(_DEFAULT_FLAC_PARAMS),
        slots={
            "S1_geometry": _flac_s1_cylinder("BB-FLAC3D-TRIAX-S1"),
            "S2_constitutive": _flac_s2_mohr("BB-FLAC3D-TRIAX-S2"),
            "S3_field_or_defect_plugin": _empty_s3("BB-FLAC3D-TRIAX-S3-EMPTY"),
            "S4_boundary": _flac_s4_triaxial("BB-FLAC3D-TRIAX-S4"),
            "S5_loading": _flac_s5_loading("BB-FLAC3D-TRIAX-S5", face_group="TopFace", isrm_note="Triaxial"),
        },
    ),
    ("flac3d", "bts"): FiveSlotBackboneSpec(
        backbone_id="BB-FLAC3D-BTS-V1",
        engine="flac3d",
        loading_mode="bts",
        title="FLAC3D 9.0 Five-Slot Brazilian Splitting Disc Backbone",
        default_params={**_DEFAULT_FLAC_PARAMS, "mesh_r": 25},
        slots={
            "S1_geometry": _flac_s1_bts_disc("BB-FLAC3D-BTS-S1"),
            "S2_constitutive": _flac_s2_mohr("BB-FLAC3D-BTS-S2"),
            "S3_field_or_defect_plugin": _empty_s3("BB-FLAC3D-BTS-S3-EMPTY"),
            "S4_boundary": _flac_s4_bts("BB-FLAC3D-BTS-S4"),
            "S5_loading": _flac_s5_loading("BB-FLAC3D-BTS-S5", face_group="TopStrip", isrm_note="BTS"),
        },
    ),
}


