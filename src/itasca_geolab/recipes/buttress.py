"""buttress render recipe.

Extracted from the former monolithic gui_diag_recipes.py on 2026-11-07 so that
adding or editing one case no longer invalidates the reviewed pins of every
other case. The function body is unchanged; only its module location moved.
"""
from __future__ import annotations

def diag_buttress_system(it, source, target, title, out_png, chinese=True, stage=None,
                        size=(2400, 1600)):
    """Copy the official 'the_system' composition for the flying-buttress stages.

    Engine item order on the official plot is fixed and was read back from the
    restored model: 1 = contact force magnitude, 2 = block displacement
    magnitude, 3 = block displacement arrows. Camera, ranges, colour ramps and
    item visibility stay as shipped by the official project; only the legend
    headings are retitled so the quantity and unit cannot be misread, and the
    item-2 heading (absent in the official figures) is switched off.

    Units follow the official data set, which works in MPa/m/s with the mass
    unit scaled by 1e6 (density 0.0025 == 2500 kg/m3). A contact force is then
    reported in MN and a block displacement in m.
    """
    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass
    it.command(f"plot '{source}' copy '{target}'")
    # The official Plot stores no legend placement, so the copy inherits the engine
    # default rather than the right-hand slot. State it explicitly, the same way the
    # 'contacts' branch below does, so both views of this case agree.
    it.command(f"plot '{target}' legend active true placement right")
    force = '接触力大小 (MN)' if chinese else 'Contact force magnitude (MN)'
    arrows = '刚体块位移矢量 (m)' if chinese else 'Rigid block displacement vectors (m)'
    it.command(f"plot '{target}' item modify 1 legend title text '{force}' "
               f"family 'Microsoft YaHei' size 40")
    it.command(f"plot '{target}' item modify 1 legend count active off")
    it.command(f"plot '{target}' item modify 1 legend scaled labels active on "
               f"size 34 labels-maximum 6")
    it.command(f"plot '{target}' item modify 2 legend active off")
    it.command(f"plot '{target}' item modify 3 legend title text '{arrows}' "
               f"family 'Microsoft YaHei' size 40")
    it.command(f"plot '{target}' item modify 3 legend count active off")
    it.command(f"plot '{target}' item modify 3 legend scaled labels active on "
               f"size 34 labels-maximum 6")
    it.command(f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}")
    return {"recipe": "diag_buttress_system", "source": source, "png": out_png,
            "legends": {1: force, 3: arrows}}


def diag_buttress_contacts(it, source, target, title, out_png, chinese=True, stage=None,
                          size=(2400, 1600)):
    """Supplement: isolate the four bonded 'glued' contact planes.

    The official project ships no separate bonded-contact plot, so this view is
    built from the restored state with display commands only. It is a declared
    addition, never presented as an official figure.

    Verified on the live engine (2026-11-07):
      - the group name in 'range group' MUST be quoted; unquoted raises
        'Unused extra parameter 8'
      - this item type has no 'legend count' modifier
      - a nearly transparent block body is required, otherwise the bonded
        planes float in white space with no structural context
    The view reports Contacts (14), matching the measured bond count.
    """
    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass
    # The label is embedded in a single-quoted command, so it must not contain
    # a single quote itself (an apostrophe truncates the command).
    label = '胶结接触面（glued 组）接触力大小 (MN)' if chinese else 'Bonded planes (glued group), contact force (MN)'
    cmds = [
        f"plot create '{target}'",
        f"plot '{target}' clear",
        f"plot '{target}' background 'white'",
        f"plot '{target}' legend active true placement right",
        f"plot '{target}' item create rblock",
        f"plot '{target}' item modify 1 transparency 92",
        f"plot '{target}' item modify 1 legend active off",
        f"plot '{target}' item create contact",
        f"plot '{target}' item modify 2 color-by vector-attribute 'force' quantity mag",
        f"plot '{target}' item modify 2 range group 'glued'",
        f"plot '{target}' item modify 2 legend title text '{label}' family 'Microsoft YaHei' size 40",
        f"plot '{target}' item modify 2 legend scaled labels active on size 34 labels-maximum 6",
        f"plot '{target}' view center (0,0,16)",
        f"plot '{target}' view eye (0,-67.5,15.7)",
        f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}",
    ]
    for command in cmds:
        it.command(command)
    return {"recipe": "diag_buttress_contacts", "source": source, "png": out_png}

FIGURES = [('the_system', 'system', 'contact force / block displacement')]


def figures(stage):
    plan = list(FIGURES)
    if stage == 'buttress_initial':
        # Only the initial state carries the pristine 'glued' contact groups.
        plan.append(('glued', 'contacts', 'bonded contact planes'))
    return plan


# Entry points used by case_render. The system view and the bonded-plane
# supplement are different drawings, so the router asks for one by source.
def recipe_for(source):
    return diag_buttress_system if source == 'the_system' else diag_buttress_contacts
