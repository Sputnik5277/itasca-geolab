"""pullout render recipe.

Extracted from the former monolithic gui_diag_recipes.py on 2026-11-07 so that
adding or editing one case no longer invalidates the reviewed pins of every
other case. The function body is unchanged; only its module location moved.

=== 2026-11-08 gap fill: the second official plot, 'Axial Force' ===

The project ships two spatial plots over the same assembly. 'Grout Stress' was
the only one this case drew; 'Axial Force' is the other. Decoded from
pullout.prj (HiddenPlots, PlotPage JSON):

  Axial Force  HiddenPlots  5 items - ball (plot type 1) + RBlock (item 2, bears
                 ContourName 'Axial Force') + one axes item (the decoder calls it
                 'unknown' because its only payload key is 'Axes'; it is a
                 coordinate triad and 'copy' inherits it configured) +
                 ball + RBlock (item 5, ContourName 'Displacement of Node').
                 Perspective camera eye (1.0002, -8.6628, -1.24), centre
                 (1.0002, -0.2498, -1.24).

It is drawn by copying the official page, so items 2 and 5 keep the official
contour bindings and legends. The only edits are transparent RBlocks (items 2
and 5 are the two RBlock items, the same positions as on 'Grout Stress'), so the
assembly does not hide the cable.

Which stage: 'pullout-ini' is cycle 0 with zero displacement, so item 5's
displacement contour would read all-zero and be one flat colour; the figure
therefore hangs on pullout1/2/3, where the pull has actually advanced. That is a
measured choice (``it.cycle()`` per stage), not a preference.
"""
from __future__ import annotations

def diag_pullout_grout(it, source, target, title, out_png, chinese=True, stage=None,
                      size=(2400, 1600)):
    """Grout-stress view of the pull test, built by copying the official plot.

    The official 'Grout Stress' project already ships two cable items that carry
    the contour configuration (ContourName "Grout Confinement" and "Grout
    Stress"). Copying that plot therefore keeps the real colour mapping; a
    freshly created structure-cable item has no such configuration and cannot be
    given one, because 'color-by' and 'contour' are both rejected on this item
    type and the keyword list printed by the engine is not usable either.

    The only change made here is the block transparency, so the cable is not
    hidden inside the opaque assembly. Item order on the official plot is
    1 axes, 2 RBlocks, 3 cable (grout confinement), 4 RBlocks, 5 cable (grout
    stress); the two RBlocks items are 2 and 4.
    """
    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass
    # The label is embedded in a single-quoted command, so it must not contain
    # an apostrophe (an apostrophe truncates the command).
    label = '锚索灌浆应力 (Pa)' if chinese else 'Cable grout stress (Pa)'
    cmds = [
        f"plot '{source}' copy '{target}'",
        f"plot '{target}' item modify 2 transparency 92",
        f"plot '{target}' item modify 4 transparency 92",
        f"plot '{target}' item modify 5 legend title text '{label}' family 'Microsoft YaHei' size 40",
        f"plot '{target}' item modify 5 legend active on",
        f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}",
    ]
    for command in cmds:
        it.command(command)
    return {"recipe": "diag_pullout_grout", "source": source, "png": out_png}

AXIAL_STAGES = ('pullout1', 'pullout2', 'pullout3')


def diag_pullout_axial(it, source, target, title, out_png, chinese=True, stage=None,
                       size=(2400, 1600)):
    """Copy the official 'Axial Force' page and change nothing about its items.

    The first attempt here raised items 2 and 5 to 92% transparency, copying the
    'Grout Stress' recipe's item numbers. That was wrong for THIS page: item order
    differs between the two official pages, and items 2/5 on 'Axial Force' are the
    two cable items (they carry ContourName 'Axial Force' and 'Displacement of
    Node'), so the render came out with invisible cables - an empty view with
    nothing but the axes and two legends.

    The official page is already configured for display: every item keeps its own
    contour binding and the blocks are already drawn see-through, so the faithful
    reproduction is a plain copy with no item edits at all.
    """
    # Measured, not guessed: 'plot <t> title text <s>' is accepted (it appears in
    # the log) but it does NOT land in the exported bitmap of this page, so the
    # en and cn files came out byte-identical. 'item modify <i> legend title text'
    # is the route this case already uses on the copied 'Grout Stress' page for
    # its cable item, and item 2 here is the same kind of cable item, so the cn
    # figure localises its axial-force legend through it. The en figure keeps the
    # official caption untouched, so the pair differs by a real, rendered Chinese
    # caption rather than by a file name.
    label_cn = '锚索轴力 单位 N'
    try:
        it.command(f"plot '{target}' delete")
    except Exception:  # noqa: BLE001
        pass
    it.command(f"plot '{source}' copy '{target}'")
    it.command(f"plot '{target}' background 'white'")
    localised = None
    if chinese:
        # Item 2 is the cable item that carries ContourName 'Axial Force' and is
        # the same kind of item this case already captions on 'Grout Stress'. Each
        # attempt is caught so an unsupported keyword cannot abort the render.
        for item in (2, 1, 5):
            try:
                it.command(f"plot '{target}' item modify {item} legend title text '{label_cn}' "
                           "family 'Microsoft YaHei' size 40")
                it.command(f"plot '{target}' item modify {item} legend active on")
                localised = 'legend item %d: %s' % (item, label_cn)
                break
            except Exception:  # noqa: BLE001
                continue
    it.command(f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}")
    return {"recipe": "diag_pullout_axial", "source": source, "png": out_png,
            "stage": stage, "chinese": chinese, "cn_localised": localised}


def diag_pullout(it, source, target, title, out_png, chinese=True, stage=None,
                 size=(2400, 1600)):
    """Dispatch on the source plot; one exported name keeps the pin set stable."""
    if source == 'Axial Force':
        return diag_pullout_axial(it, source, target, title, out_png,
                                  chinese=chinese, stage=stage, size=size)
    if source in HISTORY_PLOTS:
        return diag_pullout_history(it, source, target, title, out_png,
                                    chinese=chinese, stage=stage, size=size)
    return diag_pullout_grout(it, source, target, title, out_png,
                              chinese=chinese, stage=stage, size=size)


FIGURES = [('Grout Stress', 'grout', 'grout stress / cable axial force')]
AXIAL_FIGURE = ('Axial Force', 'axial', 'cable axial force / node displacement')


def figures(stage):
    """Figure plan: spatial grout + axial views, plus the two official history curves."""
    return _figures(stage)


# Entry point used by case_render.
RECIPE = diag_pullout


# === 2026-11-08 second gap fill: the two official history curves ===
#
# The audit found that two of the project's four official plots had never been
# drawn: 'Grout Stress History' and 'Force History'. Both are single-item charts
# over the same physical quantity the spatial pages show, so they are COPIED by
# name (composition, series colours, and the hard-coded Y limits all come from the
# official PlotPage).
#
# Decoded from pullout.prj (HiddenPlots, PlotPage JSON):
#
#   Grout Stress History  1 chart, 2 series
#                         'grout stress'     alias 'Grout Stress Bottom' #ff0000
#                         'grout stress top' alias 'Grout Stress Top'    #0000ff
#                         X 'z-displacement of cable top node [m] '  fixed min 0, max auto
#                         Y 'Grout Stress [Pa]'                     -3.53e6 .. 0  FIXED
#   Force History         1 chart, 1 series
#                         'pull force' alias 'Pull Force' #ff0000
#                         X 'z-dsplacement of cable top node [m] '  fixed min 0, max auto
#                         Y 'Pull Force [N]'                         0 .. 3.0e5  FIXED
#
# Note the official X caption really does read 'z-dsplacement' (typo in the
# project). The en figure keeps it verbatim; the cn figure states the quantity in
# Chinese, so the typo never reaches a reader.
#
# Data check (2026-11-08, read-only probe): all four histories exist and grow
# stage by stage - pullout-ini 0 rows, pullout1 860, pullout3 1725 - so neither
# figure is hung off a stage without data. 'pullout-ini' is therefore excluded.

HISTORY_STAGES = ('pullout1', 'pullout2', 'pullout3')

HISTORY_PLOTS = {
    # official plot name -> (filename suffix, cn heading, cn x, cn y, en heading)
    'Grout Stress History': ('grout-history',
                             '灌浆应力随锚索顶端轴向位移的变化',
                             '横轴 锚索顶端轴向位移 单位 m',
                             '纵轴 灌浆应力 单位 Pa',
                             'Grout stress versus top-node axial displacement'),
    'Force History': ('force-history',
                      '拉拔力随锚索顶端轴向位移的变化',
                      '横轴 锚索顶端轴向位移 单位 m',
                      '纵轴 拉拔力 单位 N',
                      'Pull force versus top-node axial displacement'),
}


def diag_pullout_history(it, source, target, title, out_png, chinese=True, stage=None,
                         size=(2400, 1600)):
    """Copy one official history chart; localise the cn captions only."""
    if source not in HISTORY_PLOTS:
        raise ValueError('No history plot definition for ' + str(source))
    suffix, cn_head, cn_x, cn_y, en_head = HISTORY_PLOTS[source]
    heading = cn_head if chinese else en_head
    case_tag = '(Pullout ' + str(stage) + ') ' if stage else '(Pullout) '
    try:
        it.command(f"plot '{target}' delete")
    except Exception:  # noqa: BLE001 - a missing target is the normal case
        pass
    it.command(f"plot '{source}' copy '{target}'")
    commands = [
        f"plot '{target}' background 'white'",
        f"plot '{target}' legend active true placement right",
    ]
    if chinese:
        commands.extend([
            f"plot '{target}' item modify 1 axis-x label '{cn_x}'",
            f"plot '{target}' item modify 1 axis-y label '{cn_y}'",
        ])
        # The plot title alone never reaches the bitmap (measured on this build),
        # so the item legend carries the case/stage tag.
        for item in (1, 2):
            try:
                it.command(f"plot '{target}' item modify {item} legend title text "
                           f"'{case_tag}{cn_head}' family 'Microsoft YaHei' size 40")
            except Exception:  # noqa: BLE001
                continue
    else:
        try:
            it.command(f"plot '{target}' item modify 1 legend title text "
                       f"'{case_tag}{en_head}' family 'Microsoft YaHei' size 40")
        except Exception:  # noqa: BLE001
            pass
    commands.append(f"plot '{target}' export bitmap filename '{out_png}' "
                    f"size {size[0]} {size[1]}")
    for command in commands:
        it.command(command)
    return {"recipe": "diag_pullout_history", "source": source, "png": out_png,
            "stage": stage, "chinese": chinese}


HISTORY_FIGURES = [(name, HISTORY_PLOTS[name][0], HISTORY_PLOTS[name][4])
                   for name in HISTORY_PLOTS]


def _figures(stage):
    plan = list(FIGURES)
    if stage in AXIAL_STAGES:
        plan.append(AXIAL_FIGURE)
    if stage in HISTORY_STAGES:
        plan += HISTORY_FIGURES
    return plan
