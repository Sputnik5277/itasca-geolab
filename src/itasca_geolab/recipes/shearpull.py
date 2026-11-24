"""shearpull render recipe.

Extracted from the former monolithic gui_diag_recipes.py on 2026-11-07 so that
adding or editing one case no longer invalidates the reviewed pins of every
other case. The function body is unchanged; only its module location moved.

=== 2026-11-08 gap fill: the two official curve plots ===

The project ships three plots; this case only drew the system view. Decoded from
shear_pull_pfc3d.prj (PlotPage JSON), the other two are single-item charts:

  Shear    HiddenPlots  1 item - chart, series id 'bolt_contribution'
                         X "Shear Displacement (m)", Y "Bolt contribution (N)"
                         Y minimum hard-coded to 0 (MaxAuto true)
  Pullout  Plots        1 item - chart, series id '2'
                         X "Normal Displacement (m)", Y "Bolt Contribution (N)"
                         both axes automatic

Both are COPIED by name, so series binding, colour and the hard-coded Y minimum
survive by construction. The cn figure localises the two axis captions with
'item modify 1 axis-x/axis-y label' (verified to accept Chinese text - the same
route restitution uses); the en figure keeps the official captions verbatim.

Nothing is rebuilt: a chart-history item recreated by hand would have to re-guess
which history ids the official page binds, and that guess is exactly the failure
mode this case has burned hops on before.

Stage choice: 'Shear' is drawn on both shear runs (shear-90 / shear-70 - the two
bolt angles) because the same plot binds the same history in each; 'Pullout' is
drawn on the single pull run (pull-90). Binding a chart to a stage with no
history rows yields an empty chart, so nothing is hung off a stage that has no
data.
"""
from __future__ import annotations

CHARTS = {
    # official plot name -> (filename suffix, cn heading, cn x, cn y)
    'Shear': ('shear-chart',
              '剪切位移与锚索贡献力',
              '横轴 剪切位移 单位 m',
              '纵轴 锚索贡献力 单位 N'),
    'Pullout': ('pull-chart',
                '法向位移与锚索贡献力',
                '横轴 法向位移 单位 m',
                '纵轴 锚索贡献力 单位 N'),
}

EN_HEADINGS = {
    'Shear': 'Bolt contribution versus shear displacement',
    'Pullout': 'Bolt contribution versus normal displacement',
}


def diag_shearpull_chart(it, source, target, title, out_png, chinese=True, stage=None,
                         size=(2400, 1600)):
    """Copy one official curve plot and localise the cn axis captions."""
    if source not in CHARTS:
        raise ValueError('No chart definition for ' + str(source))
    heading = CHARTS[source][1] if chinese else EN_HEADINGS[source]
    try:
        it.command(f"plot '{target}' delete")
    except Exception:  # noqa: BLE001 - a missing target is the normal case
        pass
    it.command(f"plot '{source}' copy '{target}'")
    # 2026-11-08 美化：原版对照在 evidence/_baseline-official-20261108-partial/（6 张）。
    # 只加「右侧图例 + 案例阶段前缀 + 统一字号」，构图、轴量程、series 颜色零改动。
    commands = [
        f"plot '{target}' background 'white'",
        f"plot '{target}' legend active true placement right",
        f"plot '{target}' title text '{heading}'",
    ]
    tag = '(ShearPull ' + str(stage) + ') ' if stage else '(ShearPull) '
    for item in (1, 2):
        try:
            it.command(f"plot '{target}' item modify {item} legend title text "
                       f"'{tag}{heading}' family 'Microsoft YaHei' size 40")
        except Exception:  # noqa: BLE001 - a chart without a legend must not abort
            continue
    if chinese:
        commands.extend([
            f"plot '{target}' item modify 1 axis-x label '{CHARTS[source][2]}'",
            f"plot '{target}' item modify 1 axis-y label '{CHARTS[source][3]}'",
        ])
    commands.append(f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}")
    for command in commands:
        it.command(command)
    return {"recipe": "diag_shearpull_chart", "source": source, "png": out_png,
            "stage": stage, "chinese": chinese, "heading": heading}


def diag_shearpull_system(it, source, target, title, out_png, chinese=True, stage=None,
                          size=(2400, 1600)):
    """Hybrid-bolt view: two translucent blocks with the bolt coloured by axial force.

    The official project ships only a 'Pullout' history plot, so the system view
    has to be built from the restored state with display commands. Its
    composition follows the manual's Figure 1 / blocks-pullout3: the two blocks
    shown semi-transparent with the hybrid bolt running through the joint,
    coloured by the axial force so the peak at the joint is visible.

    Verified on the live engine (2026-11-07): the plot item keyword is
    'structure-hybrid'. It is absent from the reference plot-items tree, which
    lists only structure-cable and structure-beam, so the name was probed.
    """
    # One caption per language, carrying the case and stage so the file can be
    # identified after it leaves this folder (layout spec section 4).
    branch = {'shear-90': '剪切分支 90 度', 'shear-70': '剪切分支 70 度',
              'pull-90': '拉拔分支 90 度'}.get(str(stage), str(stage))
    hybrid_label = ('混合锚索轴力 单位 N  ' + branch if chinese
                    else 'Hybrid axial force N  ' + branch)
    block_label = ('半透明刚体块  ' + branch if chinese
                   else 'Translucent rigid blocks  ' + branch)
    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass
    cmds = [
        f"plot create '{target}'",
        f"plot '{target}' clear",
        f"plot '{target}' background 'white'",
        f"plot '{target}' legend active true placement right",
        f"plot '{target}' item create rblock legend title text '{block_label}' "
        f"family 'Microsoft YaHei' size 40",
        f"plot '{target}' item modify 1 transparency 80",
        # 'contour <attr>' already selects the colour mapping, so adding
        # 'color-options' to the same command is rejected. Verified on the live
        # engine (2026-11-07): 'item create structure-hybrid contour
        # force-axial' succeeds and the item is named 'Hybrid Axial Force'.
        f"plot '{target}' item create structure-hybrid contour force-axial "
        f"legend title text '{hybrid_label}' family 'Microsoft YaHei' size 40",
        # CORRECTION 2026-11-08: the note that used to sit here claimed every
        # structure-hybrid legend modifier was refused. That was wrong for the
        # CREATE form. Measured on the live engine (probe task bef80d):
        #   item create structure-hybrid contour force-axial legend title text '<s>'            -> OK
        #   item create structure-hybrid contour force-axial legend title text '<s>' family..size n -> OK
        #   item create structure-hybrid contour force-axial legend labels active on             -> OK
        # so the caption goes on at create time. The reason the old recipe could
        # not localise was not the item type at all: it relied on 'plot title
        # text', which the engine accepts but never draws, so the cn file came out
        # byte-identical to the en one. The closeout gate now compares the pair's
        # bytes, which is what exposed it.
        #
        # 'contour <attr>' already selects the colour mapping, so adding
        # 'color-options' to the same command is rejected (verified 2026-11-07).
        f"plot '{target}' view center (0.95,0.475,1.0)",
        f"plot '{target}' view eye (0.95,-3.2,1.6)",
        f"plot '{target}' view distance 4.0",
        f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}",
    ]
    for command in cmds:
        it.command(command)
    return {"recipe": "diag_shearpull_system", "source": source, "png": out_png}

# Figure plan: (source plot, filename suffix, legend title).
# Declared here rather than in case_render.py so that adding a case never
# requires editing the router.

# The system view is built from the restored state (the official project has no
# such plot page); the two charts are official copies. FIGURES is kept under its
# historical name because the plan function below is the only consumer.
FIGURES_SYSTEM = [('system', 'system', '混合锚索轴力')]
CHART_FIGURES = [(name, CHARTS[name][0], EN_HEADINGS[name]) for name in CHARTS]

SHEAR_STAGES = ('shear-90', 'shear-70')
PULL_STAGES = ('pull-90',)


def figures(stage):
    """System view on every stage; each official chart on the run it belongs to."""
    plan = list(FIGURES_SYSTEM)
    if stage in SHEAR_STAGES:
        plan.append(('Shear', CHARTS['Shear'][0], EN_HEADINGS['Shear']))
    if stage in PULL_STAGES:
        plan.append(('Pullout', CHARTS['Pullout'][0], EN_HEADINGS['Pullout']))
    return plan


FIGURES = FIGURES_SYSTEM


def diag_shearpull(it, source, target, title, out_png, chinese=True, stage=None,
                   size=(2400, 1600)):
    """Dispatch on the source plot; one exported name keeps the pin set stable."""
    if source in CHARTS:
        return diag_shearpull_chart(it, source, target, title, out_png,
                                    chinese=chinese, stage=stage, size=size)
    return diag_shearpull_system(it, source, target, title, out_png,
                                 chinese=chinese, stage=stage, size=size)


# Entry point used by case_render.
RECIPE = diag_shearpull
