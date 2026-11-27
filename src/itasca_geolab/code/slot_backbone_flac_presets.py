"""FLAC3D Five-Slot Backbone Builders (O-grid cylindrical-shell, non-associated DP, linear velocity gradient)."""
from __future__ import annotations

from typing import Any


VALID_FLAC_INIT_VELOCITY_MODES = ("axial", "triaxial_poisson", "none")


def render_flac_init_velocity_block(
    mode: str,
    *,
    load_vgrad: float,
    load_vgrad_lat: float,
) -> str:
    """Render FLAC3D S5 linear velocity-gradient initialization commands.

    - ``"axial"``: axial-only ``velocity-z`` linear gradient (default, backward-compatible).
    - ``"triaxial_poisson"``: 3D Poisson-compatible ``(v_x, v_y, v_z)`` linear velocity field
      for O-grid cylinders (eliminates plastic-yield loading-wave residual tension; verified
      on ``imb77_ogrid_vgrad_nondil`` with ``max|sigma1| = 0.0094 MPa <= 0.02 MPa``).
    - ``"none"``: disable initial velocity pre-initialization.
    """
    m = (mode or "axial").strip().lower()
    if m not in VALID_FLAC_INIT_VELOCITY_MODES:
        raise ValueError(
            f"Unsupported init_velocity_mode={mode!r}; expected one of {VALID_FLAC_INIT_VELOCITY_MODES}"
        )
    if m == "none":
        return "; Initial velocity gradient disabled (init_velocity_mode=none)"
    if m == "triaxial_poisson":
        return "\n".join((
            "; Triaxial Poisson-compatible linear velocity gradient (O-grid plastic wave suppression)",
            f"zone gridpoint initialize velocity-z 0.0 gradient (0,0,-{load_vgrad})",
            f"zone gridpoint initialize velocity-x 0.0 gradient ({load_vgrad_lat},0,0)",
            f"zone gridpoint initialize velocity-y 0.0 gradient (0,{load_vgrad_lat},0)",
        ))
    return "\n".join((
        "; Linear axial velocity gradient pre-initialization to suppress step-0 inertial shock",
        f"zone gridpoint initialize velocity-z 0.0 gradient (0,0,-{load_vgrad})",
    ))


def build_flac_slot_helpers(slot_block_cls: type) -> dict[str, Any]:
    """Construct FLAC3D S1/S2/S4/S5 slot builders bound to SlotBlockSpec (avoids circular imports)."""

    def _flac_s1_cylinder(brick_id: str) -> Any:
        return slot_block_cls(
            slot="S1_geometry",
            brick_id=brick_id,
            required_params=("threads", "seed", "radius", "height", "mesh_r", "mesh_z", "mesh_t", "mesh_core"),
            required_phases=("FLAC_LARGE_STRAIN", "EQUIL"),
            lines=(
                "program threads {threads}",
                "model new",
                "model large-strain on",
                "model deterministic on",
                "model random {seed}",
                "; O-grid non-degenerate hexahedral cylinder via cylindrical-shell fill on + symmetric reflect + merge",
                "zone create cylindrical-shell point 0 (0,0,0) point 1 (0,{radius},0) point 2 (0,0,{height}) point 3 ({radius},0,0) dimension {ogrid_dim} {ogrid_dim} {ogrid_dim} {ogrid_dim} size {mesh_r} {mesh_z} {mesh_t} {mesh_core} fill on",
                "zone reflect normal (1,0,0)",
                "zone reflect normal (0,1,0)",
                "zone gridpoint merge",
            ),
        )

    def _flac_s1_bts_disc(brick_id: str) -> Any:
        return slot_block_cls(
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

    def _flac_s2_mohr(brick_id: str) -> Any:
        return slot_block_cls(
            slot="S2_constitutive",
            brick_id=brick_id,
            required_params=("constitutive_model", "density", "young_dry", "poisson", "coh_dry", "fric_deg", "ten_dry", "dp_qphi", "dp_kphi", "dp_dilation"),
            lines=(
                "zone cmodel assign {constitutive_model}",
                "zone property density {density} young {young_dry} poisson {poisson}",
                "; Non-associated Drucker-Prager defaults to dp_dilation = 0.25 * dp_qphi with mandatory tension cutoff",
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

    def _flac_s4_uniaxial(brick_id: str) -> Any:
        return slot_block_cls(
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

    def _flac_s4_triaxial(brick_id: str) -> Any:
        return slot_block_cls(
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

    def _flac_s4_bts(brick_id: str) -> Any:
        return slot_block_cls(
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

    def _flac_s5_loading(brick_id: str, *, face_group: str, isrm_note: str) -> Any:
        init_vgrad = (
            ("{s5_init_vel_block}",)
            if isrm_note.upper() != "BTS"
            else ()
        )
        return slot_block_cls(
            slot="S5_loading",
            brick_id=brick_id,
            required_params=("load_vel", "max_cycles", "height"),
            lines=(
                "@hook:pre_load",
                "fish define _s5_flac_isrm",
                f"  ; {isrm_note} ISRM compression-positive convention",
                "  global s5_isrm_sign = 1.0",
                "end",
                *init_vgrad,
                f"zone face apply velocity-z -{{load_vel}} range group '{face_group}'",
                "@hook:during_step",
                "model solve cycles {max_cycles}",
                "@hook:post_stop",
            ),
        )

    return {
        "_flac_s1_cylinder": _flac_s1_cylinder,
        "_flac_s1_bts_disc": _flac_s1_bts_disc,
        "_flac_s2_mohr": _flac_s2_mohr,
        "_flac_s4_uniaxial": _flac_s4_uniaxial,
        "_flac_s4_triaxial": _flac_s4_triaxial,
        "_flac_s4_bts": _flac_s4_bts,
        "_flac_s5_loading": _flac_s5_loading,
    }


DEFAULT_FLAC_PARAMS: dict[str, Any] = {
    "threads": 8,
    "seed": 10001,
    "radius": 0.025,
    "height": 0.10,
    "thickness": 0.025,
    "mesh_r": 20,
    "mesh_z": 36,
    "mesh_t": 14,
    "mesh_core": 6,
    "constitutive_model": "mohr-coulomb",
    "dp_qphi": 0.85,
    "dp_kphi": 12.0e6,
    "dp_dilation": 0.2125,
    "density": 2600.0,
    "young_dry": 6.2e9,
    "poisson": 0.28,
    "coh_dry": 12.0e6,
    "fric_deg": 32.0,
    "ten_dry": 4.0e6,
    "confining_pa": 5.0e6,
    "load_vel": 1e-6,
    "init_velocity_mode": "axial",
    "ogrid_poisson_vgrad": False,
    "max_cycles": 3000,
}
