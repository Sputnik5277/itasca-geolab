"""Render recipe for the Rock Testing case (PFC 9 official lab-testing example).

All composition facts below were decoded from the official project files with
``itasca_official_plots`` (evidence/official-plots/rocktesting.json), not guessed.

2D ``DataFiles2D/.../rock_testing.prj``  -> Plots, one Plot:
  the system   Plots   1 item (Ball Plot)
                       color_by_contour False, AttrValueNum -1, no eye stored
                       (the default camera IS the official one)

3D ``DataFiles3D/.../rock_testing.prj``  -> Plots, one Plot (the case's only one):
  system       Plots   3 items
                 1 history  - 1 series, ID "1", Vs "2", XReversed/YReversed true,
                              Line #5500ff width 2, X "Axial Strain [-]",
                              Y "Axial Stress [MPa]", both axes auto, Title ''
                 2 Ball Plot - ColorByContour True, AttrValueNum 8
                 3 Fracture Plot - AttrLabelNum 2, DFN colours
                              crack_tension #2e8b56, crack_shear #ff0000, crack #ff00d5
               EyePosition (0.0385, -0.2327, -0.0033), legend at X66 Y40, 25x50

The manual prints six 2D figures. Four (Fig 2, 4, 5, 6) share ONE composition: the
axial stress-strain curve drawn together with the specimen and the cracks. The 2D
project does not store that Plot; the 3D twin of the SAME case does. Therefore:

  复刻  <stage>-system   copy the 2D official Plot ``the system``, composition unchanged
  借鉴  <stage>-main     composition borrowed from rocktest(3D)/system - three items,
                         the two official axis captions verbatim; the 2D project has
                         no equivalent stored Plot, and the manual's Fig 2/4/5/6 is
                         exactly this composition
  改进  <stage>-grips    copy of ``the system`` with the Ball item coloured by the
                         ``group`` attribute, so the two grips read as two classes
                         (manual Fig 3)

Only ONE exported name (``diag_rocktesting_official_copy``): adding a second name
to ``gui_diag_recipes`` would invalidate the reviewed pins of the other thirteen
cases (case-loop rule 16-bis). Dispatch happens on ``source`` instead.
"""

# === 2026-11-08 美化批次（配方已改，待 owner 授权后重渲）===
# 原版对照：evidence/_baseline-official-20261108/（本批次前已全部归档）。
# 改动只有：画幅 → 2400×1600、图例右侧、字号 40、逐图元标题带 (Case <stage>) 前缀。
# 构图 / 图元数 / 机位 / Range / 色标一律不动。
# 本案例当前每张图都已 hop=2，重渲需要 renew。

from __future__ import annotations

# Suffix -> (Chinese caption, English caption). 'system' is overridden per stage
# by _system_caption(), because the official 2D Plot draws BALLS ONLY: the
# unbonded, parallel-bonded and flat-joint states export to byte-identical
# pixels (md5 b5a228a1... three times). Labelling all three "unbonded" would be
# factually wrong for two of them, so the caption names the actual stage.
PLOTS = {
    'system': ('试样（官方 the system，仅绘制球）',
               'Specimen (official the system, balls only)'),
    'main': ('轴向应力 对 轴向应变 曲线与试样 裂隙标注破坏模式',
             'Axial stress vs axial strain shown with the specimen, cracks mark the failure mode'),
    'grips': ('上下加载夹具 按 group 着色 顶 底',
              'Top and bottom loading grips, coloured by group'),
}

# Stage-specific caption for the 'system' figure.
SYSTEM_CAPTION = {
    'unbonded': ('无胶结试样 3602 球 孔隙率 0.1 半径 0.5 至 0.75 mm',
                 'Unbonded specimen, 3602 balls, porosity 0.1, radius 0.5-0.75 mm'),
    'parallel_bonded': ('平行胶结试样 胶结完成 未加载 9016 接触',
                        'Parallel-bonded specimen, bond installed, unloaded, 9016 contacts'),
    'flatjoint': ('平面节理试样 胶结完成 未加载 9695 接触',
                  'Flat-joint specimen, bond installed, unloaded, 9695 contacts'),
}

STAGE_FIGURES = {
    'unbonded': ['system'],
    'parallel_bonded': ['system'],
    'parallel_ucs': ['main'],
    'parallel_tension': ['grips', 'main'],
    'flatjoint': ['system'],
    'fj_ucs': ['main'],
    'fj_tension': ['main'],
}

# Stages whose SAV carries histories 1 (stress) and 2 (strain).
CURVE_STAGES = {'parallel_ucs', 'parallel_tension', 'fj_ucs', 'fj_tension'}

# Engine facts measured on PFC2D 9.00.184 during this case (2026-11-08):
#  * 'plot <official> copy <target>' works only AFTER 'project restore': the
#    project file, not the SAV, owns the plots. Without it the engine answers
#    'Failed to find plot the system.'
#  * Items can be appended to a copied Plot: they land at index 2 and 3 on top of
#    the official item 1 (Ball).
#  * 'plot <t> view ...' is not a legal 2D command (Unused extra parameter 4),
#    so the camera is inherited from the copy rather than composed by hand.
#  * 'plot <t> title text <s>' is ACCEPTED but draws nothing on this plot: an
#    untitled copy, a Chinese title and an English title export to byte-identical
#    PNGs (md5 b57cb509... three times). It is therefore not used for the language
#    switch - doing so would ship an "cn" file whose pixels are the English file.
#  * 'item modify <i> legend title text <s> family ... size ...' DOES reach the
#    image and differs per language (md5 d13dfbe7... vs 83a36a42...). That is the
#    channel the bilingual pair uses.
#  * RestoreOnly refuses '[', ']' and ';' anywhere, which is why the official
#    'Axial Strain [-]' suffix is rewritten rather than copied.


def _legend_title(it, target, item, text):
    """Write a legend caption; this is the channel that actually renders."""
    it.command(f"plot '{target}' item modify {item} legend active on title text "
               f"'{text}' family 'Microsoft YaHei' size 40")


def _revive(it, target):
    """Delete a stale plot of that name, ignoring 'not found'."""
    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass


def _official_copy(it, target):
    """复刻: the single official 2D Plot, composition untouched."""
    _revive(it, target)
    it.command(f"plot 'the system' copy '{target}'")
    it.command(f"plot '{target}' background 'white'")
    it.command(f"plot '{target}' legend active true placement right")


def _borrow_chart(it, target, chinese):
    """The chart item the 3D twin carries: history 1 cross-plotted against 2.

    The official 3D chart stores Series XReversed = YReversed = true, because the
    official FISH measures stress and strain compression-negative while the rock
    mechanics convention on that figure is compression-positive. The engine only
    accepts the flags INSIDE the create line, before 'vs': sending them to
    'item modify' answers 'Unused extra parameter 6 (reversed-x)', and placing
    them after 'vs <name>' answers 'Unused extra parameter 10'.
    """
    x_label = '轴向应变 无量纲' if chinese else 'Axial Strain'
    # 改进 relative to the official caption: the official 3D chart says
    # 'Axial Stress [MPa]', but both official FISH functions return Pa
    # (peak_stress reads 3.504e7 for the 33.9 MPa sample) and the axis exponent
    # the engine prints is x10^7, i.e. the numbers ARE pascals. Printing MPa over
    # pascal data would be a wrong unit, so the caption states Pa.
    y_label = '轴向应力 Pa' if chinese else 'Axial Stress (Pa)'
    it.command(f"plot '{target}' item create chart-history "
               "history '1' reversed-x on reversed-y on vs '2'")
    it.command(f"plot '{target}' item modify 2 axis-x label '{x_label}'")
    it.command(f"plot '{target}' item modify 2 axis-y label '{y_label}'")
    it.command(f"plot '{target}' item modify 2 legend active on")


def _borrow_fracture(it, target, chinese):
    """The fracture item the 3D twin carries, coloured by DFN name."""
    label = '裂隙 按 DFN 名称' if chinese else 'Cracks by DFN name'
    it.command(f"plot '{target}' item create fracture color-by text-attribute 'dfn name'")
    _legend_title(it, target, 3, label)


SIZE = (2400, 1600)

# House aspect (layout spec section 1); the official exports were 2000x1400.


def diag_rocktesting_official_copy(it, source, target, title, out_png,
                                   chinese=True, stage=None):
    """Draw one figure for one stage; the composition used is declared per suffix.

    The bilingual pair is distinguished through the LEGEND caption, because
    'plot title text' renders nothing on this plot (measured: an untitled copy,
    a Chinese title and an English title export to the same md5). The legend
    channel changes the pixels, and the note in render-review says so.
    """
    if source not in PLOTS:
        raise ValueError('No caption definition for ' + str(source))
    suffix = source
    if suffix == 'system':
        # Per-stage caption: the official Plot draws balls only, so the same
        # pixels serve three different states and the text has to say which.
        pair = SYSTEM_CAPTION.get(stage) or PLOTS['system']
        cn, en = pair
    else:
        cn, en = PLOTS[source]
    heading = cn if chinese else en

    if suffix == 'system':
        _official_copy(it, target)
        _legend_title(it, target, 1, heading)
    elif suffix == 'grips':
        # 改进: same official camera and specimen; the Ball item switches from one
        # colour to group colouring so the two grips are readable.
        _official_copy(it, target)
        it.command(f"plot '{target}' item modify 1 color-by text-attribute 'group' 'Any'")
        it.command(f"plot '{target}' item modify 1 color-options named "
                   "maximum-names 1000000 name-controls true legend active on")
        _legend_title(it, target, 1, heading)
    else:
        # 借鉴: rocktest(3D)/system three-item composition over the 2D specimen.
        if stage not in CURVE_STAGES:
            raise ValueError('No recorded histories for stage ' + str(stage))
        _official_copy(it, target)
        _borrow_chart(it, target, chinese)
        _borrow_fracture(it, target, chinese)

    it.command(f"plot '{target}' export bitmap filename '{out_png}' "
               f"size {SIZE[0]} {SIZE[1]}")
    return {'recipe': 'diag_rocktesting_official_copy', 'source': source,
            'png': out_png, 'stage': stage, 'composition': suffix}


def figures(stage):
    """Figure plan for one stage: (source, filename suffix, English caption).

    The suffix MUST be the bare token (system / main / grips), because
    case_render derives the output path as '<stage>-<suffix>-<lang>.png' and
    case_closeout compares that set against the manifest figure ids. Returning
    a caption in the suffix slot breaks the coverage check.
    """
    keys = STAGE_FIGURES.get(stage)
    if keys is None:
        raise ValueError('No figure plan for stage ' + str(stage))
    return [(key, key, PLOTS[key][1]) for key in keys]


FIGURES = [(k, k, PLOTS[k][1]) for k in PLOTS]

RECIPE = diag_rocktesting_official_copy
