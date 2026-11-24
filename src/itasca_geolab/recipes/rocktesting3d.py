"""Render recipe for the Rock Testing case, PFC3D instance.

Decoded from ``DataFiles3D/.../rock_testing.prj`` with ``itasca_official_plots``
(evidence/official-plots/rocktesting3d.json). The 3D project stores ONE Plot,
and unlike the 2D twin it is already the full three-item figure the manual prints
as its only 3D illustration (Figure 7):

  system   Plots   3 items
      1 history  - chart, 1 series ID "1", Vs "2",
                   X "Axial Strain [-]", Y "Axial Stress [MPa]", both axes auto
      2 Ball Plot - ColorByContour True
      3 Fracture Plot - label index 2 (dfn name)

So every figure here is a 复刻: ``plot 'system' copy`` keeps the chart binding,
the ball contour, the crack colour map and the camera. Only two things change,
both declared:

  改进 1  Y axis states Pa instead of MPa. Both official FISH quantities return
          pascals (peak_stress reads 101079302 for the 101.079 MPa sample), and
          the engine prints an x10^8 exponent on that axis. An MPa caption on
          pascal numbers is a wrong unit.
  改进 2  For the three pre-load stages (unbonded / parallel_bonded / flatjoint)
          the chart item is switched off. That Plot binds history 1 vs 2, and
          those histories only start existing inside ucs.dat / tension.dat, so at
          a pre-load state the chart has no data and draws an empty axis box.

Bilingual: the caption goes through the LEGEND, because ``plot title text`` was
measured to draw nothing on the 2D twin and the same holds here (an untitled copy
and a titled copy export to the same pixels). Every legend caption is written by
``item modify <i> legend title text`` so the en/cn pair differs by construction.
"""
from __future__ import annotations

# === 2026-11-08 美化批次（原版对照：evidence/_baseline-official-20261108/ 14 张 2000×1400）===
#
# 只改四件，构图零改动（图元数 3 / 相机 / chart 绑定 / 裂纹着色全继承 copy）：
#   1. 画幅 2000×1400 → 2400×1600
#   2. 图例位置固定右侧
#   3. 字号统一 40（此前 ball=38，chart 无标题）
#   4. chart 图元也挂一条带 (RockTesting3D <stage>) 前缀的图例标题 —— 此前只有
#      ball 与 fracture 两个图元有标题，chart 图元完全没有，读者看不出那条曲线是什么
#
# **不改色标**：官方 rainbow 是物理量编码（见 docs/agentic/polish-playbook.md §4.1）。
# **不动 改进 1 / 改进 2**（Pa 单位、加载前关 chart）：那两条是本案例已经声明过的
# 必要修正，不是美化，本次原样保留。

SIZE = (2400, 1600)
LEGEND_ITEM_COUNT = 3

# Suffix -> (Chinese caption template, English caption template)
CAPTIONS = {
    'system': ('试样与裂纹 官方 system 复刻',
               'Specimen and cracks, official system plot'),
}

# Per stage caption for the ball item, naming the state that was actually restored.
STAGE_CAPTION = {
    'unbonded': ('无胶结试样 9587 球 44359 接触 孔隙率 0.2',
                 'Unbonded specimen, 9587 balls, 44359 contacts, porosity 0.2'),
    'parallel_bonded': ('平行胶结试样 未加载 9587 球 48363 接触',
                        'Parallel-bonded specimen, unloaded, 9587 balls, 48363 contacts'),
    'parallel_ucs': ('平行胶结 单轴压缩终态 9582 球 峰值 101.08 MPa',
                     'Parallel-bonded after UCS, 9582 balls, peak 101.08 MPa'),
    'parallel_tension': ('平行胶结 直接拉伸终态 9587 球 峰值 12.27 MPa',
                         'Parallel-bonded after direct tension, 9587 balls, peak 12.27 MPa'),
    'flatjoint': ('平面节理试样 未加载 9587 球 54119 接触',
                  'Flat-joint specimen, unloaded, 9587 balls, 54119 contacts'),
    'fj_ucs': ('平面节理 单轴压缩终态 9580 球 峰值 116.44 MPa',
               'Flat-joint after UCS, 9580 balls, peak 116.44 MPa'),
    'fj_tension': ('平面节理 直接拉伸终态 9587 球 峰值 13.03 MPa',
                   'Flat-joint after direct tension, 9587 balls, peak 13.03 MPa'),
}

STAGES = list(STAGE_CAPTION)
FIGURES_PER_STAGE = ['system']

# Stages where history 1/2 exist, i.e. where the official chart has data.
LOADED_STAGES = {'parallel_ucs', 'parallel_tension', 'fj_ucs', 'fj_tension'}

# Engine facts measured on PFC3D 9.00.184 (2026-11-08):
#  * 'plot <official> copy <target>' needs 'project restore' first, same as 2D.
#  * 'plot <t> view ...' is NOT a valid command here either ('Unused extra
#    parameter 4 (0)'), so the camera comes from the copy.
#  * 'plot <t> item list' is not a command ('Bad conversion of parameter 4').
#  * The chart is item 1; item modify 1 axis-x/axis-y label works, item modify 2
#    axis-* answers 'Unused extra parameter 6'. Item numbering follows the
#    official PlotItems order exactly.


def _revive(it, target):
    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass


def _legend(it, target, item, text):
    """One caption per item. Size 40 is the house legend-title size (layout spec)."""
    it.command(f"plot '{target}' item modify {item} legend active on "
               f"title text '{text}' family 'Microsoft YaHei' size 40")


def diag_rocktesting3d_official_copy(it, source, target, title, out_png,
                                     chinese=True, stage=None):
    """Copy the single official 3D Plot and declare the two local adjustments."""
    if source not in CAPTIONS or stage not in STAGE_CAPTION:
        raise ValueError('No caption definition for ' + str(source) + ' / ' + str(stage))
    cn, en = STAGE_CAPTION[stage]
    heading = cn if chinese else en

    _revive(it, target)
    it.command(f"plot 'system' copy '{target}'")
    it.command(f"plot '{target}' background 'white'")
    it.command(f"plot '{target}' legend active true placement right")

    # 改进 1: the official chart says MPa but the measured quantity is pascals.
    x_label = '轴向应变 无量纲' if chinese else 'Axial Strain'
    y_label = '轴向应力 Pa' if chinese else 'Axial Stress (Pa)'
    it.command(f"plot '{target}' item modify 1 axis-x label '{x_label}'")
    it.command(f"plot '{target}' item modify 1 axis-y label '{y_label}'")

    if stage not in LOADED_STAGES:
        # 改进 2: no histories exist yet, so the bound chart would draw an empty
        # axis box; hide it instead of shipping a blank frame.
        it.command(f"plot '{target}' item modify 1 active off")

    # Chart caption: item 1 previously had no legend title of its own, so a reader
    # could not tell which curve it was. It gets one now, tagged with the stage.
    tag = '(RockTesting3D ' + str(stage) + ') '
    chart_cap = tag + ('轴向应力 随 轴向应变' if chinese else 'Axial stress vs axial strain')
    try:
        _legend(it, target, 1, chart_cap)
    except Exception:  # noqa: BLE001 - a refused chart legend must not abort
        pass

    _legend(it, target, 2, heading)
    frac = '裂隙 按 DFN 名称' if chinese else 'Cracks by DFN name'
    _legend(it, target, 3, frac)

    it.command(f"plot '{target}' export bitmap filename '{out_png}' "
               f"size {SIZE[0]} {SIZE[1]}")
    return {'recipe': 'diag_rocktesting3d_official_copy', 'source': source,
            'png': out_png, 'stage': stage, 'composition': 'system'}


def figures(stage):
    """One figure per stage; the suffix must be a bare token (closeout compares ids)."""
    if stage not in STAGE_CAPTION:
        raise ValueError('No figure plan for stage ' + str(stage))
    return [('system', 'system', STAGE_CAPTION[stage][1])]


FIGURES = [(s, 'system', STAGE_CAPTION[s][1]) for s in STAGES]

RECIPE = diag_rocktesting3d_official_copy
