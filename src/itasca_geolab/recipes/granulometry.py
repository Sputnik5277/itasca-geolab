"""granulometry render recipe.

Extracted from the former monolithic gui_diag_recipes.py on 2026-11-07 so that
adding or editing one case no longer invalidates the reviewed pins of every
other case. The function body is unchanged; only its module location moved.
"""
from __future__ import annotations

def diag_granulometry_psd(it, source, target, title, out_png, chinese=True, stage=None,
                          size=(2400, 1600)):
    """Copy the official 'system' composition: ball assembly plus PSD table.

    The official project already ships the exact figure the manual page shows as
    Figure 2 -- one Ball item (the generated assembly) and one Table item
    carrying the three curves (experimental, RosinRammler, numerical). Copying
    that plot therefore preserves the official curve colours, axis labels and
    the ball colouring; only the legend headings are retitled so the quantity
    and its unit cannot be misread.

    Item order on the official plot is 1 = Ball Plot, 2 = table.
    """
    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass
    it.command(f"plot '{source}' copy '{target}'")
    balls = '生成球阵（按半径着色，共 54810 球）' if chinese else 'Generated assembly (coloured by radius, 54810 balls)'
    psd = '累计通过质量分数 vs 粒径 (m)' if chinese else 'Cumulative mass fraction passing vs diameter (m)'
    cmds = [
        f"plot '{target}' item modify 1 legend title text '{balls}' family 'Microsoft YaHei' size 40",
        f"plot '{target}' item modify 2 legend title text '{psd}' family 'Microsoft YaHei' size 40",
        f"plot '{target}' item modify 2 legend active on",
        f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}",
    ]
    for command in cmds:
        it.command(command)
    return {"recipe": "diag_granulometry_psd", "source": source, "png": out_png,
            "legends": {1: balls, 2: psd}}

FIGURES = [('system', 'psd', '累计通过质量分数 vs 粒径')]


def figures(stage):
    return FIGURES


# Entry point used by case_render.
RECIPE = diag_granulometry_psd
