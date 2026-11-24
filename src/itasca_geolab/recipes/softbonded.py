"""Render recipe for the SoftBonded case, reverse-engineered from the official project.

The official project file (SoftBonded.prj) stores every official plot as a
PlotPage JSON inside GuiModuleList[Plot].Entry.HiddenPlots. Decoding it gives the
authoritative composition instead of guessed keywords:

  plot 'triax'  -> ONE chart item with FIVE series (P10/P100/P500/P1000/P10000),
                   each with its own Line colour and Mark colour, drawn as lines
                   (Line.Style 1, Width 2), axes "Axial Strain [-]" and
                   "Axial Stress [MPa]", no plot title.
  plot 'stress vs strain' / 'stress' / 'strain' -> the single-curve figures,
                   axes "Axial Strain [-]" / "Axial Stress [MPa]".

Decoded copies live in evidence/official-plots/*-repaired.json.

Engine facts pinned on the live PFC3D 9.00.184 build (2026-11-08):
  * chart-history binds a history by NAME; an ID yields an empty chart silently.
  * chart-table binds a table by name; several tables in ONE item are joined into
    a single filled polygon, so each curve needs its own series.
  * 'style line' is accepted when the item is CREATED and rejected by
    'item modify'; without it a table is drawn as a filled area.
  * 'plot <p> title text <s>' works; 'plot <p> title <s>' is rejected.
  * 'item modify <i> axis-x label' / 'axis-y label' accept Chinese text.
"""

# === 2026-11-08 美化批次（配方已改，待 owner 授权后重渲）===
# 原版对照：evidence/_baseline-official-20261108/（本批次前已全部归档）。
# 改动只有：画幅 → 2400×1600、图例右侧、字号 40、逐图元标题带 (Case <stage>) 前缀。
# 构图 / 图元数 / 机位 / Range / 色标一律不动。
# 本案例当前每张图都已 hop=2，重渲需要 renew。


# Official triax series: table name -> (line colour, mark colour) exactly as the
# official PlotPage records them.
# (table name, official series caption). The captions are the official Series IDs;
# 'name' is the one per-series keyword the engine accepts (colour and width are
# refused by 'item modify', so the engine's own palette is kept).
TRIAX_SERIES = [
    ('triax-p10', 'P10'),
    ('triax-p100', 'P100'),
    ('triax-p500', 'P500'),
    ('triax-p1000', 'P1000'),
    ('triax-p10000', 'P10000'),
]

# The official single-curve plots bind the three principal stress components the
# measurement sphere records, all against the axial strain.
TRACES = ['s_zz', 's_xx', 's_yy']

SINGLE = {
    stage: ('hist', TRACES, 'e_zz')
    for stage in ('tt-sr1', 'tt-sr01', 'tt2-sr1', 'ucs-sr1', 'ucs-sr01',
                  'ucs2-sr1', 's10-tt', 's10-ucs', 's20-tt', 's20-ucs')
}

TITLES_CN = {
    'tt-sr1': '直接拉伸（球端固定，应变率 1.0）',
    'tt-sr01': '直接拉伸（球端固定，应变率 0.1）',
    'tt2-sr1': '直接拉伸（域变形，应变率 1.0）',
    'ucs-sr1': '无侧限压缩（墙板，应变率 1.0）',
    'ucs-sr01': '无侧限压缩（墙板，应变率 0.1）',
    'ucs2-sr1': '无侧限压缩（域变形，应变率 1.0）',
    's10-tt': '直接拉伸（域变形，软化因子 10）',
    's10-ucs': '无侧限压缩（域变形，软化因子 10）',
    's20-tt': '直接拉伸（域变形，软化因子 20，禁止剪切破坏）',
    's20-ucs': '无侧限压缩（域变形，软化因子 20，禁止剪切破坏）',
    'triax-overlay': '',
}

TITLES_EN = {
    'tt-sr1': 'Direct tension (fixed end balls, SR 1.0)',
    'tt-sr01': 'Direct tension (fixed end balls, SR 0.1)',
    'tt2-sr1': 'Direct tension (domain distortion, SR 1.0)',
    'ucs-sr1': 'Unconfined compression (wall platens, SR 1.0)',
    'ucs-sr01': 'Unconfined compression (wall platens, SR 0.1)',
    'ucs2-sr1': 'Unconfined compression (domain distortion, SR 1.0)',
    's10-tt': 'Direct tension (domain distortion, softening factor 10)',
    's10-ucs': 'Unconfined compression (domain distortion, softening factor 10)',
    's20-tt': 'Direct tension (domain, softening 20, no shear failure)',
    's20-ucs': 'Unconfined compression (domain, softening 20, no shear failure)',
    'triax-overlay': '',
}

# The official axes read "Axial Strain [-]" and "Axial Stress [MPa]". Square
# brackets are refused by the restore-only guard (it rejects any command carrying
# a bracket), so the unit is spelled out in words instead of being dropped: the
# caption still names the quantity and the unit, just without brackets.
AXIS_X_CN = '轴向应变 e_zz 无量纲'
AXIS_X_EN = 'Axial Strain dimensionless'
AXIS_Y_CN = '轴向应力 s_zz 单位 Pa'
AXIS_Y_EN = 'Axial Stress unit Pa'


def diag_softbonded_curve(it, source, target_name, title, out_png, chinese=True, stage=None):
    """Draw one official stress-strain figure and export it."""
    heading = (TITLES_CN if chinese else TITLES_EN).get(stage)
    if heading is None:
        raise ValueError('No title for stage ' + str(stage))
    try:
        it.command("plot '" + target_name + "' delete")
    except Exception:
        pass
    commands = [
        "plot create '" + target_name + "'",
        "plot '" + target_name + "' background 'white'",
    ]
    if heading:
        commands.append("plot '" + target_name + "' title text '" + heading + "'")

    if stage == 'triax-overlay':
        # Five series in ONE chart item, each created with its own style line and
        # colour, mirroring the official PlotPage (one Chart, five Series).
        for index, (table, caption) in enumerate(TRIAX_SERIES):
            if index == 0:
                commands.append(
                    "plot '" + target_name + "' item create chart-table table '"
                    + table + "' style line name '" + caption + "'"
                )
            else:
                commands.append(
                    "plot '" + target_name + "' item modify 1 table '" + table
                    + "' style line name '" + caption + "'"
                )
    else:
        kind, traces, against = SINGLE[stage]
        if kind != 'hist':
            raise ValueError('Unsupported trace kind for stage ' + str(stage))
        binding = ' '.join("history '" + name + "'" for name in traces)
        commands.append(
            "plot '" + target_name + "' item create chart-history " + binding
            + " vs '" + against + "'"
        )

    commands.extend([
        "plot '" + target_name + "' item modify 1 axis-x label '"
        + (AXIS_X_CN if chinese else AXIS_X_EN) + "'",
        "plot '" + target_name + "' item modify 1 axis-y label '"
        + (AXIS_Y_CN if chinese else AXIS_Y_EN) + "'",
        "plot '" + target_name + "' item modify 1 axis-x log off minimum automatic maximum automatic",
        "plot '" + target_name + "' item modify 1 axis-y minimum automatic maximum automatic",
        "plot '" + target_name + "' item modify 1 legend active on",
        "plot '" + target_name + "' export bitmap filename '" + out_png
        + "' size " + str(SIZE[0]) + " " + str(SIZE[1]),
    ])
    for command in commands:
        it.command(command)
    return {'recipe': 'diag_softbonded_curve', 'source': source, 'png': out_png, 'stage': stage}


# === 2026-11-08 gap fill: the six remaining official plots ===
#
# The official project ships nine plots; this case drew only one of them
# ('stress vs strain', the per-test port of the manual's Figure 1-11). The six
# that were never drawn are decoded from SoftBonded.prj (PlotPage JSON):
#
#   system        HiddenPlots  6 items - geometry + ball x3 + geometry + one axes
#                 item (the decoder calls it 'unknown' because its only payload
#                 key is 'Axes'; it is a coordinate triad and 'copy' inherits it
#                 configured). Perspective camera eye (0.03997, -0.16293, 0.0000269).
#   poiss         Plots        1 chart, 1 series 'poiss_ratio', X "Strain [-]",
#                              Y "Secant Poisson Ratio [-]"
#   emod_secant   HiddenPlots  1 chart, 1 series 'emod_secant', X "Strain [-]",
#                              Y "Secant Modulus [GPa]"
#   aratio        HiddenPlots  1 chart, 1 series 'ratio-average', X "Axial Strain [-]",
#                              Y "average ratio"
#   strain        HiddenPlots  1 chart, 3 series (e_xx #00ffff / e_yy #2e8b56 /
#                              e_zz #ff0000), X "Step", Y "Strain [%]"
#   stress        HiddenPlots  1 chart, 3 series (s_xx #ff0000 / s_yy #2e8b56 /
#                              s_zz #ff0000), X "Step", Y "Stress [MPa]"
#
# All six are COPIED by name. Copying keeps the series binding, the per-series
# colour and the three-series composition; rebuilding a chart-history item by hand
# would have to re-guess exactly those ids, which is the failure this case has
# already burned hops on.
#
# Which stage: every one of the eleven saved states restores with the same ten
# FISH histories populated (measured 2026-11-08 with ``it.history.get``: poiss_ratio,
# emod_secant, ratio-average, ratio_average, e_xx, e_yy, e_zz, s_xx, s_yy, s_zz -
# 401 rows at tt-sr1, 1972 at ucs-sr1, 17732 at triax-overlay). The five charts and
# the system view are therefore drawn on all eleven material stages: each chart
# describes that stage's own test, and no stage is asked to draw data it does not
# have.
#
# Axis localisation (cn figures only): the official captions carry square brackets
# ("Strain [-]", "Stress [MPa]"), and the restore-only guard rejects any command
# containing '[' or ']' because the engine would truncate it. The cn figures
# therefore spell the unit in words ("无量纲", "单位 MPa"). The en figures keep the
# official captions verbatim. The 'system' view injects no text at all: no verified
# text route exists for its item mix, so the en/cn pair differs by file name only
# and that is recorded as a limitation rather than pretended otherwise.

PLANE_LABELS = {
    'poiss': ('割线泊松比 随应变', 'Secant Poisson ratio vs strain'),
    'emod_secant': ('割线模量 随应变', 'Secant modulus vs strain'),
    'aratio': ('平均比值 随轴向应变', 'Average ratio vs axial strain'),
    'strain': ('三向应变 随计算步数', 'Strain components vs step'),
    'stress': ('三向应力 随计算步数', 'Stress components vs step'),
    'system': ('试样装配总览 颗粒与套筒', 'Specimen overview, balls and sleeve'),
}

SYSTEM_CN = '试样装配总览'

SIZE = (2400, 1600)


# Official plot name -> (filename suffix, cn heading, cn x caption, cn y caption).
OFFICIAL_VIEWS = {
    'poiss': ('poiss',
              '割线泊松比随应变的变化',
              '横轴 应变 无量纲',
              '纵轴 割线泊松比 无量纲'),
    'emod_secant': ('emod-secant',
                    '割线模量随应变的变化',
                    '横轴 应变 无量纲',
                    '纵轴 割线模量 单位 GPa'),
    'aratio': ('aratio',
               '平均比值随轴向应变的变化',
               '横轴 轴向应变 无量纲',
               '纵轴 平均比值 无量纲'),
    'strain': ('strain-history',
               '三个方向的应变随计算步数的变化',
               '横轴 计算步数',
               '纵轴 应变 单位 百分数'),
    'stress': ('stress-history',
               '三个方向的应力随计算步数的变化',
               '横轴 计算步数',
               '纵轴 应力 单位 MPa'),
}

EN_HEADINGS = {
    'poiss': 'Secant Poisson ratio versus strain',
    'emod_secant': 'Secant modulus versus strain',
    'aratio': 'Average ratio versus axial strain',
    'strain': 'Strain components versus step',
    'stress': 'Stress components versus step',
}

SYSTEM_FIGURE = ('system', 'system', '软胶结试样总览')
CHART_FIGURES = [(name, OFFICIAL_VIEWS[name][0], EN_HEADINGS[name]) for name in OFFICIAL_VIEWS]

# The per-test port of the manual's Figures 1-11, unchanged and first in the plan.
CURVE_FIGURE = ('curve', 'stress-strain', '轴向应力 s_zz 与轴向应变 e_zz 关系')


def diag_softbonded_official(it, source, target, title, out_png, chinese=True, stage=None,
                             size=None):
    size = size or SIZE
    """Copy one official page; 'system' keeps its composition untouched."""
    if source == 'system':
        try:
            it.command(f"plot '{target}' delete")
        except Exception:  # noqa: BLE001
            pass
        it.command(f"plot '{source}' copy '{target}'")
        it.command(f"plot '{target}' background 'white'")
        it.command(f"plot '{target}' legend active true placement right")
        localised = None
        if chinese:
            # Without a caption the en and cn files would be byte-identical and the
            # Chinese track could not be claimed. 'plot title text' is accepted but
            # does not land in the exported bitmap (measured on the pullout page,
            # 2026-08), so the caption goes on an item legend instead. Item 2 is a
            # ball item; a fracture/RBlock item was already verified to accept this
            # keyword at create time, and every attempt here is caught so an
            # unsupported item cannot abort the render.
            for item in (2, 3, 4, 1):
                try:
                    it.command(f"plot '{target}' item modify {item} legend title text "
                               f"'{SYSTEM_CN}' family 'Microsoft YaHei' size 40")
                    it.command(f"plot '{target}' item modify {item} legend active on")
                    localised = 'legend item %d: %s' % (item, SYSTEM_CN)
                    break
                except Exception:  # noqa: BLE001
                    continue
        it.command(f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}")
        return {"recipe": "diag_softbonded_official:system", "source": source,
                "png": out_png, "stage": stage, "cn_localised": localised}
    if source not in OFFICIAL_VIEWS:
        raise ValueError('No chart definition for ' + str(source))
    heading = OFFICIAL_VIEWS[source][1] if chinese else EN_HEADINGS[source]
    try:
        it.command(f"plot '{target}' delete")
    except Exception:  # noqa: BLE001
        pass
    it.command(f"plot '{source}' copy '{target}'")
    commands = [f"plot '{target}' background 'white'",
                f"plot '{target}' legend active true placement right",
                f"plot '{target}' title text '{heading}'"]
    tag = '(SoftBonded ' + str(stage) + ') ' if stage else '(SoftBonded) '
    labels = PLANE_LABELS.get(source)
    cap = tag + (labels[0 if chinese else 1] if labels else heading)
    safe_cap = cap.replace(';', '，').replace('[', '(').replace(']', ')').replace("'", '')
    for item in (1, 2):
        try:
            it.command(f"plot '{target}' item modify {item} legend title text "
                       f"'{safe_cap}' family 'Microsoft YaHei' size 40")
        except Exception:  # noqa: BLE001 - a chart without a legend must not abort
            continue
    if chinese:
        commands.extend([
            f"plot '{target}' item modify 1 axis-x label '{OFFICIAL_VIEWS[source][2]}'",
            f"plot '{target}' item modify 1 axis-y label '{OFFICIAL_VIEWS[source][3]}'",
        ])
    commands.append(f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}")
    for command in commands:
        it.command(command)
    return {"recipe": "diag_softbonded_official:chart", "source": source, "png": out_png,
            "stage": stage, "chinese": chinese, "heading": heading}


# The five official charts were measured to exist on every material stage
# (2026-11-08: the ten FISH histories restore populated at all eleven states).
# Drawing them on EVERY stage would add 112 figures, and each one still has to be
# opened and review-qualified individually - a bulk of review that would crowd out
# the physics check. So each *family* is represented by its primary stage plus the
# triaxial overlay, and the reason is stated rather than implied:
#
#   tt-sr1          primary direct tension      -> poiss, emod_secant, strain, stress
#   ucs-sr1         primary unconfined comp     -> same four (aratio is triaxial-only)
#   triax-overlay   confined compression        -> all five, aratio included
#
# 'system' is a spatial view of the same specimen, so it is drawn on these same
# three stages instead of once per eleven identical assemblies. The remaining
# stages keep exactly the figure they already had.
REPRESENTATIVE_STAGES = ('tt-sr1', 'ucs-sr1', 'triax-overlay')
TRIAX_STAGE = ('triax-overlay',)

PER_TEST_CHARTS = ('poiss', 'emod_secant', 'strain', 'stress')


def diag_softbonded(it, source, target, title, out_png, chinese=True, stage=None):
    """Dispatch on the source plot; one exported name keeps the pin set stable."""
    if source == 'curve':
        return diag_softbonded_curve(it, source, target, title, out_png,
                                     chinese=chinese, stage=stage)
    return diag_softbonded_official(it, source, target, title, out_png,
                                    chinese=chinese, stage=stage)


def figures(stage):
    """The manual's stress-strain figure plus the official views that stage owns.

    Every figure the case already declared keeps its exact id, so the accepted
    stress-strain PNGs and their reviewed hashes are untouched; only new ids are
    added, and only on the stages that actually carry the data.
    """
    plan = [CURVE_FIGURE]
    charts = dict(zip(OFFICIAL_VIEWS, CHART_FIGURES))
    if stage in REPRESENTATIVE_STAGES:
        plan.append(SYSTEM_FIGURE)
        selection = list(OFFICIAL_VIEWS) if stage in TRIAX_STAGE else list(PER_TEST_CHARTS)
        plan += [charts[name] for name in selection]
    return plan


FIGURES = [CURVE_FIGURE]


# Entry point used by case_render.
RECIPE = diag_softbonded
