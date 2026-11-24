"""rockslide render recipe.

Extracted from the former monolithic gui_diag_recipes.py on 2026-11-07 so that
adding or editing one case no longer invalidates the reviewed pins of every
other case. The function body is unchanged; only its module location moved.
"""
from __future__ import annotations

def diag_rockslide_velocity_3d(
    it,
    plot_name: str,
    center: tuple[float, float, float],
    eye: tuple[float, float, float],
    title: str,
    out_png: str | None = None,
    size: tuple[int, int] = (2400, 1600),
    settings_source: str | None = None,
    speed_max: float = 75.0,
) -> dict:
    """Create a native velocity view; never cycle, solve or alter model physics.

    The name must be unused. A missing plot or invalid command is propagated to
    the caller so a receipt cannot claim a successful export after a failure.
    Image legibility still requires a separate visual review.
    """
    cmds = [
        f"plot create '{plot_name}'",
        f"plot '{plot_name}' background 'white'",
        f"plot '{plot_name}' item create wall",
        f"plot '{plot_name}' item create rblock",
        f"plot '{plot_name}' item modify 2 color-by vector-attribute 'velocity' quantity mag",
        f"plot '{plot_name}' item modify 1 color-by text-attribute 'name'",
        f"plot '{plot_name}' item modify 1 display 'slide_mountain' true 'box' false",
        f"plot '{plot_name}' item modify 1 color-options named colors global off clear label 'slide_mountain' active on color 'lightgray'",
        f"plot '{plot_name}' item modify 1 shape facet polygons outline active off",
        f"plot '{plot_name}' item modify 1 legend active off",
        f"plot '{plot_name}' item modify 2 color-options scaled minimum 0 maximum {speed_max} interval {speed_max / 5}",
        f"plot '{plot_name}' item modify 2 legend title text '{title} | 速度 (m/s)' family 'Microsoft YaHei' size 40",
        f"plot '{plot_name}' item modify 2 legend count active off scaled labels size 34 family 'Microsoft YaHei'",
        f"plot '{plot_name}' title active false",
        f"plot '{plot_name}' title-job active false",
        f"plot '{plot_name}' view center ({center[0]},{center[1]},{center[2]})",
        f"plot '{plot_name}' view eye ({eye[0]},{eye[1]},{eye[2]})",
    ]
    if settings_source:
        # Copy only the native camera; retain the uncluttered diagnostic items.
        cmds.insert(1, f"plot '{settings_source}' copy '{plot_name}' settings")
    if out_png:
        cmds.append(
            f"plot '{plot_name}' export bitmap filename '{out_png}' size {size[0]} {size[1]}"
        )
    for cmd in cmds:
        it.command(cmd)
    return {"recipe": "diag_rockslide_velocity_3d", "plot": plot_name, "png": out_png}

# rockslide is the one case whose composition depends on the model: the detail
# and closeup cameras are computed from the block cloud, and the official plot
# differs between the settle stage and the collapse stages.
FIGURES = [('slope', 'official', '速度 (m/s)')]


def figures(stage):
    source = ('slope' if stage == 'settle'
              else ('Perspective_20' if stage in ('collapse-20', 'collapse-30')
                    else 'Perspective_10'))
    return [(source, 'official', '速度 (m/s)')]


def pre_figures(it, diag, stage, evidence, row):
    """Three computed diagnostic views, exported before the official copy."""
    import numpy as np
    pos = np.array([tuple(b.pos()) for b in it.rblock.list()])
    center = pos.mean(axis=0)
    cells = np.floor(pos / 40).astype(int)
    _, inverse, counts = np.unique(cells, axis=0, return_inverse=True, return_counts=True)
    dense = pos[inverse == int(np.argmax(counts))].mean(axis=0)
    views = [
        ('overview-cn', (-47.756666, 254.87903, 264.65724), (1647.9642, -1434.9183, 268.76712), 'slope'),
        ('detail-cn', tuple(center), tuple(center + [150, -200, 130]), None),
        ('blocks-closeup-cn', tuple(dense), tuple(dense + [65, -85, 60]), None),
    ]
    for suffix, ctr, eye, settings in views:
        name = '正式诊断 ' + suffix
        try:
            it.command(f"plot '{name}' delete")
        except Exception:
            pass
        target = (evidence / (stage + '-' + suffix + '.png')).as_posix()
        diag.diag_rockslide_velocity_3d(
            it, name, ctr, eye, stage, target,
            settings_source=settings,
            speed_max=0.01 if stage == 'settle' else 75.)
        # A scoped run inherits the previous exports of this stage before
        # pre_figures runs, so an unconditional append lists the same file twice
        # and closeout rejects the receipt for a duplicate export. The main loop
        # already guards its own appends this way; this hook has to match.
        if target not in row['exports']:
            row['exports'].append(target)


# rockslide/tunnelbbm draw by copying the official plot, so they share the
# generic recipe.
from .common import diag_official_copy  # noqa: E402  (after the case helpers)

RECIPE = diag_official_copy
