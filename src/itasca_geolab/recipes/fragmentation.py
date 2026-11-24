"""Render recipe for the Fragmentation case, copied from the official plots.

The official project stores three plots, decoded with `itasca_official_plots`
(evidence/official-plots/fragment.json):

  system       HiddenPlots  4 items: geometry + 2 ball items + fracture
                            camera eye (4.80, -31.49, 0.11)
  wall forces  HiddenPlots  1 chart: 2 series, X "Total Mechanical Time",
                            Y "Force on Platens", both axes auto
  volfrag      Plots        1 chart: 1 series, X "Total Mechanical Time",
                            Y "Largest fragment volume", both axes auto

All three are reproduced by COPY, so the composition (item count, camera,
contour, axis captions) is the official one by construction. Only the captions
are localised, per the standing rule that a figure starts from the official plot
and never from a guess.

The stages are the official three cases:
  case0  no fragment tracking
  case1  fragment register/activate + ball results every 0.1 time-unit
  case2  case1 + bond_break tracking that creates fractures
"""

# === 2026-11-08 美化批次（配方已改，待 owner 授权后重渲）===
# 原版对照：evidence/_baseline-official-20261108/（本批次前已全部归档）。
# 改动只有：画幅 → 2400×1600、图例右侧、字号 40、逐图元标题带 (Case <stage>) 前缀。
# 构图 / 图元数 / 机位 / Range / 色标一律不动。
# 本案例当前每张图都已 hop=2，重渲需要 renew。


# Official plot name -> (filename suffix, Chinese caption, English caption)
PLOTS = {
    # The restore-only guard rejects any plot command containing a semicolon
    # (Itasca treats ';' as a comment start), so captions must avoid it.
    'system': ('system', '压缩后状态：球按碎块编号着色，右侧为接触与裂隙',
               'State after loading: balls coloured by fragment index, with contacts and fractures on the right'),
    'wall forces': ('wall-forces', '上下压板受力（随时间变化）',
                    'Platen forces (magnitude) vs time'),
    'volfrag': ('largest-fragment-volume', '最大碎块体积相对初值的变化',
                'Largest fragment volume relative to its initial value'),
}

# Chart item index inside each chart plot (1-based, as the engine counts items).
CHART_ITEM = 1

# House aspect (layout spec section 1). The official exports were 2000x1400.
SIZE = (2400, 1600)

# Decoded from the official project: system has 2 items (geometry + ball),
# the two chart plots have 1 item each.
ITEM_COUNT = {'system': 2, 'wall forces': 1, 'volfrag': 1}


def diag_fragmentation_official_copy(it, source, target_name, title, out_png,
                                     chinese=True, stage=None):
    """Copy one official plot and label it; no composition is rebuilt."""
    try:
        it.command("plot '" + target_name + "' delete")
    except Exception:
        pass
    it.command("plot '" + source + "' copy '" + target_name + "'")

    suffix, cn, en = PLOTS[source]
    heading = cn if chinese else en
    commands = [
        "plot '" + target_name + "' background 'white'",
        "plot '" + target_name + "' legend active true placement right",
    ]
    if heading:
        commands.append("plot '" + target_name + "' title text '" + heading + "'")

    # Per-item caption: the text route that is guaranteed to reach the bitmap
    # (the house rule; a plot title alone sometimes draws nothing).
    tag = '(Fragmentation ' + str(stage) + ') ' if stage else '(Fragmentation) '
    safe = heading.replace(';', '，').replace('[', '(').replace(']', ')').replace("'", '')
    for item in range(1, ITEM_COUNT.get(source, 0) + 1):
        try:
            it.command("plot '" + target_name + "' item modify " + str(item)
                       + " legend active on title text '" + tag + safe + "'"
                       + " family 'Microsoft YaHei' size 40")
        except Exception:  # noqa: BLE001 - one item without a legend must not abort
            continue

    if source == 'wall forces':
        commands.extend([
            "plot '" + target_name + "' item modify " + str(CHART_ITEM)
            + " axis-x label '" + ('总力学时 单位 s' if chinese else 'Total mechanical time unit s') + "'",
            "plot '" + target_name + "' item modify " + str(CHART_ITEM)
            + " axis-y label '" + ('压板受力 单位 N' if chinese else 'Force on platens unit N') + "'",
        ])
    elif source == 'volfrag':
        commands.extend([
            "plot '" + target_name + "' item modify " + str(CHART_ITEM)
            + " axis-x label '" + ('总力学时 单位 s' if chinese else 'Total mechanical time unit s') + "'",
            "plot '" + target_name + "' item modify " + str(CHART_ITEM)
            + " axis-y label '" + ('最大碎块体积 相对初值 无量纲' if chinese
                                   else 'Largest fragment volume relative to initial, dimensionless') + "'",
        ])

    commands.append("plot '" + target_name + "' export bitmap filename '" + out_png
                    + "' size " + str(SIZE[0]) + " " + str(SIZE[1]))
    for command in commands:
        it.command(command)
    return {'recipe': 'diag_fragmentation_official_copy', 'source': source,
            'png': out_png, 'stage': stage}


FIGURES = [(name, PLOTS[name][0], PLOTS[name][2]) for name in PLOTS]


def figures(stage):
    """All three official plots for every case: they are the case's whole output."""
    return FIGURES


RECIPE = diag_fragmentation_official_copy
