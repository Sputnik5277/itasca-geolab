"""arraystrength render recipe.

Extracted from the former monolithic gui_diag_recipes.py on 2026-11-07 so that
adding or editing one case no longer invalidates the reviewed pins of every
other case. The function body is unchanged; only its module location moved.
"""
from __future__ import annotations

def diag_arraystrength_ball(it, source, target, title, out_png, chinese=True, stage=None,
                            size=(2400, 1600)):
    """FCC array strength diagnostics: ball displacement plus contact force.

    The official project ships exactly one result-agnostic plot ('system2': a
    single flat-colour Ball item plus axes), and the official page carries only
    two geometry sketches -- there is no official result figure to copy. This
    view is therefore a declared addition, built from the restored state with
    display commands only, and it must never be presented as an official figure.

    Item 1 colours the balls by displacement magnitude: the array fails by
    opening gaps along two perpendicular planes, so the displacement field is
    the direct visual counterpart of the measured principal-stress ratio.
    Item 2 draws the contact force network, which is what the measurement sphere
    integrates into the stress tensor.

    Verified on the live engine (2026-11-07):
      - 'item create ball color-by vector-attribute <attr> quantity mag
        color-options scaled ramp rainbow' is accepted at create time
      - 'item create contact force' is NOT valid ('Unused extra parameter 6');
        the keyword is plain 'contact', and the force colouring is applied with
        'item modify <i> color-by vector-attribute force quantity mag'
      - ball items accept 'legend count' and 'legend scaled labels'
    """
    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass
    disp = '球体位移大小 (m)' if chinese else 'Ball displacement magnitude (m)'
    force = '接触力大小 (N)' if chinese else 'Contact force magnitude (N)'
    # 'color-options' must never be the last clause of the command: when it ends
    # the line the engine silently drops the color-by and the item falls back to
    # a flat colour, which is exactly the "both legend ends read 0.00E+00"
    # symptom seen on the first attempt. Each color-by is therefore followed by
    # an explicit 'legend active on' clause, and the range is pinned to
    # automatic so the ramp spans the real data instead of 0..0.
    cmds = [
        f"plot create '{target}'",
        f"plot '{target}' clear",
        f"plot '{target}' background 'white'",
        f"plot '{target}' legend active true placement right",
        f"plot '{target}' item create ball color-by vector-attribute 'displacement' "
        f"quantity mag color-options scaled ramp rainbow minimum automatic maximum automatic "
        f"legend active on",
        f"plot '{target}' item modify 1 legend title text '{disp}' family 'Microsoft YaHei' size 40",
        f"plot '{target}' item modify 1 legend scaled labels active on size 34 labels-maximum 6",
        f"plot '{target}' item create contact color-by vector-attribute 'force' quantity mag "
        f"color-options scaled ramp rainbow minimum automatic maximum automatic "
        f"legend active on",
        f"plot '{target}' item modify 2 legend title text '{force}' family 'Microsoft YaHei' size 40",
        f"plot '{target}' item modify 2 legend scaled labels active on size 34 labels-maximum 6",
        f"plot '{target}' view center (0,0,0)",
        f"plot '{target}' view eye (0,-150,60)",
        f"plot '{target}' view distance 200",
        f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}",
    ]
    for command in cmds:
        it.command(command)
    return {"recipe": "diag_arraystrength_ball", "source": source, "png": out_png,
            "legends": {1: disp, 2: force}}

FIGURES = [('array', 'ball', '球体位移与接触力')]


def figures(stage):
    return FIGURES


# Entry point used by case_render.
RECIPE = diag_arraystrength_ball
