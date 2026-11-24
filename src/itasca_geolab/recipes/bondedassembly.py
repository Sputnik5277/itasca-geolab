"""Render recipe for the Generating a Bonded Assembly case.

The official project stores five plots, decoded with `itasca_official_plots`
(evidence/official-plots/bondedassembly.json):

  forces          Plots        2 items (ball, ball): linear-spring forces on the
                              left, parallel-bond forces on the right, the second
                              one translated for convenience
  stresses        HiddenPlots  1 chart, 3 series (stress-xx / stress-yy / stress-zz),
                              X "Step", Y "Stress", both axes auto
  the_system      HiddenPlots  2 items (geometry, ball): the assembly inside the
                              walls, plus the measurement sphere coloured by porosity
  the_system2     HiddenPlots  3 items (geometry, ball, geometry)
  force_chains    HiddenPlots  1 item (ball): the force-chain view

Every figure is produced by COPY, so the composition (item count, camera,
contour, translation offset, axis captions) is the official one by construction.
Only the captions are localised.

The official document's own figure set is:
  Fig 1  system_balls   - after ball distribute, showing the large overlaps
  Fig 2  system_ini     - initial state before removing the walls
  Fig 3  forcechains_final1
  Fig 4  forces_final1
  Fig 5  histstr_final1
  Fig 6  forcechains_final2
  Fig 7  forces_final2
  Fig 8  histstr_final2
  Fig 9  forces_final3
so the stages below line up with the three official final states.
"""

# Official plot name -> (filename suffix, Chinese caption, English caption)
PLOTS = {
    'for:forces': ('forces',
                   '线性弹簧力（左）与平行胶结力（右，为便于观看已平移）',
                   'Forces in the linear springs (left) and in the parallel bonds (right, translated)'),
    'for:stresses': ('stresses', '测球内的主应力历史',
                     'Histories of the principal stresses within the measurement sphere'),
    'for:the_system': ('system', '试样与围压盒（测球按孔隙率着色，为便于观看已平移）',
                       'The assembly inside the confining box (sphere coloured by porosity, translated)'),
    'for:the_system2': ('system2', '试样与测球', 'The assembly and the measurement sphere'),
    'for:force_chains': ('force-chains', '力链（按接触力大小着色）',
                         'Force chains, coloured by contact force magnitude'),
}

# === 2026-11-08 美化批次（在官方对照之上，构图零改动）===
#
# 官方原版已整批备份在 evidence/_baseline-official-20261108/（20 张，2400×1600 之前
# 的 2000×1400 原始导出）。本批次只做四件事，全部属于「改进」，逐条列出依据：
#
#   1. 画幅 2000×1400 → 2400×1600，与全库统一（layout spec §1）
#   2. 每个图元加图例标题（含案例/阶段前缀），中英各一 —— 让中文真正落到像素上，
#      而不是只靠 plot title（layout spec §3、§4）
#   3. 图例固定右侧（layout spec §1）
#   4. 字号统一 40（layout spec §2）
#
# **没有做的两件事，以及为什么**：
#   a) 不改色标。官方 `.prj` 用 `RampKeyword: rainbow`，色标本身就是物理量的编码，
#      换成 bwr/gray 会让读者把颜色对到错误的量级。实测这三个 ramp 引擎都接受
#      （probe 1faf4f / 9e5e1c），**留作无障碍变体，不替换正式图**。
#   b) 不重排图元、不改机位、不改任何 Range —— 那是构图，动了就不是复刻。
#
# 实测（2026-11-08）：
#   * `item modify <i> legend title text '<s>' family 'Microsoft YaHei' size 40` 在本案例
#     的 contact / ball / geometry / chart 四类图元上全部可用；
#   * `item modify 1 legend scaled labels active on` 对 chart 图元**不可用**
#     （`Bad conversion of parameter number 7 (scaled)`），所以刻度数字沿用官方自动样式。
#   * 与 sleevedtriaxial / shearpull 不同，本案例的 `plot title text` **确实落到像素上**
#     （中英两版哈希不同）。所以「title 一定不落位像」不是普遍规律，必须逐页比哈希。

# Which official plots each stage shows. Fig 9 (final3) has no force-chain view
# and no stress history in the document, so only the forces plot applies there.
STAGE_PLOTS = {
    'balls': ['for:the_system'],
    'initial': ['for:the_system', 'for:the_system2'],
    'final1': ['for:force_chains', 'for:forces', 'for:stresses'],
    'final2': ['for:force_chains', 'for:forces', 'for:stresses'],
    'final3': ['for:forces'],
}

CHART_ITEM = 1

# Bumped to the house aspect (layout spec section 1). The official exports were
# 2000x1400; the originals are kept in evidence/_baseline-official-20261108/.
SIZE = (2400, 1600)

# How many legend-bearing items each official page has, decoded from the project
# (the_system 2, the_system2 3, forces 2, force_chains 1, stresses 1).
ITEM_COUNT = {
    'the_system': 2,
    'the_system2': 3,
    'forces': 2,
    'force_chains': 1,
    'stresses': 1,
}


def diag_bondedassembly_official_copy(it, source, target_name, title, out_png,
                                      chinese=True, stage=None):
    """Copy one official plot and label it; no composition is rebuilt."""
    official = source.split(':', 1)[1] if ':' in source else source
    if source not in PLOTS:
        raise ValueError('No caption definition for ' + str(source))
    suffix, cn, en = PLOTS[source]
    heading = cn if chinese else en
    # RestoreOnly refuses ';' and '[' ']' anywhere in a plot command.
    heading_safe = heading.replace(';', '，').replace('[', '(').replace(']', ')')

    try:
        it.command("plot '" + target_name + "' delete")
    except Exception:
        pass
    it.command("plot '" + official + "' copy '" + target_name + "'")

    commands = [
        "plot '" + target_name + "' background 'white'",
        "plot '" + target_name + "' legend active true placement right",
    ]
    if heading:
        commands.append("plot '" + target_name + "' title text '" + heading + "'")

    # Per-item caption: the only text route that is guaranteed to reach the bitmap
    # (measured across five pages, and it is the one the layout spec requires).
    tag = '(BondedAssembly ' + str(stage) + ') ' if stage else '(BondedAssembly) '
    item_count = ITEM_COUNT.get(official, 0)
    for item in range(1, item_count + 1):
        try:
            it.command("plot '" + target_name + "' item modify " + str(item)
                       + " legend title text '" + tag.replace("'", '') + heading_safe + "'"
                       + " family 'Microsoft YaHei' size 40")
        except Exception:  # noqa: BLE001 - one item without a legend must not abort
            continue

    if official == 'stresses':
        commands.extend([
            "plot '" + target_name + "' item modify " + str(CHART_ITEM)
            + " axis-x label '" + ('计算步数' if chinese else 'Step') + "'",
            "plot '" + target_name + "' item modify " + str(CHART_ITEM)
            + " axis-y label '" + ('应力 单位 Pa' if chinese else 'Stress unit Pa') + "'",
        ])

    commands.append("plot '" + target_name + "' export bitmap filename '" + out_png
                    + "' size " + str(SIZE[0]) + " " + str(SIZE[1]))
    for command in commands:
        it.command(command)
    return {'recipe': 'diag_bondedassembly_official_copy', 'source': official,
            'png': out_png, 'stage': stage}


def figures(stage):
    """The official plots that belong to this stage, per STAGE_PLOTS."""
    keys = STAGE_PLOTS.get(stage)
    if keys is None:
        raise ValueError('No figure plan for stage ' + str(stage))
    return [(key, PLOTS[key][0], PLOTS[key][2]) for key in keys]


# Kept for callers that read a flat list; the router uses figures(stage).
FIGURES = [(key, PLOTS[key][0], PLOTS[key][2]) for key in PLOTS]

RECIPE = diag_bondedassembly_official_copy
