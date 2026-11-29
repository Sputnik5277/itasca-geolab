"""M4 Hook Probe Registry & 0/1-based Crack Indexing Contract (sliced from hook_probes.py <= 500L)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .hook_probe_flac_blocks import FLAC_STRESS_STRAIN_PRE_LOAD

CANONICAL_PROBE_IDS: tuple[str, ...] = (
    "probe_stress_strain",
    "probe_energy_budget",
    "probe_crack_dfn",
    "probe_ae_moment_tensor",
    "probe_force_chain_fabric",
    "probe_seepage_pore",
)

# 0/1-based crack mode indexing contract shared between PFC3D FISH entries() and Python pb_classifier.py:
#   - PFC3D FISH `entries(k)` is 1-based: entries(1)=contact, entries(2)=mode for linearpbond/linearcbond/smoothjoint,
#     entries(3)=mode for flatjoint. Both normalize to mode in {1: tension, 2: shear} stored in fracture.extra(fnew, 3).
#   - Python `pb_classifier.classify_pb_event(model, payload)` receives 0-based tuple where payload[1] == mode.
CRACK_INDEX_ALIGNMENT: dict[str, Any] = {
    "pfc3d_fish_linearpbond_mode_entry": 2,
    "pfc3d_fish_flatjoint_mode_entry": 3,
    "pfc3d_fracture_extra_mode_slot": 3,
    "python_pb_classifier_mode_index": 1,
    "mode_values": {"1": "tension", "2": "shear"},
}


class ProbeGuardError(ValueError):
    """Raised when an M4 probe violates zero-slowdown, history-ID, or engine-flag guards."""


@dataclass(frozen=True)
class HookProbeSpec:
    probe_id: str
    engine: str  # "pfc3d" | "flac3d"
    title: str
    hook_cost_class: str  # "O1_SCALAR" | "POST_VECTORIZED" | "ON_SCAN"
    provides_quantities: tuple[str, ...]
    required_engine_flags: tuple[str, ...] = ()
    required_phases: tuple[str, ...] = ()
    history_ids: tuple[int, ...] = ()
    history_interval: int | None = None
    output_files: tuple[str, ...] = ()
    hooks: dict[str, tuple[str, ...]] = field(default_factory=dict)
    tier: str = "PROMOTED"

    def to_catalog_summary(self) -> dict[str, Any]:
        return {
            "probe_id": self.probe_id,
            "engine": self.engine,
            "title": self.title,
            "hook_cost_class": self.hook_cost_class,
            "provides_quantities": list(self.provides_quantities),
            "required_engine_flags": list(self.required_engine_flags),
            "history_ids": list(self.history_ids),
            "history_interval": self.history_interval,
            "hooks_present": [k for k in ("pre_load", "during_step", "post_stop") if self.hooks.get(k)],
            "tier": self.tier,
        }


PROBE_REGISTRY: dict[tuple[str, str], HookProbeSpec] = {
    # ------------------------------------------------------------------
    # 1. probe_stress_strain (histories 101..109)
    # ------------------------------------------------------------------
    ("probe_stress_strain", "pfc3d"): HookProbeSpec(
        probe_id="probe_stress_strain",
        engine="pfc3d",
        title="PFC3D ISRM Axial/Radial Stress-Strain & Core Profile Probe",
        hook_cost_class="O1_SCALAR",
        provides_quantities=("stress_strain", "stress_profile", "displacement_cloud", "plastic_zone_or_core"),
        required_engine_flags=("model large-strain on",),
        history_ids=(101, 102),
        history_interval=50,
        output_files=("probe_stress_strain.csv",),
        hooks={
            "pre_load": (
                "history interval 50",
                "fish define _m4_pfc_ss_init",
                "  global s5_ax_force_n = 0.0",
                "  global s5_eps_ax = 0.0",
                "end",
                "[_m4_pfc_ss_init]",
                "fish history name '101' @s5_ax_force_n",
                "fish history name '102' @s5_eps_ax",
            ),
            "during_step": (
                "; @probe:probe_stress_strain quasi-static scalar history sampling at interval 50",
            ),
            "post_stop": (
                "history export '101' '102' file 'probe_stress_strain.csv' truncate",
            ),
        },
    ),
    ("probe_stress_strain", "flac3d"): HookProbeSpec(
        probe_id="probe_stress_strain",
        engine="flac3d",
        title="FLAC3D ISRM Stress-Strain, Elastic Core & Profile Probe",
        hook_cost_class="O1_SCALAR",
        provides_quantities=("stress_strain", "stress_profile", "displacement_cloud", "plastic_zone_or_core"),
        required_engine_flags=("model large-strain on",),
        required_phases=("FLAC_LARGE_STRAIN",),
        history_ids=(101, 102),
        history_interval=50,
        output_files=("probe_stress_strain.csv",),
        hooks={
            "pre_load": FLAC_STRESS_STRAIN_PRE_LOAD,
            "during_step": (
                "; @probe:probe_stress_strain quasi-static scalar history sampling at interval 50",
            ),
            "post_stop": (
                "history export '101' '102' file 'probe_stress_strain.csv' truncate",
            ),
        },
    ),
    # ------------------------------------------------------------------
    # 2. probe_energy_budget (histories 201..209)
    # ------------------------------------------------------------------
    ("probe_energy_budget", "pfc3d"): HookProbeSpec(
        probe_id="probe_energy_budget",
        engine="pfc3d",
        title="PFC3D Five-Term Mechanical Energy Budget Probe",
        hook_cost_class="O1_SCALAR",
        provides_quantities=("mechanical_energy",),
        required_engine_flags=("model energy mechanical on",),
        required_phases=("ENERGY_ON",),
        history_ids=(201, 202, 203, 204, 205),
        history_interval=50,
        output_files=("probe_energy_budget.csv",),
        hooks={
            "pre_load": (
                "model energy mechanical on",
                "history interval 50",
                "model history name '201' mechanical energy energy-strain",
                "model history name '202' mechanical energy energy-slip",
                "model history name '203' mechanical energy energy-kinetic",
                "model history name '204' mechanical energy energy-pbstrain",
                "model history name '205' mechanical energy energy-dashpot",
            ),
            "during_step": (
                "; @probe:probe_energy_budget native mechanical energy tracking",
            ),
            "post_stop": (
                "history export '201' '202' '203' '204' '205' file 'probe_energy_budget.csv' truncate",
            ),
        },
    ),
    ("probe_energy_budget", "flac3d"): HookProbeSpec(
        probe_id="probe_energy_budget",
        engine="flac3d",
        title="FLAC3D Zone Elastic/Plastic Mechanical Energy Budget Probe",
        hook_cost_class="O1_SCALAR",
        provides_quantities=("mechanical_energy",),
        required_engine_flags=("zone mechanical energy active true",),
        required_phases=("ENERGY_ON",),
        history_ids=(201, 202),
        history_interval=50,
        output_files=("probe_energy_budget.csv",),
        hooks={
            "pre_load": (
                "zone mechanical energy active true",
                "history interval 50",
                "fish define _m4_flac_energy_el",
                "  local s = 0.0",
                "  loop foreach local z zone.list",
                "    s = s + zone.work.elastic.total(z)",
                "  end_loop",
                "  _m4_flac_energy_el = s",
                "end",
                "fish define _m4_flac_energy_pl",
                "  local s = 0.0",
                "  loop foreach local z zone.list",
                "    s = s + zone.work.plastic.total(z)",
                "  end_loop",
                "  _m4_flac_energy_pl = s",
                "end",
                "fish history name \'201\' @_m4_flac_energy_el",
                "fish history name \'202\' @_m4_flac_energy_pl",
            ),
            "during_step": (
                "; @probe:probe_energy_budget native zone energy tracking",
            ),
            "post_stop": (
                "history export '201' '202' file 'probe_energy_budget.csv' truncate",
            ),
        },
    ),
    # ------------------------------------------------------------------
    # 3. probe_crack_dfn (histories 301..309, 0/1-based aligned, post-stop fragment)
    # ------------------------------------------------------------------
    ("probe_crack_dfn", "pfc3d"): HookProbeSpec(
        probe_id="probe_crack_dfn",
        engine="pfc3d",
        title="PFC3D Zero-Intrusion Crack & DFN Probe (0/1-based Aligned)",
        hook_cost_class="O1_SCALAR",
        provides_quantities=("crack_cloud", "failure_cloud"),
        history_ids=(301, 302, 303),
        history_interval=50,
        output_files=("probe_crack_dfn.csv",),
        hooks={
            "pre_load": (
                "history interval 50",
                "fish define _m4_crack_init",
                "  global m4_crack_total = 0",
                "  global m4_crack_tension = 0",
                "  global m4_crack_shear = 0",
                "end",
                "[_m4_crack_init]",
                "fish define _m4_add_crack(entries)",
                "  ; 1-based FISH entries(2) PB/SJ vs entries(3) FJ -> mode {1:tension,2:shear} aligned with Python payload[1]",
                "  local cp = entries(1)",
                "  local mode = entries(2)",
                "  if contact.model(cp) == 'flatjoint' then",
                "    mode = entries(3)",
                "  endif",
                "  local dfn_label = 'crack_unknown'",
                "  local grp_name = 'unknown'",
                "  m4_crack_total = m4_crack_total + 1",
                "  if mode == 1 then",
                "    dfn_label = 'crack_tension'",
                "    grp_name = 'tension'",
                "    m4_crack_tension = m4_crack_tension + 1",
                "  else if mode == 2 then",
                "    dfn_label = 'crack_shear'",
                "    grp_name = 'shear'",
                "    m4_crack_shear = m4_crack_shear + 1",
                "  endif",
                "  local dfn_p = dfn.find(dfn_label)",
                "  if dfn_p == null then",
                "    dfn_p = dfn.create(dfn_label)",
                "  endif",
                "  local bp1 = contact.end1(cp)",
                "  local bp2 = contact.end2(cp)",
                "  local norm = contact.normal(cp)",
                "  local arg = array.create(5)",
                "  arg(1) = 'disk'",
                "  arg(2) = contact.pos(cp)",
                "  arg(3) = math.min(ball.radius(bp1), ball.radius(bp2))",
                "  arg(4) = math.dip.from.normal(norm) / math.degrad",
                "  arg(5) = math.ddir.from.normal(norm) / math.degrad",
                "  if arg(5) < 0.0 then",
                "    arg(5) = 360.0 + arg(5)",
                "  endif",
                "  local fnew = fracture.create(dfn_p, arg)",
                "  fracture.group(fnew) = grp_name",
                "  fracture.prop(fnew, 'age') = mech.time.total()",
                "  fracture.extra(fnew, 3) = mode",
                "end",
                "fish callback add _m4_add_crack event bond_break",
                "fish history name \'301\' @m4_crack_total",
                "fish history name \'302\' @m4_crack_tension",
                "fish history name \'303\' @m4_crack_shear",
            ),
            "during_step": (
                "; @probe:probe_crack_dfn O(1) bond_break event counter only (zero fragment compute)",
            ),
            "post_stop": (
                "fragment register",
                "fragment compute",
                "history export '301' '302' '303' file 'probe_crack_dfn.csv' truncate",
            ),
        },
    ),
    ("probe_crack_dfn", "flac3d"): HookProbeSpec(
        probe_id="probe_crack_dfn",
        engine="flac3d",
        title="FLAC3D Tensile/Shear Failure Zone State Probe",
        hook_cost_class="O1_SCALAR",
        provides_quantities=("crack_cloud", "failure_cloud"),
        history_ids=(301,),
        history_interval=50,
        output_files=("probe_failure_zones.csv",),
        hooks={
            "pre_load": (
                "history interval 50",
                "fish define _m4_flac_fail_cnt",
                "  local cnt = 0",
                "  loop foreach local z zone.list",
                "    if zone.model(z) != 'null' then",
                "      if zone.state(z, true) != 0 then",
                "        cnt = cnt + 1",
                "      endif",
                "    endif",
                "  end_loop",
                "  _m4_flac_fail_cnt = cnt",
                "end",
                "fish history name '301' @_m4_flac_fail_cnt",
            ),
            "during_step": (
                "; @probe:probe_crack_dfn scalar fail counter",
            ),
            "post_stop": (
                "history export '301' file 'probe_failure_zones.csv' truncate",
            ),
        },
    ),
    # ------------------------------------------------------------------
    # 4. probe_ae_moment_tensor (histories 401..409)
    # ------------------------------------------------------------------
    ("probe_ae_moment_tensor", "pfc3d"): HookProbeSpec(
        probe_id="probe_ae_moment_tensor",
        engine="pfc3d",
        title="PFC3D Acoustic Emission & Moment Tensor Precursor Probe",
        hook_cost_class="O1_SCALAR",
        provides_quantities=("ae_moment_tensor", "failure_cloud"),
        history_ids=(401,),
        history_interval=50,
        output_files=("probe_ae_events.csv",),
        hooks={
            "pre_load": (
                "history interval 50",
                "fish define _m4_ae_init",
                "  global m4_ae_event_count = 0",
                "end",
                "[_m4_ae_init]",
                "fish history name \'401\' @m4_ae_event_count",
            ),
            "during_step": (
                "; @probe:probe_ae_moment_tensor scalar AE rate sampling",
            ),
            "post_stop": (
                "history export '401' file 'probe_ae_events.csv' truncate",
            ),
        },
    ),
    ("probe_ae_moment_tensor", "flac3d"): HookProbeSpec(
        probe_id="probe_ae_moment_tensor",
        engine="flac3d",
        title="FLAC3D Plastic Dissipation AE Proxy Probe",
        hook_cost_class="O1_SCALAR",
        provides_quantities=("ae_moment_tensor", "failure_cloud"),
        history_ids=(401,),
        history_interval=50,
        output_files=("probe_ae_events.csv",),
        hooks={
            "pre_load": (
                "history interval 50",
                "fish define _m4_flac_ae_init",
                "  global m4_flac_ae_proxy = 0.0",
                "end",
                "[_m4_flac_ae_init]",
                "fish history name \'401\' @m4_flac_ae_proxy",
            ),
            "during_step": (
                "; @probe:probe_ae_moment_tensor scalar plastic-AE proxy",
            ),
            "post_stop": (
                "history export '401' file 'probe_ae_events.csv' truncate",
            ),
        },
    ),
    # ------------------------------------------------------------------
    # 5. probe_force_chain_fabric (post-stop vectorized array extraction, 0 hot-loop cost)
    # ------------------------------------------------------------------
    ("probe_force_chain_fabric", "pfc3d"): HookProbeSpec(
        probe_id="probe_force_chain_fabric",
        engine="pfc3d",
        title="PFC3D Post-Stop Vectorized Contact Force-Chain Fabric Probe",
        hook_cost_class="POST_VECTORIZED",
        provides_quantities=("force_chain_fabric", "contact_anisotropy"),
        output_files=("probe_force_fabric.npz",),
        hooks={
            "pre_load": (
                "; @probe:probe_force_chain_fabric zero-step-overhead post-stop vectorized fabric",
            ),
            "post_stop": (
                "python-reset-state false",
                "python exec(\"__import__('numpy').savez('probe_force_fabric.npz', fn=__import__('itasca').ballballarray.force_normal(), fs=__import__('itasca').ballballarray.force_shear(), branch=__import__('itasca').ballballarray.branch())\")",
            ),
        },
    ),
    ("probe_force_chain_fabric", "flac3d"): HookProbeSpec(
        probe_id="probe_force_chain_fabric",
        engine="flac3d",
        title="FLAC3D Post-Stop Principal Stress Tensor Fabric Probe",
        hook_cost_class="POST_VECTORIZED",
        provides_quantities=("force_chain_fabric", "contact_anisotropy"),
        output_files=("probe_stress_fabric.npz",),
        hooks={
            "pre_load": (
                "; @probe:probe_force_chain_fabric zero-step-overhead post-stop zonearray tensor",
            ),
            "post_stop": (
                "python-reset-state false",
                "python exec(\"__import__('numpy').savez('probe_stress_fabric.npz', stress=__import__('itasca').zonearray.stress())\")",
            ),
        },
    ),
    # ------------------------------------------------------------------
    # 6. probe_seepage_pore (histories 601..609)
    # ------------------------------------------------------------------
    ("probe_seepage_pore", "pfc3d"): HookProbeSpec(
        probe_id="probe_seepage_pore",
        engine="pfc3d",
        title="PFC3D Saturation / Moisture Field Slice & Weakening Probe",
        hook_cost_class="O1_SCALAR",
        provides_quantities=("field_slice", "pore_pressure"),
        history_ids=(601,),
        history_interval=50,
        output_files=("probe_seepage_pore.csv",),
        hooks={
            "pre_load": (
                "history interval 50",
                "fish define _m4_pfc_moisture_init",
                "  global m4_sr_mean = 0.0",
                "end",
                "[_m4_pfc_moisture_init]",
                "fish history name \'601\' @m4_sr_mean",
            ),
            "during_step": (
                "; @probe:probe_seepage_pore scalar saturation tracker",
            ),
            "post_stop": (
                "history export '601' file 'probe_seepage_pore.csv' truncate",
            ),
        },
    ),
    ("probe_seepage_pore", "flac3d"): HookProbeSpec(
        probe_id="probe_seepage_pore",
        engine="flac3d",
        title="FLAC3D Pore-Pressure & Wetting-Front Field Slice Probe",
        hook_cost_class="O1_SCALAR",
        provides_quantities=("field_slice", "pore_pressure"),
        history_ids=(601,),
        history_interval=50,
        output_files=("probe_seepage_pore.csv",),
        hooks={
            "pre_load": (
                "history interval 50",
                "fish define _m4_flac_pp_init",
                "  global m4_flac_pp_mean = 0.0",
                "end",
                "[_m4_flac_pp_init]",
                "fish history name \'601\' @m4_flac_pp_mean",
            ),
            "during_step": (
                "; @probe:probe_seepage_pore scalar pore-pressure tracker",
            ),
            "post_stop": (
                "history export '601' file 'probe_seepage_pore.csv' truncate",
            ),
        },
    ),
}

