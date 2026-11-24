"""slidingwedge render recipe.

Extracted from the former monolithic gui_diag_recipes.py on 2026-11-07 so that
adding or editing one case no longer invalidates the reviewed pins of every
other case. The function body is unchanged; only its module location moved.
"""
from __future__ import annotations

def diag_slidingwedge_system(it, source, target, title, out_png, chinese=True, stage=None,
                            size=(2400, 1600)):
    """Copy the official 'the_system' composition for the sliding-wedge stages.

    Official plot items: 1 = rigid blocks coloured by id, 2 = the wedge
    displacement history. Camera, axes, ranges and the colour ramp stay as
    shipped by the official project; only the legend headings are retitled so
    the displayed object and unit cannot be misread.
    """
    # 2026-11-08 美化：原版对照在 evidence/_baseline-official-20261108/（6 张）。
    # 只加「右侧图例 + 案例阶段前缀 + 统一字号」，构图与色标零改动。
    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass
    it.command(f"plot '{source}' copy '{target}'")
    it.command(f"plot '{target}' background 'white'")
    it.command(f"plot '{target}' legend active true placement right")
    tag = '(SlidingWedge ' + str(stage) + ') ' if stage else '(SlidingWedge) '
    blocks = tag + ('刚体块编号 楔形体为 4 号' if chinese else 'Rigid block id, wedge = block 4')
    hist = {'ini': ('楔形体 z 位移 (m)', 'Wedge z displacement (m)')}.get(stage,
            ('楔形体 z 位移 (m)', 'Wedge z displacement (m)'))
    label_hist = tag + (hist[0] if chinese else hist[1])
    it.command(f"plot '{target}' item modify 1 legend title text '{blocks}' "
               f"family 'Microsoft YaHei' size 40")
    it.command(f"plot '{target}' item modify 1 legend count active on")
    it.command(f"plot '{target}' item modify 2 legend title text '{label_hist}' "
               f"family 'Microsoft YaHei' size 40")
    it.command(f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}")
    return {"recipe": "diag_slidingwedge_system", "source": source, "png": out_png}

FIGURES = [('the_system', 'system', 'block id / wedge displacement history')]


def figures(stage):
    return FIGURES


# Entry point used by case_render.
RECIPE = diag_slidingwedge_system
