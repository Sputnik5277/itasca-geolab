"""Render recipe for the Sleeved Triaxial Test, copied from the official plots.

The official project stores four plots, decoded into evidence/official-plots/:

  ModelGeometry  (ID 1) : 3 items - the BPM inside the sleeve, plus a facet item
  TestResults    (ID 2) : 3 items - a chart (X "% Strain" 0..1.8, Y "Stress (Pa)"
                          0..3.5e6, one black series) + broken bonds + geometry
  ContactForces  (ID 3) : 2 items - contact force vectors + facet item
  Displacements  (ID 4) : 2 items - displacement contour + geometry

Per the standing rule, the starting point is the official plot: this recipe
COPIES the official plot by name and only changes what must change (legend text
and, for the cn figure, the axis captions). It does not rebuild the composition.

Official axis limits are fixed, not automatic: X 0..1.8 %, Y 0..3.5e6 Pa. They are
kept as-is so the reproduced figure is directly comparable with the official one.
"""

# Official plot name -> (figure suffix, Chinese caption, English caption)
PLOTS = {
    'ModelGeometry': ('geometry', '模型几何：套筒内的胶结颗粒试样', 'Model geometry: the BPM inside the sleeve'),
    'ContactForces': ('contact-forces', '接触力矢量（按力方向绘制）', 'Contact force vectors (drawn along the force direction)'),
    'Displacements': ('displacements', '位移云图', 'Displacement contour'),
    'TestResults': ('test-results', '应力-应变响应与破断胶结', 'Stress-strain response and broken bonds'),
}

# The chart item index inside TestResults (1-based, as the engine counts items).
CHART_ITEM = 1

# How many legend-bearing items each copied page actually has. Measured on the
# live engine (2026-08): ModelGeometry 3, ContactForces 2, Displacements 2.
# Asking for an item beyond that fails with "Parameter 5 falls outside of allowed
# range", so the counts are declared here instead of being guessed per render.
ITEM_COUNT = {'ModelGeometry': 3, 'ContactForces': 2, 'Displacements': 2, 'TestResults': 3}

# Per-language legend caption for the spatial pages. Nothing here is decorative:
# these pages carry no other text channel, so this caption is what makes the
# Chinese figure a Chinese figure rather than a copy of the English one.
CAPTIONS = {
    'ModelGeometry': ('(SleevedTriaxial) 试样总览 颗粒与套筒', '(SleevedTriaxial) specimen overview'),
    'ContactForces': ('(SleevedTriaxial) 接触力矢量', '(SleevedTriaxial) contact force vectors'),
    'Displacements': ('(SleevedTriaxial) 位移云图', '(SleevedTriaxial) displacement contour'),
}

SIZE = (2400, 1600)


def diag_sleeved_official_copy(it, source, target_name, title, out_png, chinese=True, stage=None):
    """Copy the official plot and label it; no composition is rebuilt."""
    try:
        it.command("plot '" + target_name + "' delete")
    except Exception:
        pass
    it.command("plot '" + source + "' copy '" + target_name + "'")
    commands = [
        "plot '" + target_name + "' background 'white'",
        "plot '" + target_name + "' legend active true placement right",
    ]
    suffix, cn, en = PLOTS[source]
    heading = cn if chinese else en
    if heading:
        commands.append("plot '" + target_name + "' title text '" + heading + "'")
    # The chart keeps its official fixed limits; only the captions are localised.
    if source == 'TestResults':
        commands.extend([
            "plot '" + target_name + "' item modify " + str(CHART_ITEM) + " axis-x label '"
            + ('轴向应变 单位 %' if chinese else 'Axial Strain unit %') + "'",
            "plot '" + target_name + "' item modify " + str(CHART_ITEM) + " axis-y label '"
            + ('轴向应力 单位 Pa' if chinese else 'Axial Stress unit Pa') + "'",
        ])
    # A caption on the item legend is the only text route that reaches the bitmap.
    # Each call is guarded so an item that has no legend cannot abort the render.
    if source in ITEM_COUNT and source != 'TestResults':
        label = CAPTIONS[source][0 if chinese else 1]
        if stage:
            label = label.replace('(SleevedTriaxial)', '(SleevedTriaxial ' + str(stage) + ')')
        for item in range(1, ITEM_COUNT[source] + 1):
            try:
                it.command("plot '" + target_name + "' item modify " + str(item)
                           + " legend title text '" + label
                           + "' family 'Microsoft YaHei' size 40")
            except Exception:  # noqa: BLE001 - keep rendering the rest
                continue
    commands.append("plot '" + target_name + "' export bitmap filename '" + out_png
                    + "' size " + str(SIZE[0]) + " " + str(SIZE[1]))
    for command in commands:
        it.command(command)
    return {"recipe": "diag_sleeved_official_copy", "source": source, "png": out_png, "stage": stage}


FIGURES = [(name, PLOTS[name][0], PLOTS[name][2]) for name in PLOTS]


def figures(stage):
    """All four official plots for every stage: they are the case's whole output."""
    return FIGURES


RECIPE = diag_sleeved_official_copy
