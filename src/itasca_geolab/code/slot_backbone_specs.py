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
            "wall generate id 1 name 'disc_vessel' cylinder axis (0,1,0) base (0,-{half_thick_pad},0) height {vessel_thick} radius {radius} cap true true",
            "ball distribute porosity {porosity} radius {r_min} {r_max} box -{radius} {radius} -{half_thick} {half_thick} -{radius} {radius}",
            "ball attribute density {density} damp 0.7",
            "model cycle 1000 calm 50",
            "model solve ratio-average 1e-4 or cycles 2000",
            "model save 'base_bts_disc.p3sav'",
        ),
    )


def _pfc_s2_pbond(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S2_constitutive",
        brick_id=brick_id,
        required_params=("emod_dry", "krat", "pb_ten_dry", "pb_coh_dry", "pb_fa", "fric", "het_spread"),
        lines=(
            "contact cmat default model linearpbond method deform emod {emod_dry} kratio {krat}",
            "contact cmat apply",
            "contact property lin_force (0,0,0) lin_mode 1 range contact type 'ball-ball'",
            "contact method bond gap 3e-4 range contact type 'ball-ball'",
            "contact method pb_deform emod {emod_dry} kratio {krat} range contact type 'ball-ball'",
            "contact property pb_ten {pb_ten_dry} pb_coh {pb_coh_dry} pb_fa {pb_fa} fric {fric} range contact type 'ball-ball'",
            "fish define _s2_apply_het",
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


def _pfc_s4_unconfined(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S4_boundary",
        brick_id=brick_id,
        required_params=("platen_fric",),
        required_phases=("EQUIL",),
        lines=(
            "wall delete walls range id 1",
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
        required_params=("radius", "platen_fric"),
        required_phases=("EQUIL",),
        lines=(
            "wall delete walls range id 1",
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
            "wall generate id 2 name 'bot_platen' plane position (0,0,-{radius}) dip 0 dip-direction 0",
            "wall generate id 3 name 'top_platen' plane position (0,0,{radius}) dip 0 dip-direction 0",
            "contact property fric {platen_fric} range contact type 'ball-facet'",
            "ball attribute displacement (0,0,0) velocity (0,0,0)",
            "model solve ratio-average 1e-5 or cycles 1500",
        ),
    )


def _pfc_s5_axial(brick_id: str, *, mode_label: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S5_loading",
        brick_id=brick_id,
        required_params=("load_vel", "max_cycles", "height"),
        lines=(
            "@hook:pre_load",
            "wall attribute velocity-z -{load_vel} range id 3",
            "wall attribute velocity-z {load_vel} range id 2",
            "fish define _s5_isrm_axial_metrics",
            "  local f_top = -wall.force.contact.z(wall.find(3))",
            "  local f_bot = wall.force.contact.z(wall.find(2))",
            f"  ; {mode_label} ISRM compression-positive axial stress",
            "  global s5_isrm_sign = 1.0",
            "  global s5_ax_force_n = 0.5 * (f_top + f_bot)",
            "  global s5_eps_ax = -2.0 * wall.disp.z(wall.find(3)) / {height}",
            "end",
            "fish define _s5_load_halt",
            "  _s5_isrm_axial_metrics",
            "  _s5_load_halt = 0",
            "  if global.step >= {max_cycles} then",
            "    _s5_load_halt = 1",
            "  endif",
            "  if s5_eps_ax >= 0.05 then",
            "    _s5_load_halt = 1",
            "  endif",
            "end",
            "@hook:during_step",
            "model solve fish-halt @_s5_load_halt or cycles {max_cycles}",
            "@hook:post_stop",
        ),
    )


def _flac_s1_cylinder(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S1_geometry",
        brick_id=brick_id,
        required_params=("threads", "seed", "radius", "height", "mesh_r", "mesh_z", "mesh_t"),
        required_phases=("FLAC_LARGE_STRAIN", "EQUIL"),
        lines=(
            "program threads {threads}",
            "model new",
            "model large-strain on",
            "model deterministic on",
            "model random {seed}",
            "zone create cylinder point 0 (0,0,0) point 1 (0,{radius},0) point 2 (0,0,{height}) point 3 ({radius},0,0) size {mesh_r} {mesh_z} {mesh_t}",
        ),
    )


def _flac_s1_bts_disc(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S1_geometry",
        brick_id=brick_id,
        required_params=("threads", "seed", "radius", "thickness", "mesh_r", "mesh_t"),
        required_phases=("FLAC_LARGE_STRAIN", "EQUIL"),
        lines=(
            "program threads {threads}",
            "model new",
            "model large-strain on",
            "model deterministic on",
            "model random {seed}",
            "zone create cylinder point 0 (0,0,0) point 1 ({radius},0,0) point 2 (0,{thickness},0) point 3 (0,0,{radius}) size {mesh_r} {mesh_t} {mesh_r}",
        ),
    )


def _flac_s2_mohr(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S2_constitutive",
        brick_id=brick_id,
        required_params=("constitutive_model", "density", "young_dry", "poisson", "coh_dry", "fric_deg", "ten_dry", "dp_qphi", "dp_kphi", "dp_dilation"),
        lines=(
            "zone cmodel assign {constitutive_model}",
            "zone property density {density} young {young_dry} poisson {poisson}",
            "fish define _s2_flac_strength",
            "  if '{constitutive_model}' == 'drucker-prager' then",
            "    command\n      zone property friction-drucker {dp_qphi} cohesion-drucker {dp_kphi} dilation-drucker {dp_dilation} tension {ten_dry}\n    end_command",
            "  else",
            "    command\n      zone property cohesion {coh_dry} friction {fric_deg} tension {ten_dry}\n    end_command",
            "  endif",
            "end",
            "[_s2_flac_strength]",
        ),
    )


def _flac_s4_uniaxial(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S4_boundary",
        brick_id=brick_id,
        required_params=("height",),
        required_phases=("EQUIL",),
        lines=(
            "zone face skin",
            "zone face group 'BotFace' range position-z -1e-6 1e-6",
            "zone face group 'TopFace' range position-z {height_minus_eps} {height_plus_eps}",
            "zone face apply velocity-z 0.0 range group 'BotFace'",
            "model solve ratio-average 1e-5 or cycles 2000",
        ),
    )


def _flac_s4_triaxial(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S4_boundary",
        brick_id=brick_id,
        required_params=("height", "confining_pa"),
        required_phases=("EQUIL",),
        lines=(
            "zone face skin",
            "zone face group 'BotFace' range position-z -1e-6 1e-6",
            "zone face group 'TopFace' range position-z {height_minus_eps} {height_plus_eps}",
            "zone face group 'LatFace' range group 'BotFace' not group 'TopFace' not",
            "zone face apply velocity-z 0.0 range group 'BotFace'",
            "zone face apply stress-normal -{confining_pa} range group 'LatFace'",
            "zone face apply stress-zz -{confining_pa} range group 'TopFace'",
            "model solve ratio-average 1e-5 or cycles 2500",
        ),
    )


def _flac_s4_bts(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S4_boundary",
        brick_id=brick_id,
        required_params=("radius",),
        required_phases=("EQUIL",),
        lines=(
            "zone face skin",
            "zone face group 'BotStrip' range position-z -{radius} -{radius_strip} position-x -{strip_half} {strip_half}",
            "zone face group 'TopStrip' range position-z {radius_strip} {radius} position-x -{strip_half} {strip_half}",
            "zone face apply velocity-z 0.0 range group 'BotStrip'",
            "model solve ratio-average 1e-5 or cycles 2000",
        ),
    )


def _flac_s5_loading(brick_id: str, *, face_group: str, isrm_note: str) -> SlotBlockSpec:
    return SlotBlockSpec(
        slot="S5_loading",
        brick_id=brick_id,
        required_params=("load_vel", "max_cycles"),
        lines=(
            "@hook:pre_load",
            "fish define _s5_flac_isrm",
            f"  ; {isrm_note} ISRM compression-positive convention",
            "  global s5_isrm_sign = 1.0",
            "end",
            f"zone face apply velocity-z -{{load_vel}} range group '{face_group}'",
            "@hook:during_step",
            "model solve cycles {max_cycles}",
            "@hook:post_stop",
        ),
    )


def _empty_s3(brick_id: str) -> SlotBlockSpec:
    return SlotBlockSpec(slot="S3_field_or_defect_plugin", brick_id=brick_id, lines=())


_DEFAULT_PFC_PARAMS: dict[str, Any] = {
    "threads": 8, "seed": 10001, "radius": 0.025, "height": 0.10, "thickness": 0.025,
    "porosity": 0.15, "density": 2600.0, "r_min": 0.0014, "r_max": 0.0021, "het_spread": 0.30,
    "emod_dry": 6.5e9, "krat": 1.5, "pb_ten_dry": 8.0e6, "pb_coh_dry": 16.0e6, "pb_fa": 35.0,
    "fric": 0.5, "platen_fric": 0.0, "confining_pa": 5.0e6, "confining_force_n": -9817.477,
    "servo_vmax": 0.05, "servo_gain": 1e-7, "load_vel": 0.01, "max_cycles": 4000,
}

_DEFAULT_FLAC_PARAMS: dict[str, Any] = {
    "threads": 8,
    "seed": 10001,
    "radius": 0.025,
    "height": 0.10,
    "thickness": 0.025,
    "mesh_r": 25,
    "mesh_z": 32,
    "mesh_t": 16,
    "constitutive_model": "mohr-coulomb",
    "dp_qphi": 0.85,
    "dp_kphi": 12.0e6,
    "dp_dilation": 0.21,
    "density": 2600.0,
    "young_dry": 6.2e9,
    "poisson": 0.28,
    "coh_dry": 12.0e6,
    "fric_deg": 32.0,
    "ten_dry": 4.0e6,
    "confining_pa": 5.0e6,
    "load_vel": 1e-6,
    "max_cycles": 3000,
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
            "S2_constitutive": _pfc_s2_pbond("BB-PFC3D-UCS-S2"),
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
            "S2_constitutive": _pfc_s2_pbond("BB-PFC3D-BTS-S2"),
            "S3_field_or_defect_plugin": _empty_s3("BB-PFC3D-BTS-S3-EMPTY"),
            "S4_boundary": _pfc_s4_bts_platens("BB-PFC3D-BTS-S4"),
            "S5_loading": _pfc_s5_axial("BB-PFC3D-BTS-S5", mode_label="BTS"),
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
        default_params=dict(_DEFAULT_FLAC_PARAMS),
        slots={
            "S1_geometry": _flac_s1_bts_disc("BB-FLAC3D-BTS-S1"),
            "S2_constitutive": _flac_s2_mohr("BB-FLAC3D-BTS-S2"),
            "S3_field_or_defect_plugin": _empty_s3("BB-FLAC3D-BTS-S3-EMPTY"),
            "S4_boundary": _flac_s4_bts("BB-FLAC3D-BTS-S4"),
            "S5_loading": _flac_s5_loading("BB-FLAC3D-BTS-S5", face_group="TopStrip", isrm_note="BTS"),
        },
    ),
}


