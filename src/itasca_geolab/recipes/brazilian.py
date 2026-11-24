"""Render recipe for Brazilian Splitting test case (PFC2D).

Built directly upon the PlotBackend plugin architecture:
  - Base composition borrowed from official Rock Testing: 'the system'
  - Item styling, bilingual YaHei typography, and export driven by PFC2D plugin
"""
from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[3])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from plugins import get_backend_for_port

PLOTS = {
    'unbonded': ('试样初始成样状态（未胶结）',
                 'Specimen initial unbonded state'),
    'failure-main': ('巴西劈裂宏观破坏形态（中心竖向张拉贯通）',
                     'Macroscopic tensile split failure mode'),
    'failure-cracks': ('破裂裂隙网络（按拉伸/剪切类型着色）',
                       'Crack network by failure mode (tensile vs shear)'),
    'curve-force-disp': ('载荷-位移与抗拉强度演化全景曲线',
                         'Tensile stress and force-displacement curve'),
}

SIZE = (2400, 1600)

def diag_brazilian_official_copy(it, source: str, target: str, title: str, out_png: str,
                                chinese: bool = True, stage: str | None = None):
    backend = get_backend_for_port(9014) # 获取 PFC2D 插件后端
    
    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass
        
    # 1. 继承官方正交机位与基础球体
    base_plot = backend.copy_source("system") # 'the system'
    try:
        it.command(f"plot '{base_plot}' copy '{target}'")
    except Exception:
        # Fallback if 'the system' was not restored from prj
        it.command(f"plot create '{target}'")
        it.command(f"plot '{target}' item create ball")

    it.command(f"plot '{target}' background 'white'")
    it.command(f"plot '{target}' legend active true placement right")
    
    caption = PLOTS[source][0] if chinese else PLOTS[source][1]
    
    if source == 'unbonded':
        it.command(f"plot '{target}' item modify 1 legend active on title text '{caption}' family 'Microsoft YaHei' size 40")
    elif source == 'failure-main':
        it.command(f"plot '{target}' item modify 1 legend active on title text '{caption}' family 'Microsoft YaHei' size 40")
        it.command(f"plot '{target}' item create fracture color-by text-attribute 'dfn name'")
        it.command(f"plot '{target}' item modify 2 legend active on title text '破裂裂纹 DFN' family 'Microsoft YaHei' size 34")
    elif source == 'failure-cracks':
        it.command(f"plot '{target}' item modify 1 active off")
        it.command(f"plot '{target}' item create fracture color-by text-attribute 'dfn name'")
        it.command(f"plot '{target}' item modify 2 legend active on title text '{caption}' family 'Microsoft YaHei' size 40")
    elif source == 'curve-force-disp':
        x_label = '位移 (mm)' if chinese else 'Displacement (mm)'
        y_label = '抗拉强度 (MPa)' if chinese else 'Tensile Stress (MPa)'
        it.command(f"plot '{target}' item modify 1 active off")
        it.command(f"plot '{target}' item create chart-history history '1' vs '2'")
        it.command(f"plot '{target}' item modify 2 axis-x label '{x_label}'")
        it.command(f"plot '{target}' item modify 2 axis-y label '{y_label}'")
        it.command(f"plot '{target}' item modify 2 legend active on title text '{caption}' family 'Microsoft YaHei' size 40")
        
    # 2. 统一由插件执行导出
    backend.export(it, target, out_png, SIZE)
    return {'recipe': 'diag_brazilian_official_copy', 'source': source, 'png': out_png, 'stage': stage}

def figures(stage: str):
    if stage == 'unbonded':
        return [('unbonded', 'unbonded', PLOTS['unbonded'][1])]
    elif stage == 'failure':
        return [
            ('failure-main', 'failure-main', PLOTS['failure-main'][1]),
            ('failure-cracks', 'failure-cracks', PLOTS['failure-cracks'][1]),
            ('curve-force-disp', 'curve-force-disp', PLOTS['curve-force-disp'][1]),
        ]
    return []

FIGURES = [(k, k, PLOTS[k][1]) for k in PLOTS]
RECIPE = diag_brazilian_official_copy
