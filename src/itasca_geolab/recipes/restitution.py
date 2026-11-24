"""restitution render recipe.

Two drawing paths, because the case has two kinds of official figure:

  * the drop-test overview - the official project ships an empty ``Plot06``
    (no plot items at all), so there is no official composition to copy; that
    view is a DECLARED SUPPLEMENT built from the restored state, following the
    manual's Figure 1 (two rows of balls seen from the side, coloured by
    velocity magnitude).
  * the three official curve plots - COPIED by name, so their composition is
    the official one by construction.

Per-case module (2026-11-07 split): editing this file cannot invalidate another
case's reviewed pins.

=== ONE exported drawing function, on purpose ===

``case_render`` resolves a recipe by NAME against ``gui_diag_recipes`` and calls
``getattr(diag, name)``. The forwarding layer ``gui_diag_recipes.py`` is pinned
by every case, so adding a second exported name there would invalidate the
reviewed pins of the other twelve cases - exactly the coupling the per-case
module split was meant to end (case-loop rule 16). This case therefore keeps the
single name it already had and dispatches on ``source`` inside it:

    source == 'system'  -> the overview supplement
    otherwise           -> a copy of the official chart plot of that name

Both paths are documented below; neither is hidden behind the other.

Official plots decoded from ``Restitution.prj`` (HiddenPlots, PlotPage JSON):

  rest_coeff  HiddenPlots  1 item - chart-table, 3 series
                            "dp_mode 0" #00ffff solid / "dp_mode 1" #2e8b56 solid /
                            "analytical" #ff0000 dashed, Line.Width 2 each,
                            X "Critical Damping Ratio [-]", Y "Restitution Coefficient [-]",
                            both axes automatic (no fixed limits), no plot title
  dp_mode0    HiddenPlots  1 item - chart-history, 16 series (history IDs 1..16),
                            Vs "100", X "Mechanical Age [time]", Y "Z-Position [length]",
                            16 distinct legend colours
  dp_mode1    HiddenPlots  1 item - chart-history, 16 series (history IDs 17..32), same axes
  system      HiddenPlots  2 items (geometry, ball) - the official overview
  Plot05      HiddenPlots  0 items - empty
  Plot06      Plots        0 items - empty

The manual's figures are: Fig 1 system, Fig 2 dp_mode 0 histories, Fig 3 dp_mode 1
histories, Fig 4 restitution-versus-damping table, Fig 5 the same table with the
timestep fixed. Figures 2-5 need the FISH tables written by ``make_tables``,
which runs after each solve, so they exist only in the ``final`` and
``final-dtfix`` states. The ``ini`` state has no tables at all: attaching a
chart there yields an empty chart, which is why ``figures('ini')`` lists the
overview only.

Engine facts pinned on the live PFC3D 9.00.184 build (2026-11-08):
  * ``plot '<official>' copy '<target>'`` copies the whole PlotPage, including
    the chart's series bindings, colours and line styles.
  * For a copied chart, item index 1 is the chart itself (the plot also carries
    a Legend item).
  * ``item modify 1 axis-x label`` / ``axis-y label`` accept Chinese text.
  * ``plot '<t>' title text '<s>'`` works; bare ``plot '<t>' title '<s>'`` is
    rejected. RestoreOnly also refuses ';', '[' and ']' anywhere in a command,
    so no caption may carry a bracket - the official '[-]' axis suffixes become
    '无量纲' in the cn figures.
"""
from __future__ import annotations


def _overview(it, source, target, out_png, chinese, size):
    """Drop-test system view: 32 balls coloured by velocity magnitude.

    Item 1 is the ball item; the legend names the displayed quantity and unit.
    """
    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass
    label = '球体速度大小 (m/s)' if chinese else 'Ball velocity magnitude (m/s)'
    cmds = [
        f"plot create '{target}'",
        f"plot '{target}' clear",
        f"plot '{target}' background 'white'",
        f"plot '{target}' legend active true placement right",
        f"plot '{target}' item create ball color-by vector-attribute 'velocity' quantity mag "
        f"color-options scaled ramp rainbow minimum automatic maximum automatic legend active on",
        f"plot '{target}' item modify 1 legend title text '{label}' family 'Microsoft YaHei' size 40",
        f"plot '{target}' item modify 1 legend scaled labels active on size 34 labels-maximum 6",
        f"plot '{target}' view center (0.8,0.15,0.5)",
        f"plot '{target}' view eye (0.8,-3.2,0.9)",
        f"plot '{target}' view distance 3.6",
        f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}",
    ]
    for command in cmds:
        it.command(command)
    return label


# Official chart plot name -> (filename suffix, cn heading, cn x caption, cn y caption).
# The en figure keeps the official English captions verbatim; only the cn one is
# localised, and no caption carries a bracket because RestoreOnly refuses them.
CHARTS = {
    'rest_coeff': ('rest-coeff',
                   '恢复系数随临界阻尼比的变化',
                   '横轴 临界阻尼比 无量纲',
                   '纵轴 恢复系数 无量纲'),
    'dp_mode0': ('dp-mode0',
                 '阻尼模式零的球心高度历史',
                 '横轴 力学龄期 单位 s',
                 '纵轴 球心 z 坐标 单位 m'),
    'dp_mode1': ('dp-mode1',
                 '阻尼模式一的球心高度历史',
                 '横轴 力学龄期 单位 s',
                 '纵轴 球心 z 坐标 单位 m'),
}

# These charts only exist once make_tables has run, i.e. after a solve.
STAGE_CHARTS = ('final', 'final-dtfix')

DTFIX_CN = '，时间步固定为 1e-5'
DTFIX_EN = ', timestep fixed at 1e-5'

EN_HEADINGS = {
    'rest_coeff': 'Restitution coefficient versus critical damping ratio',
    'dp_mode0': 'Ball z-position histories for dp_mode 0',
    'dp_mode1': 'Ball z-position histories for dp_mode 1',
}


def _chart(it, source, target, out_png, chinese, stage, size):
    """Copy one official curve plot and localise it; no composition is rebuilt.

    Series count, colours, dash pattern, axis captions and automatic limits all
    come from the official PlotPage via ``copy``. The only edits are the heading
    and, for the cn figure, the two axis captions.
    """
    if source not in CHARTS:
        raise ValueError('No chart definition for ' + str(source))
    if stage not in STAGE_CHARTS:
        raise ValueError('Official chart ' + source + ' has no table data in stage ' + str(stage))
    heading = (CHARTS[source][1] if chinese else EN_HEADINGS[source])
    if stage == 'final-dtfix':
        heading += DTFIX_CN if chinese else DTFIX_EN

    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass
    it.command(f"plot '{source}' copy '{target}'")

    commands = [
        f"plot '{target}' background 'white'",
        f"plot '{target}' title text '{heading}'",
    ]
    if chinese:
        commands.extend([
            f"plot '{target}' item modify 1 axis-x label '{CHARTS[source][2]}'",
            f"plot '{target}' item modify 1 axis-y label '{CHARTS[source][3]}'",
        ])
    commands.append(f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}")
    for command in commands:
        it.command(command)
    return heading


def diag_restitution_system(it, source, target, title, out_png, chinese=True, stage=None,
                            size=(2400, 1600)):
    """Draw the overview (source 'system') or copy the official chart of that name."""
    if source == 'system':
        label = _overview(it, source, target, out_png, chinese, size)
        return {"recipe": "diag_restitution_system", "source": source, "png": out_png,
                "legends": {1: label}}
    heading = _chart(it, source, target, out_png, chinese, stage, size)
    return {"recipe": "diag_restitution_system:chart", "source": source, "png": out_png,
            "stage": stage, "chinese": chinese, "heading": heading}


# The overview is a declared supplement; the three charts are official copies.
SYSTEM_FIGURE = ('system', 'system', '球体速度大小')
CHART_FIGURES = [(name, CHARTS[name][0], EN_HEADINGS[name]) for name in CHARTS]


def figures(stage):
    """Official figure plan per stage.

    ``ini`` carries the overview only: the FISH tables that bind the charts do
    not exist yet at that stage, and an unbound chart renders empty.
    """
    if stage == 'ini':
        return [SYSTEM_FIGURE]
    return [SYSTEM_FIGURE] + list(CHART_FIGURES)


FIGURES = [SYSTEM_FIGURE]


# Entry point used by case_render.
RECIPE = diag_restitution_system
