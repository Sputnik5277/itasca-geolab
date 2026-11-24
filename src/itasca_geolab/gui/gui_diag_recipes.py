"""Itasca Built-in GUI Diagnostic Plot Recipes & Autoloop Ledger (Plug-and-Play).

=== MANIFEST (FIXED ENTRY FOR SCRIPTS & AGENTS — DO NOT REMOVE) ===
1. extract_prj_views(prj_path) -> dict
   Extract official Plot names, ViewExtent/EyePosition/ViewCenter, and Item trees from .prj.
2. diag_triplet_3d_front(it, plot_name, out_png_en, out_png_cn=None, dx=12.5, dist=35.5, xc=3.2)
   3D pure Front View (dip 0, roll 0, 99.8% height fill) side-by-side Ball / Contact / DFN diagnostic.
3. diag_contact_detail_2d(it, plot_name, extent_p1, extent_p2, out_png_en, out_png_cn=None, radius_val=0.2)
   2D zoomed-in micro-topology diagnostic (magenta smoothjoint + red linearpbond + green balls).
4. diag_rockslide_velocity_3d(it, plot_name, center, eye, title, out_png=None)
   Native wall/rblock velocity plot with Chinese SI legends; display only, no physics changes.
5. log_evolution_event(case_id, trigger_type, attempts, problem, machine_action, status="CANDIDATE")
   Append-only machine ledger writer (triggered ONLY when attempts > 2 or new GUI diagnostic pattern).
===================================================================

=== MODULE LAYOUT (changed 2026-11-07) ===
Case-specific recipes now live in ``recipes/<case>.py``. This module keeps the
generic helpers and re-exports every recipe so the registered render entries and
their pinned hashes keep working unchanged.

Why the split: the reviewed-pin manifest binds each case to this file, so while
every recipe lived here, adding or fixing ONE case changed the pin of ALL nine
cases. That turned a one-case edit into a nine-case re-review, and it burned
render budget on every iteration. With per-case modules, editing
``recipes/shearpull.py`` no longer touches any other case's pins.
===================================================================
"""

from __future__ import annotations

import re
from pathlib import Path

# The ledger path now lives in incident.py, which owns the lifecycle.

# --- per-case recipes, re-exported for backward compatibility ----------------
from ..recipes.common import diag_official_copy
from ..recipes.rockslide import diag_rockslide_velocity_3d
from ..recipes.buttress import diag_buttress_system, diag_buttress_contacts
from ..recipes.slidingwedge import diag_slidingwedge_system
from ..recipes.pullout import diag_pullout_grout
from ..recipes.arraystrength import diag_arraystrength_ball
from ..recipes.shearpull import diag_shearpull_system
from ..recipes.restitution import diag_restitution_system
from ..recipes.granulometry import diag_granulometry_psd

__all__ = [
    "extract_prj_views",
    "diag_triplet_3d_front",
    "diag_contact_detail_2d",
    "log_evolution_event",
    "diag_official_copy",
    "diag_rockslide_velocity_3d",
    "diag_buttress_system",
    "diag_buttress_contacts",
    "diag_slidingwedge_system",
    "diag_pullout_grout",
    "diag_arraystrength_ball",
    "diag_shearpull_system",
    "diag_restitution_system",
    "diag_granulometry_psd",
]


def extract_prj_views(prj_path: str | Path) -> dict:
    """Parse an official Itasca .prj file to extract camera views and plot items."""
    text = Path(prj_path).read_text(encoding="utf-8", errors="ignore")
    views = []
    for m in re.finditer(r'"Name"\s*:\s*"([^"]+)"', text):
        name = m.group(1)
        pos = m.start()
        window = text[max(0, pos - 2500) : min(len(text), pos + 1500)]
        if '"View"' in window or '"ViewExtent"' in window or '"EyePosition"' in window:
            ext = re.search(r'"ViewExtent"\s*:\s*\{([^}]+)\}', window)
            eye = re.search(r'"EyePosition"\s*:\s*\{([^}]+)\}', window)
            ctr = re.search(r'"ViewCenter"\s*:\s*\{([^}]+)\}', window)
            views.append({
                "plot_name": name,
                "view_extent": ext.group(1) if ext else None,
                "eye": eye.group(1) if eye else None,
                "center": ctr.group(1) if ctr else None,
            })
    return {"source": str(prj_path), "views": views}


def diag_triplet_3d_front(it, plot_name, out_png_en, out_png_cn=None, dx=12.5, dist=35.5, xc=3.2):
    """3D pure front view: Ball / Contact / DFN side by side, display only."""
    cmds = [
        f"plot '{plot_name}' delete",
    ]
    try:
        it.command(cmds[0])
    except Exception:
        pass
    for cmd in [
        f"plot create '{plot_name}'",
        f"plot '{plot_name}' background 'white'",
        f"plot '{plot_name}' item create ball",
        f"plot '{plot_name}' item create contact",
        f"plot '{plot_name}' item create dfn",
        f"plot '{plot_name}' view center ({xc},0,0)",
        f"plot '{plot_name}' view eye ({xc},-{dist},0)",
        f"plot '{plot_name}' view distance {dist}",
        f"plot '{plot_name}' export bitmap filename '{out_png_en}' size 2400 1600",
    ]:
        it.command(cmd)
    if out_png_cn:
        it.command(f"plot '{plot_name}' export bitmap filename '{out_png_cn}' size 2400 1600")
    return {"recipe": "diag_triplet_3d_front", "png": out_png_en}


def diag_contact_detail_2d(it, plot_name, extent_p1, extent_p2, out_png_en, out_png_cn=None, radius_val=0.2):
    """2D zoomed micro-topology diagnostic: smoothjoint + linearpbond + balls."""
    try:
        it.command(f"plot '{plot_name}' delete")
    except Exception:
        pass
    for cmd in [
        f"plot create '{plot_name}'",
        f"plot '{plot_name}' background 'white'",
        f"plot '{plot_name}' item create ball",
        f"plot '{plot_name}' item create contact",
        f"plot '{plot_name}' view extent ({extent_p1}) ({extent_p2})",
        f"plot '{plot_name}' export bitmap filename '{out_png_en}' size 2400 1600",
    ]:
        it.command(cmd)
    if out_png_cn:
        it.command(f"plot '{plot_name}' export bitmap filename '{out_png_cn}' size 2400 1600")
    return {"recipe": "diag_contact_detail_2d", "png": out_png_en}


def log_evolution_event(case_id, trigger_type, attempts, problem, machine_action, status="CANDIDATE"):
    """Append-only machine ledger writer (legacy signature).

    Kept for the documented MANIFEST entry, but now delegates to
    ``incident.record_incident`` so there is ONE ledger with one lifecycle. The
    old version accepted any ``status`` string, which let a caller write
    'ADOPTED' with no human in the loop; the new path always lands in CANDIDATE
    and requires ``incident.promote`` (with a named reviewer) to move on.

    ``status`` is accepted only for backward compatibility and must be the
    default; anything else raises.
    """
    from itasca_geolab.incident import record_incident

    if status != "CANDIDATE":
        raise ValueError(
            "log_evolution_event can only write CANDIDATE; "
            "use incident.promote(...) with a named reviewer to advance an incident"
        )
    return record_incident(
        case_id=case_id,
        trigger_type=trigger_type,
        problem=problem,
        machine_action=machine_action,
        attempts=attempts,
    )
