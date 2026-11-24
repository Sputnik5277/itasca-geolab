"""Itasca Built-in Modeling Recipes & Template Generators (Plug-and-Play).

=== MANIFEST (FIXED ENTRY FOR AI AGENTS & SIMULATION SCRIPTS) ===
1. build_custom_fish_contact_model(emod=1e9, krat=2.5, fric=0.2, model_symbol="customLinear") -> str
   Generates a full 4-step production-ready FISH contact model template (property index caching,
   multithreaded operator with Coulomb slip, contact_create stiffness/timestep callback, CMAT binding).
2. build_event_moving_boundary(target_group="table", racket_group="player1", ball_id=1) -> str
   Generates a full event-driven collision & moving boundary template (group-based facet filtering,
   contact_activated impact detection, contact_delete rebound parabolic prediction & wall kinematic update).
================================================================
"""

from __future__ import annotations


def build_custom_fish_contact_model(
    emod: float = 1.0e9,
    krat: float = 2.5,
    fric: float = 0.2,
    model_symbol: str = "customLinear",
) -> str:
    """Generate a clean, multithreaded FISH contact model boilerplate from zero."""
    code = f"""; =============================================================================
; Plug-and-Play Reusable Template: Custom FISH Contact Model
; Architecture: Pre-index -> Multithreaded Operator -> Callback Registration -> CMAT Default
; =============================================================================
model new
model large-strain on
model random 10001

; [Step 1: Material & Property Indices Pre-lookup - O(1) Memory Access]
[emod = {emod}]
[krat = {krat}]
[fric = {fric}]

[forceInd  = contact.model.prop.index("fish", "force")]
[stifftInd = contact.model.prop.index("fish", "stifft")]
[stiffaInd = contact.model.prop.index("fish", "stiffa")]
[rgapInd   = contact.model.prop.index("fish", "rgap")]
[symbolInd = contact.model.prop.index("fish", "symbol")]

; [Step 2: Multithreaded Contact Operator - Local Coordinate Mechanics]
fish operator {model_symbol}(c, delDisp, timeStep)
    local curForce = contact.prop(c, forceInd)
    local kn = contact.extra(c, 1)
    local ks = contact.extra(c, 2)
    
    ; Transform incremental displacement to contact local frame (x=normal, y,z=shear)
    local ddisp = contact.to.local(c, delDisp)
    
    ; Normal Hookean spring (compression negative; tension truncated to 0)
    local fn = curForce.x - kn * ddisp.x
    if fn > 0.0
        fn = 0.0
    endif
    
    ; Shear spring with Coulomb friction slip limit
    local fs_y = curForce.y - ks * ddisp.y
    local fs_z = curForce.z - ks * ddisp.z
    local fs_mag = math.sqrt(fs_y * fs_y + fs_z * fs_z)
    local max_fs = fric * math.abs(fn)
    
    if fs_mag > max_fs and fs_mag > 0.0
        local ratio = max_fs / fs_mag
        fs_y = fs_y * ratio
        fs_z = fs_z * ratio
    endif
    
    ; CRITICAL: Must write force back to contact pointer in local frame
    contact.prop(c, forceInd) = vector(fn, fs_y, fs_z)
end

; [Step 3: Topology Callback - Stiffness & Critical Timestep Calculation]
fish define catchContact(c)
    local rsum = 0.0
    local rsq = 0.0
    if type.pointer.id(c) == contact.typeid('ball-ball')
        local rad1 = ball.rad(contact.end1(c))
        local rad2 = ball.rad(contact.end2(c))
        rsum = rad1 + rad2
        rsq = 1.0 / math.min(rad1, rad2)
    endif
    if type.pointer.id(c) == contact.typeid('ball-facet')
        local r1 = ball.rad(contact.end1(c))
        rsum = r1
        rsq = 1.0 / r1
    endif
    
    local kn = math.pi() * emod / (rsq * rsq * rsum)
    local ks = 0.0
    if krat > 0.0
        ks = kn / krat
    endif
    
    ; 1. Supply effective stiffness to solver for automatic timestep calculation
    contact.prop(c, stifftInd) = vector(kn, ks)
    contact.prop(c, stiffaInd) = vector(0, 0, 0)
    contact.prop(c, symbolInd) = "{model_symbol}"
    ; 2. Cache stiffness in extra variables for zero-overhead operator access
    contact.extra(c, 1) = kn
    contact.extra(c, 2) = ks
end

; [Step 4: Assembly & Registration Order]
; (1) Generate particles / boundaries
model domain extent -10.0 10.0
wall generate box -5.0 5.0
model gravity 0 0 -9.81
ball generate number 50 radius 0.8 1.2 box -5.0 5.0
ball attribute density 2500 damp 0.7

; (2) Bind default CMAT to fish model for all subsequent contacts
contact cmat default model fish

; (3) Register callback to hook every newly created contact
fish callback add catchContact event contact_create

; (4) Solve with convergence monitoring
model history name 'aratio' mechanical ratio-average
model solve
model save 'final'
"""
    return code


def build_event_moving_boundary(
    target_group: str = "table",
    racket_group: str = "player1",
    ball_id: int = 1,
) -> str:
    """Generate a clean, event-driven collision & moving boundary template."""
    code = f"""; =============================================================================
; Plug-and-Play Reusable Template: Event-Driven Dynamic Collision & Moving Boundary
; Architecture: Group Filtering -> contact_activated / contact_delete Callbacks -> Kinematic Update
; =============================================================================
model new
model large-strain on
model domain extent -2 2 condition destroy
model gravity 0 0 -9.81

; [Step 1: Geometry & Group Anchoring - Groups are the SOLE handle for callbacks]
; Example: generate target barrier and movable interceptor
wall generate group '{target_group}' polygon (-1,-0.5,0) (-1,0.5,0) (1,-0.5,0) (1,0.5,0)
wall generate group '{racket_group}' disk dip 90 dip-direction 90 position (-1.0, 0.0, 0.3) radius 0.1

; [Step 2: Particle Generation with Trajectory Tracing]
ball create id {ball_id} radius 0.01 position (0.9, 0.0, 0.3)
ball trace id {ball_id}
ball attribute density 10 velocity-x -3.0 velocity-z 1.5

contact cmat default type ball-facet model linear property kn 1e6 ks 1e6 fric 0.01

; [Step 3: Event Callback 1 - contact_activated for Impact / Fault Detection]
; Triggered at the EXACT moment contact becomes active (first penetration)
fish define on_impact(arr)
    local ct = arr(1)
    ; Identify collided wall through facet ownership
    local w = wall.facet.wall(contact.end2(ct))
    if wall.group(w) == "net"
        io.out("Net impact detected! Killing ball velocity...")
        local bp = ball.find({ball_id})
        ball.vel(bp, 1) = 0.0
        ball.vel(bp, 3) = 0.0
    endif
end

; [Step 4: Event Callback 2 - contact_delete for Rebound & Kinematic Target Update]
; Triggered at the EXACT moment of separation (velocity already flipped to upward rebound)
fish define on_rebound(ct)
    local w = wall.facet.wall(contact.end2(ct))
    if wall.group(w) == "{target_group}"
        ; Extract rebound state to solve parabolic trajectory
        local bp = ball.find({ball_id})
        local vx = ball.vel.x(bp)
        local vz = ball.vel.z(bp)
        local x0 = ball.pos.x(bp)
        local z0 = ball.pos.z(bp)
        
        ; Time to reach interceptor position
        local target_x = -1.0
        local dx = target_x - x0
        if vx != 0.0
            local dt_travel = dx / vx
            local z_pred = vz * dt_travel - 0.5 * 9.81 * (dt_travel ^ 2.0)
            
            ; Kinematically translate movable interceptor
            local wp = wall.find(7)  ; movable interceptor ID
            wall.pos.z(wp) = z_pred + z0
        endif
    endif
end

; [Step 5: Register Callbacks to Event Hooks & Solve]
fish callback add on_impact event contact_activated
fish callback add on_rebound event contact_delete

model solve time 1.0
model save 'rebound_final'
"""
    return code


def build_tunnel_excavation_template(
    dxf_file: str = "tunnel.dxf",
    sxx: float = -40.0e6,
    syy: float = -30.0e6,
    szz: float = -10.0e6,
    emod: float = 50.0e9,
    pois: float = 0.25,
    dfn_count: int = 10000,
) -> str:
    """Generate production-ready Tunnel BBM excavation & 3D stress relief boilerplate."""
    code = f"""; =============================================================================
; Plug-and-Play Reusable Template: Tunnel BBM Excavation & 3D Deconfinement
; Architecture: CAD DXF Cut -> DFN Jointing -> Weibull In-situ Stress -> Ramp Unloading
; =============================================================================
model new
model random 10000
model domain extent -25 25 -10 25 -25 25

; [Step 1: CAD Tunnel Section Import & RBlock Meshing]
geometry set 'blocks'
geometry generate box -20 20 -5 20 -20 20
geometry fill 0.5
rblock construct from-geometry 'blocks' maximum-edge 0.5 internal
geometry delete

geometry import '{dxf_file}'
fracture import from-geometry 'tunnel'
rblock cut fractures throughgoing sliver-remove false group-facets 'tunnel' slot 'tunnel'
rblock group 'tunnel' range geometry-space 'tunnel' count odd
fracture delete
geometry delete

; [Step 2: Natural Joint DFN Network Insertion]
fracture template create 'dfn-template' size power-law 3 size-limits 0.5 20
fracture generate dfn 'dfn1' template 'dfn-template' fracture-count {dfn_count}
rblock cut fractures throughgoing sliver-remove false group-facets 'cut' slot 'cut'
rblock dilate expand 1e-5 relative keep-inertial

; [Step 3: Weibull Heterogeneous Strength & In-situ Stress Balancing]
rblock contact-resolution update-area true accumulate-stress true facet-total 0.05 check-on-remap true
contact cmat default model subspringnetwork method compute-stiffness emod {emod} poisson {pois}
model clean all
contact detection off type rblock-rblock

fish define WeibullDist(c, mean, sfac, lcohFac)
    local r = math.max(0.0001, math.min(0.9999, math.random.uniform))
    local ten = mean * (-1.0 * math.ln(1.0 - r)) ^ (1.0 / sfac)
    WeibullDist = ten
    contact.prop(c, 'sn_coh') = ten * lcohFac
end
contact property sn_ten WeibullDist 1.0e7 2.5 2.4

rblock tractions constant {sxx} {syy} {szz} 0 0 0
model solve elastic only ratio-average 1e-6 cycles 10 and
model solve ratio-average 1e-6 cycles 10 and
rblock attribute displacement 0 0 0

; [Step 4: Excavation Rounds with Smooth Ramp Stress Relief]
[rampCycles = 1000]
[preCycles = 500]
fish define computeFactor(rb, cyc)
    computeFactor = 1.0
    if cyc > preCycles
        computeFactor = 0.0
        local num = cyc - preCycles
        if num <= rampCycles
            computeFactor = 1.0 - num / rampCycles
        endif
    endif
end

; Round 1 Excavation
rblock delete range group 'tunnel' position-y -5 -3
rblock facet apply unbalanced computeFactor range group 'support=s1'
model update-interval 100
model solve ratio-average 1e-6 cycles [preCycles + rampCycles] and
model save 'excavate1'
"""
    return code


MODELING_CATALOG_URI = "itasca://recipes/modeling"
MODELING_RECIPE_TEMPLATE = "itasca://recipes/modeling/{recipe_name}"

RECIPES: dict[str, dict[str, object]] = {
    "custom_fish_contact_model": {
        "name": "custom_fish_contact_model",
        "title": "Multithreaded FISH Contact Model & Stiffness Callback",
        "callbacks": ["fish operator customLinear", "fish callback add catchContact event contact_create"],
        "defaults": {"emod": 1.0e9, "krat": 2.5, "fric": 0.2, "model_symbol": "customLinear"},
        "builder": build_custom_fish_contact_model,
    },
    "event_moving_boundary": {
        "name": "event_moving_boundary",
        "title": "Event-Driven Dynamic Collision & Moving Boundary",
        "callbacks": ["fish callback add on_impact event contact_activated", "fish callback add on_rebound event contact_delete"],
        "defaults": {"target_group": "table", "racket_group": "player1", "ball_id": 1},
        "builder": build_event_moving_boundary,
    },
    "tunnel_excavation_template": {
        "name": "tunnel_excavation_template",
        "title": "Tunnel BBM Excavation, DFN Jointing & Smooth Ramp Deconfinement",
        "callbacks": ["fish define WeibullDist", "fish define computeFactor"],
        "defaults": {
            "dxf_file": "tunnel.dxf",
            "sxx": -40.0e6,
            "syy": -30.0e6,
            "szz": -10.0e6,
            "emod": 50.0e9,
            "pois": 0.25,
            "dfn_count": 10000,
        },
        "builder": build_tunnel_excavation_template,
    },
}


def list_modeling_recipes() -> dict[str, object]:
    """Return catalog metadata for all built-in FISH callback and modeling templates."""
    return {
        "uri": MODELING_CATALOG_URI,
        "count": len(RECIPES),
        "recipes": [
            {
                "name": spec["name"],
                "uri": f"itasca://recipes/modeling/{spec['name']}",
                "title": spec["title"],
                "callbacks": list(spec["callbacks"]),  # type: ignore[arg-type]
                "defaults": dict(spec["defaults"]),  # type: ignore[arg-type]
            }
            for spec in RECIPES.values()
        ],
    }


def read_modeling_recipe(recipe_name: str) -> dict[str, object]:
    """Read one built-in FISH callback / modeling template by name."""
    key = (recipe_name or "").strip()
    spec = RECIPES.get(key)
    if spec is None:
        raise ValueError(f"Unknown modeling recipe {recipe_name!r}; allowed: {sorted(RECIPES)}")
    builder = spec["builder"]
    code = builder() if callable(builder) else ""
    return {
        "name": spec["name"],
        "uri": f"itasca://recipes/modeling/{spec['name']}",
        "title": spec["title"],
        "callbacks": list(spec["callbacks"]),  # type: ignore[arg-type]
        "defaults": dict(spec["defaults"]),  # type: ignore[arg-type]
        "code": code,
    }


def register_resources(mcp: object) -> None:
    """Register the modeling recipe catalog and template resources on a FastMCP server."""
    resource = getattr(mcp, "resource", None)
    if not callable(resource):
        return

    @resource(
        MODELING_CATALOG_URI,
        name="itasca_modeling_recipes_catalog",
        description="Index of built-in FISH operator/callback and BBM excavation modeling templates.",
    )
    def _catalog() -> dict[str, object]:
        return list_modeling_recipes()

    @resource(
        MODELING_RECIPE_TEMPLATE,
        name="itasca_modeling_recipe",
        description="Read a plug-and-play FISH callback or constitutive modeling template by name.",
    )
    def _recipe(recipe_name: str) -> dict[str, object]:
        return read_modeling_recipe(recipe_name)


