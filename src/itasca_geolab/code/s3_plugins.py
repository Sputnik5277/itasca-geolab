"""M3 Composable [S3] Feature Plugins (Dual-Engine PFC3D & FLAC3D) with Topological & Namespace Isolation (A1)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence


class S3CompositionError(ValueError):
    """Raised on plugin unknown ID, namespace/slot collision, or ordering invariant violation."""


@dataclass(frozen=True)
class S3PluginSpec:
    plugin_id: str
    engine: str  # "pfc3d" | "flac3d"
    sub_phase: int  # 15=cavity, 20=bedding/joint, 30=prefab_flaw, 50=moisture/seepage weakening
    group_slot: str
    title: str
    fish_symbols: tuple[str, ...] = ()
    dfn_names: tuple[str, ...] = ()
    required_params: tuple[str, ...] = ()
    default_params: dict[str, Any] = field(default_factory=dict)
    requires_after: tuple[str, ...] = ()
    required_phases: tuple[str, ...] = ()
    lines: tuple[str, ...] = ()
    tier: str = "PROMOTED"

    def to_catalog_summary(self) -> dict[str, Any]:
        return {
            "plugin_id": self.plugin_id,
            "engine": self.engine,
            "sub_phase": self.sub_phase,
            "group_slot": self.group_slot,
            "title": self.title,
            "requires_after": list(self.requires_after),
            "required_params": list(self.required_params),
            "tier": self.tier,
        }


S3_PLUGIN_REGISTRY: dict[tuple[str, str], S3PluginSpec] = {
    # ------------------------------------------------------------------
    # 1. plugin_cavity_hole (sub_phase=15)
    # ------------------------------------------------------------------
    ("plugin_cavity_hole", "pfc3d"): S3PluginSpec(
        plugin_id="plugin_cavity_hole",
        engine="pfc3d",
        sub_phase=15,
        group_slot="s3_cavity",
        title="PFC3D Built-in Cylindrical Cavity / Tunnel Hole Excision",
        required_params=("cavity_radius", "cavity_center_x", "cavity_center_z"),
        default_params={"cavity_radius": 0.006, "cavity_center_x": 0.0, "cavity_center_z": 0.0},
        lines=(
            "ball group 'cavity_void' slot 's3_cavity' range cylinder end-1 ({cavity_center_x},-0.05,{cavity_center_z}) end-2 ({cavity_center_x},0.05,{cavity_center_z}) radius {cavity_radius}",
            "ball delete range group 'cavity_void' slot 's3_cavity'",
        ),
    ),
    ("plugin_cavity_hole", "flac3d"): S3PluginSpec(
        plugin_id="plugin_cavity_hole",
        engine="flac3d",
        sub_phase=15,
        group_slot="s3_cavity",
        title="FLAC3D Built-in Cylindrical Cavity / Tunnel Hole Null Excavation",
        required_params=("cavity_radius", "cavity_center_x", "cavity_center_z"),
        default_params={"cavity_radius": 0.006, "cavity_center_x": 0.0, "cavity_center_z": 0.05},
        lines=(
            "zone group 'cavity_void' slot 's3_cavity' range cylinder end-1 ({cavity_center_x},-0.05,{cavity_center_z}) end-2 ({cavity_center_x},0.05,{cavity_center_z}) radius {cavity_radius}",
            "zone cmodel assign null range group 'cavity_void' slot 's3_cavity'",
        ),
    ),
    # ------------------------------------------------------------------
    # 2. plugin_bedding_dip (sub_phase=20)
    # ------------------------------------------------------------------
    ("plugin_bedding_dip", "pfc3d"): S3PluginSpec(
        plugin_id="plugin_bedding_dip",
        engine="pfc3d",
        sub_phase=20,
        group_slot="s3_bedding",
        title="PFC3D Smooth-Joint Bedding Plane / Cleat Dip Plugin",
        dfn_names=("dfn_s3_bedding",),
        required_params=("bedding_dip", "bedding_dip_dir", "sj_kn", "sj_ks", "sj_fric", "sj_coh", "sj_ten"),
        default_params={
            "bedding_dip": 30.0,
            "bedding_dip_dir": 0.0,
            "sj_kn": 1.0e10,
            "sj_ks": 5.0e9,
            "sj_fric": 0.35,
            "sj_fa": 30.0,
            "sj_coh": 2.0e6,
            "sj_ten": 1.0e6,
            "sj_install_dist": 0.0002,
        },
        lines=(
            "fracture create dfn 'dfn_s3_bedding' group 'bedding_plane' position (0,0,0) dip {bedding_dip} dip-direction {bedding_dip_dir} size 0.08",
            "fracture property 'sj_kn' {sj_kn} 'sj_ks' {sj_ks} 'sj_fric' {sj_fric} 'sj_fa' {sj_fa} 'sj_coh' {sj_coh} 'sj_ten' {sj_ten} 'sj_large' true 'sj_state' 3 range dfn 'dfn_s3_bedding'",
            "fracture contact-model model 'smoothjoint' install distance {sj_install_dist} apply-groups true",
            "contact group 'bedding_plane' slot 's3_bedding' range dfn 'dfn_s3_bedding'",
            "contact model linear range contact type 'ball-facet'",
            "contact property lin_force (0,0,0) lin_mode 1 range contact type 'ball-ball' group 'bedding_plane' slot 's3_bedding' not",
            "ball attribute displacement multiply 0.0 velocity multiply 0.0",
            "ball attribute force-contact multiply 0.0 moment-contact multiply 0.0",
        ),
    ),
    ("plugin_bedding_dip", "flac3d"): S3PluginSpec(
        plugin_id="plugin_bedding_dip",
        engine="flac3d",
        sub_phase=20,
        group_slot="s3_bedding",
        title="FLAC3D Ubiquitous-Joint Bedding Dip Plugin",
        required_params=("bedding_dip", "bedding_dip_dir", "joint_coh", "joint_fric", "joint_ten"),
        default_params={
            "bedding_dip": 30.0,
            "bedding_dip_dir": 0.0,
            "joint_coh": 2.0e6,
            "joint_fric": 25.0,
            "joint_ten": 0.8e6,
        },
        lines=(
            "zone group 'bedding_plane' slot 's3_bedding' range position-z 0.02 0.08",
            "zone cmodel assign ubiquitous-joint range group 'bedding_plane' slot 's3_bedding'",
            "zone property dip {bedding_dip} dip-direction {bedding_dip_dir} joint-cohesion {joint_coh} joint-friction {joint_fric} joint-tension {joint_ten} range group 'bedding_plane' slot 's3_bedding'",
        ),
    ),
    # ------------------------------------------------------------------
    # 3. plugin_prefab_flaw (sub_phase=30)
    # ------------------------------------------------------------------
    ("plugin_prefab_flaw", "pfc3d"): S3PluginSpec(
        plugin_id="plugin_prefab_flaw",
        engine="pfc3d",
        sub_phase=30,
        group_slot="s3_flaw",
        title="PFC3D Prefabricated / En-Echelon Flaw Slot Excision",
        required_params=("flaw_half_len", "flaw_half_aperture", "flaw_z_offset"),
        default_params={"flaw_half_len": 0.008, "flaw_half_aperture": 0.0015, "flaw_z_offset": 0.0},
        requires_after=("plugin_cavity_hole", "plugin_bedding_dip"),
        lines=(
            "ball group 'flaw_cut' slot 's3_flaw' range position-x -{flaw_half_len} {flaw_half_len} position-z -{flaw_half_aperture} {flaw_half_aperture}",
            "ball delete range group 'flaw_cut' slot 's3_flaw'",
        ),
    ),
    ("plugin_prefab_flaw", "flac3d"): S3PluginSpec(
        plugin_id="plugin_prefab_flaw",
        engine="flac3d",
        sub_phase=30,
        group_slot="s3_flaw",
        title="FLAC3D Prefabricated Flaw Slot Null Zone Cut",
        required_params=("flaw_half_len", "flaw_z_min", "flaw_z_max"),
        default_params={"flaw_half_len": 0.008, "flaw_z_min": 0.048, "flaw_z_max": 0.052},
        requires_after=("plugin_cavity_hole", "plugin_bedding_dip"),
        lines=(
            "zone group 'flaw_cut' slot 's3_flaw' range position-x -{flaw_half_len} {flaw_half_len} position-z {flaw_z_min} {flaw_z_max}",
            "zone cmodel assign null range group 'flaw_cut' slot 's3_flaw'",
        ),
    ),
    # ------------------------------------------------------------------
    # 4. plugin_moisture_weakening (sub_phase=50, M2 handoff equation bound!)
    # ------------------------------------------------------------------
    ("plugin_moisture_weakening", "pfc3d"): S3PluginSpec(
        plugin_id="plugin_moisture_weakening",
        engine="pfc3d",
        sub_phase=50,
        group_slot="s3_moisture",
        title="PFC3D Smooth Radial Imbibition & Tensile-Shear Decoupled Weakening (M2 Bound)",
        fish_symbols=("_s3_moisture_weaken",),
        required_params=("sr_pct", "r_front", "alpha_e", "alpha_c", "alpha_t", "emod_dry", "pb_coh_dry", "pb_ten_dry"),
        default_params={
            "sr_pct": 60.0,
            "r_front": 0.0,
            "front_width": 0.0025,
            "alpha_e": 1.80,
            "alpha_c": 3.20,
            "alpha_t": 4.20,
            "krat": 1.5,
            "endcap_fric": -1.0,
            "bond_cv": 0.0,
            "radial_axis_2": "y",
            "sj_alpha_t": 0.0,
            "sj_alpha_c": 0.0,
            "sj_alpha_k": 0.0,
        },
        requires_after=("plugin_cavity_hole", "plugin_bedding_dip", "plugin_coal_cleat_dfn", "plugin_prefab_flaw"),
        required_phases=("WET_SWELLING",),
        lines=(
            "; Smooth radial seepage: uses table('sr_profile', r) if imported, else tanh transition 0.5*(1+tanh((r-r_front)/w))",
            "; Tensile-shear decoupled moisture weakening (default alpha_t=4.20 > alpha_c=3.20) + optional low-friction endcap & bond dispersion",
            "fish define _s3_moisture_weaken",
            "  local sr_max = math.max(0.0, math.min(1.0, {sr_pct} / 100.0))",
            "  local w_tr = math.max(1.0e-5, {front_width})",
            "  local t_ptr = table.find('sr_profile')",
            "  global mw_e_fac = math.max(0.10, math.exp(-{alpha_e} * sr_max))",
            "  global mw_c_fac = math.max(0.10, math.exp(-{alpha_c} * sr_max))",
            "  global mw_t_fac = math.max(0.10, math.exp(-{alpha_t} * sr_max))",
            "  loop foreach local cp contact.list('ball-ball')",
            "    local pos = contact.pos(cp)",
            "    local r_rad = math.sqrt(comp.x(pos) * comp.x(pos) + comp.{radial_axis_2}(pos) * comp.{radial_axis_2}(pos))",
            "    local sr_loc = sr_max",
            "    if t_ptr != null then",
            "      sr_loc = math.max(0.0, math.min(1.0, table('sr_profile', r_rad)))",
            "    else",
            "      if {r_front} > 0.0 then",
            "        local u_tr = math.max(-20.0, math.min(20.0, (r_rad - {r_front}) / w_tr))",
            "        sr_loc = sr_max / (1.0 + math.exp(-2.0 * u_tr))",
            "      endif",
            "    endif",
            "    if r_rad >= {r_front} then",
            "      contact.group(cp, 's3_moisture') = 'wet_zone'",
            "    else",
            "      contact.group(cp, 's3_moisture') = 'dry_core'",
            "    endif",
            "    if contact.model(cp) == 'smoothjoint' then",
            "      if {sj_alpha_k} > 0.0 then",
            "        local sj_k_fac = math.max(0.10, math.exp(-{sj_alpha_k} * sr_loc))",
            "        contact.prop(cp, 'sj_kn') = contact.prop(cp, 'sj_kn') * sj_k_fac",
            "        contact.prop(cp, 'sj_ks') = contact.prop(cp, 'sj_ks') * sj_k_fac",
            "      endif",
            "      if contact.prop(cp, 'sj_state') == 3 then",
            "        if {sj_alpha_c} > 0.0 then",
            "          local sj_c_fac = math.max(0.10, math.exp(-{sj_alpha_c} * sr_loc))",
            "          contact.prop(cp, 'sj_coh') = contact.prop(cp, 'sj_coh') * sj_c_fac",
            "        endif",
            "        if {sj_alpha_t} > 0.0 then",
            "          local sj_t_fac = math.max(0.10, math.exp(-{sj_alpha_t} * sr_loc))",
            "          contact.prop(cp, 'sj_ten') = contact.prop(cp, 'sj_ten') * sj_t_fac",
            "        endif",
            "      endif",
            "    else",
            "      local e_fac = math.max(0.10, math.exp(-{alpha_e} * sr_loc))",
            "      local c_fac = math.max(0.10, math.exp(-{alpha_c} * sr_loc))",
            "      local t_fac = math.max(0.10, math.exp(-{alpha_t} * sr_loc))",
            "      local disp_fac = 1.0",
            "      if {bond_cv} > 0.0 then",
            "        local h_phase = math.sin(comp.x(pos) * 731.3 + comp.y(pos) * 1193.7 + comp.z(pos) * 419.1)",
            "        disp_fac = math.max(0.35, math.min(1.65, 1.0 + {bond_cv} * h_phase))",
            "      endif",
            "      contact.prop(cp, 'kn') = contact.prop(cp, 'kn') * e_fac",
            "      contact.prop(cp, 'ks') = contact.prop(cp, 'ks') * e_fac",
            "      if contact.prop(cp, 'pb_state') == 3 then",
            "        contact.prop(cp, 'pb_kn') = contact.prop(cp, 'pb_kn') * e_fac",
            "        contact.prop(cp, 'pb_ks') = contact.prop(cp, 'pb_ks') * e_fac",
            "        contact.prop(cp, 'pb_coh') = contact.prop(cp, 'pb_coh') * c_fac * disp_fac",
            "        contact.prop(cp, 'pb_ten') = contact.prop(cp, 'pb_ten') * t_fac * disp_fac",
            "      endif",
            "    endif",
            "  end_loop",
            "  if {endcap_fric} >= 0.0 then",
            "    loop foreach local wcp contact.list('ball-facet')",
            "      contact.prop(wcp, 'fric') = {endcap_fric}",
            "    end_loop",
            "  endif",
            "end",
            "[_s3_moisture_weaken]",
        ),
    ),
    ("plugin_moisture_weakening", "flac3d"): S3PluginSpec(
        plugin_id="plugin_moisture_weakening",
        engine="flac3d",
        sub_phase=50,
        group_slot="s3_moisture",
        title="FLAC3D Smooth Radial Imbibition & Tensile-Shear Decoupled Weakening (M2 Bound)",
        fish_symbols=("_s3_moisture_weaken",),
        required_params=("sr_pct", "r_front", "alpha_e", "alpha_c", "alpha_t", "young_dry", "coh_dry", "ten_dry"),
        default_params={
            "sr_pct": 60.0,
            "r_front": 0.0,
            "front_width": 0.0025,
            "alpha_e": 1.80,
            "alpha_c": 3.20,
            "alpha_t": 4.20,
            "dp_kphi": 12.0e6,
            "dilation_ratio": 0.0,
            "sync_gp_extra": 1,
            "radial_axis_2": "y",
        },
        requires_after=("plugin_cavity_hole", "plugin_bedding_dip", "plugin_coal_cleat_dfn", "plugin_prefab_flaw"),
        required_phases=("WET_SWELLING",),
        lines=(
            "; Smooth radial seepage: uses table('sr_profile', r) if imported, else tanh transition 0.5*(1+tanh((r-r_front)/w))",
            "; Non-associated Drucker-Prager dilation (dilation_ratio*q_phi) + synced zone.extra & gp.extra for native 9.0 contours",
            "fish define _s3_moisture_weaken",
            "  local sr_max = math.max(0.0, math.min(1.0, {sr_pct} / 100.0))",
            "  local w_tr = math.max(1.0e-5, {front_width})",
            "  local t_ptr = table.find('sr_profile')",
            "  global mw_e_fac = math.max(0.10, math.exp(-{alpha_e} * sr_max))",
            "  global mw_c_fac = math.max(0.10, math.exp(-{alpha_c} * sr_max))",
            "  global mw_t_fac = math.max(0.10, math.exp(-{alpha_t} * sr_max))",
            "  loop foreach local zp zone.list",
            "    local pos = zone.pos(zp)",
            "    local r_rad = math.sqrt(comp.x(pos) * comp.x(pos) + comp.{radial_axis_2}(pos) * comp.{radial_axis_2}(pos))",
            "    local sr_loc = sr_max",
            "    if t_ptr != null then",
            "      sr_loc = math.max(0.0, math.min(1.0, table('sr_profile', r_rad)))",
            "    else",
            "      if {r_front} > 0.0 then",
            "        local u_tr = math.max(-20.0, math.min(20.0, (r_rad - {r_front}) / w_tr))",
            "        sr_loc = sr_max / (1.0 + math.exp(-2.0 * u_tr))",
            "      endif",
            "    endif",
            "    local e_fac = math.max(0.10, math.exp(-{alpha_e} * sr_loc))",
            "    zone.extra(zp, 1) = sr_loc",
            "    zone.extra(zp, 2) = e_fac * {young_dry} * 1.0e-9",
            "    if r_rad >= {r_front} then",
            "      zone.group(zp, 's3_moisture') = 'wet_zone'",
            "    else",
            "      zone.group(zp, 's3_moisture') = 'dry_core'",
            "    endif",
            "    if zone.model(zp) != 'null' then",
            "      local c_fac = math.max(0.10, math.exp(-{alpha_c} * sr_loc))",
            "      local t_fac = math.max(0.10, math.exp(-{alpha_t} * sr_loc))",
            "      zone.prop(zp, 'young') = e_fac * {young_dry}",
            "      if zone.model(zp) == 'drucker-prager' then",
            "        local k_loc = c_fac * {dp_kphi}",
            "        local q_loc = zone.prop(zp, 'friction-drucker')",
            "        local t_loc = t_fac * {ten_dry}",
            "        if q_loc > 1.0e-9 then",
            "          t_loc = math.min(t_loc, 0.99 * k_loc / q_loc)",
            "        endif",
            "        zone.prop(zp, 'cohesion-drucker') = k_loc",
            "        zone.prop(zp, 'tension') = t_loc",
            "        if {dilation_ratio} >= 0.0 then",
            "          zone.prop(zp, 'dilation-drucker') = {dilation_ratio} * q_loc",
            "        endif",
            "      else",
            "        zone.prop(zp, 'cohesion') = c_fac * {coh_dry}",
            "        zone.prop(zp, 'tension') = t_fac * {ten_dry}",
            "      endif",
            "    endif",
            "  end_loop",
            "  if {sync_gp_extra} > 0 then",
            "    loop foreach local p_gp gp.list",
            "      local gpos = gp.pos(p_gp)",
            "      local gr = math.sqrt(comp.x(gpos) * comp.x(gpos) + comp.{radial_axis_2}(gpos) * comp.{radial_axis_2}(gpos))",
            "      local gsr = sr_max",
            "      if t_ptr != null then",
            "        gsr = math.max(0.0, math.min(1.0, table('sr_profile', gr)))",
            "      else",
            "        if {r_front} > 0.0 then",
            "          local gu = math.max(-20.0, math.min(20.0, (gr - {r_front}) / w_tr))",
            "          gsr = sr_max / (1.0 + math.exp(-2.0 * gu))",
            "        endif",
            "      endif",
            "      local ge_fac = math.max(0.10, math.exp(-{alpha_e} * gsr))",
            "      gp.extra(p_gp, 1) = gsr",
            "      gp.extra(p_gp, 2) = ge_fac * {young_dry} * 1.0e-9",
            "    end_loop",
            "  endif",
            "end",
            "[_s3_moisture_weaken]",
        ),
    ),
}


from .s3_coal_dfn_plugins import build_coal_dfn_plugins as _build_coal_dfn_plugins

S3_PLUGIN_REGISTRY.update(_build_coal_dfn_plugins(S3PluginSpec))

def get_s3_plugin(plugin_id: str, engine: str, *, custom_plugins: Sequence[S3PluginSpec] = ()) -> S3PluginSpec:
    eng = (engine or "").strip().lower()
    for cp in custom_plugins:
        if cp.plugin_id == plugin_id and cp.engine == eng:
            return cp
    key = (plugin_id, eng)
    if key not in S3_PLUGIN_REGISTRY:
        raise S3CompositionError(f"Unknown S3 plugin {plugin_id!r} for engine {eng!r}")
    return S3_PLUGIN_REGISTRY[key]


def extract_handoff_s3_bindings(
    handoff: dict[str, Any] | None,
    theory_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Bind M2 theory_to_sim_handoff.json & theory_spec equations/constants into S3 parameter overrides."""
    eq_ids: list[str] = []
    param_overrides: dict[str, Any] = {}
    s3_reasons: list[str] = []

    if isinstance(theory_spec, dict):
        for eq in theory_spec.get("equations") or []:
            if isinstance(eq, dict) and eq.get("eq_id"):
                eq_ids.append(str(eq["eq_id"]))
        consts = theory_spec.get("constants") or {}
        if isinstance(consts, dict):
            if "K_sand" in consts and "G_sand" in consts:
                k_gpa = float(consts["K_sand"])
                g_gpa = float(consts["G_sand"])
                e_pa = (9.0 * k_gpa * g_gpa / (3.0 * k_gpa + g_gpa)) * 1e9
                nu = (3.0 * k_gpa - 2.0 * g_gpa) / (2.0 * (3.0 * k_gpa + g_gpa))
                param_overrides["young_dry"] = round(e_pa, 2)
                param_overrides["poisson"] = round(nu, 4)
            for k in ("alpha_e", "alpha_c", "alpha_t", "sj_alpha_t", "sj_alpha_c", "sj_alpha_k"):
                if k in consts and isinstance(consts[k], (int, float)):
                    param_overrides[k] = float(consts[k])

    if isinstance(handoff, dict):
        slots = handoff.get("slots") or {}
        for item in slots.get("S3_field_or_defect_plugin") or []:
            if isinstance(item, dict) and item.get("param"):
                s3_reasons.append(f"M2 handoff S3 binding: {item['param']} (tier={item.get('tier', '?')})")
        tab_refs = handoff.get("theory_tab_refs") or {}
        if tab_refs:
            s3_reasons.append(f"M2 theory_tab_refs={sorted(tab_refs.keys())}")
        if handoff.get("case_id") and not eq_ids:
            eq_ids.extend(sorted(tab_refs.keys()))

    return {
        "eq_ids": sorted(set(eq_ids)),
        "param_overrides": param_overrides,
        "selection_reasons": s3_reasons,
    }


def resolve_and_validate_s3_plugins(
    engine: str,
    plugin_ids: Sequence[str],
    *,
    custom_plugins: Sequence[S3PluginSpec] = (),
) -> list[S3PluginSpec]:
    """A1: Topologically sort S3 plugins by (sub_phase, plugin_id) and enforce slot/symbol/order invariants."""
    dedup_ids: list[str] = []
    seen_ids: set[str] = set()
    for pid in plugin_ids:
        p = str(pid).strip()
        if not p or p in seen_ids:
            continue
        seen_ids.add(p)
        dedup_ids.append(p)

    specs = [get_s3_plugin(pid, engine, custom_plugins=custom_plugins) for pid in dedup_ids]
    ordered = sorted(specs, key=lambda sp: (sp.sub_phase, sp.plugin_id))

    used_slots: dict[str, str] = {}
    used_fish: dict[str, str] = {}
    used_dfns: dict[str, str] = {}
    pos = {sp.plugin_id: idx for idx, sp in enumerate(ordered)}

    for idx, sp in enumerate(ordered):
        if sp.group_slot in used_slots:
            raise S3CompositionError(
                f"GROUP_SLOT_COLLISION: {sp.plugin_id} collides with {used_slots[sp.group_slot]} on slot {sp.group_slot!r}"
            )
        used_slots[sp.group_slot] = sp.plugin_id
        for fn in sp.fish_symbols:
            if fn in used_fish:
                raise S3CompositionError(
                    f"FISH_SYMBOL_COLLISION: {sp.plugin_id} collides with {used_fish[fn]} on FISH symbol {fn!r}"
                )
            used_fish[fn] = sp.plugin_id
        for dn in sp.dfn_names:
            if dn in used_dfns:
                raise S3CompositionError(
                    f"DFN_NAME_COLLISION: {sp.plugin_id} collides with {used_dfns[dn]} on DFN {dn!r}"
                )
            used_dfns[dn] = sp.plugin_id
        for dep in sp.requires_after:
            if dep in pos and idx <= pos[dep]:
                raise S3CompositionError(
                    f"S3_ORDER_INVARIANT_VIOLATION: {sp.plugin_id} (sub_phase={sp.sub_phase}) must execute AFTER {dep}"
                )
    return ordered


def list_s3_plugins() -> list[dict[str, Any]]:
    return [S3_PLUGIN_REGISTRY[k].to_catalog_summary() for k in sorted(S3_PLUGIN_REGISTRY)]
