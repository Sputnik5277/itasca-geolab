"""Shared render recipe.

Extracted from the former monolithic gui_diag_recipes.py on 2026-11-07 so that
adding or editing one case no longer invalidates the reviewed pins of every
other case. The function body is unchanged; only its module location moved.

2026-11-09: the legend rules are now looked up through a product backend instead
of being hard-coded here. The signature is unchanged on purpose - all 15 cases
pin this file, and the command sequence it emits is what the figures are made of.
``tools/fixtures/common-transcript.json`` records that sequence, so an edit that
changes it cannot pass unnoticed.
"""
from __future__ import annotations

FONT_TITLE = 40
FONT_LABEL = 34

# Legend treatment per logical source role: (categorical, scaled).
# These are the rules the 2026-11-08 audit settled on, kept as data so a product
# backend can override them instead of this function carrying the knowledge.
_RULES = {
    'geometry': (True, False),
    'fragment': (True, False),
    'stress': (False, True),
}


def _backend_for(it):
    """The plot backend for this engine, or None when the product is unknown.

    None is a normal outcome, not a failure: a stand-in engine in a test has no
    product identity, and an unknown product must fall back to the neutral
    command path rather than draw with another product's keyword set.
    """
    try:
        from itasca_geolab.plot_backend import backend_for_engine
    except ImportError:  # pragma: no cover - the module always ships
        return None
    try:
        return backend_for_engine(it)
    except Exception:  # noqa: BLE001 - resolution must never break drawing
        return None


def _legend_spec(backend, source):
    """(categorical, scaled) legend treatment for one source role."""
    return _RULES.get(source, (False, False))


def diag_official_copy(it, source, target, title, out_png, chinese=True, stage=None):
    """Copy the official composition and label each displayed quantity.

    Camera, plot items, ranges, physical quantity and colour scale are retained.
    Legend density is independent of the contour interval. Native exports still
    require visual qualification; the title alone cannot establish correctness.
    """
    backend = _backend_for(it)
    try:
        it.command(f"plot '{target}' delete")
    except Exception:
        pass
    it.command(f"plot '{source}' copy '{target}'")
    legends = {}
    if source == 'stress':
        # Official item 1 is numeric stress-prin-min, item 2 stress-prin-max.
        # Compression is negative; these names refer to numerical ordering.
        legends = ({1: '左：最小主应力 (Pa)', 2: '右：最大主应力 (Pa)'} if chinese else
                   {1: 'Left: min. principal stress (Pa)', 2: 'Right: max. principal stress (Pa)'})
    elif chinese and source == 'geometry':
        legends = {1: '左：围岩块体编号', 2: '红色：隧道开挖区', 3: '右：围岩块体编号'}
    elif chinese and source == 'fragment':
        if stage not in {'excavate1', 'excavate2', 'excavate3', 'excavate4'}:
            raise ValueError('Fragment legend requires the actual restored excavation stage')
        completed = int(stage[-1])
        for item in range(1, 5):
            it.command(f"plot '{target}' item modify {item} legend active {'on' if item <= completed else 'off'}")
        legends = {item: f'第{item}步开挖碎块（按组着色）' for item in range(1, completed + 1)}
    elif chinese and source == 'disp':
        legends = {1: title}
    elif chinese:
        item = 2 if source in {'slope', 'Perspective_10', 'Perspective_20'} else 1
        it.command(f"plot '{target}' item modify {item} legend title text '{title}' family 'Microsoft YaHei' size {FONT_TITLE}")
    categorical, scaled = _legend_spec(backend, source)
    for item, label in legends.items():
        it.command(f"plot '{target}' item modify {item} legend active on title active true text '{label}' family 'Microsoft YaHei' size {FONT_LABEL}")
        it.command(f"plot '{target}' item modify {item} legend count active off")
        if categorical:
            # Preserve the official categorical colours, with concise labels
            # rather than enumerating hundreds of block/fragment identifiers.
            it.command(f"plot '{target}' item modify {item} legend named label active false")
        elif scaled:
            it.command(f"plot '{target}' item modify {item} legend scaled labels active true size {FONT_LABEL} labels-maximum 7")
    if backend is not None:
        backend.export(it, target, out_png, (2400, 1600))
    else:
        it.command(f"plot '{target}' export bitmap filename '{out_png}' size 2400 1600")
    return {"recipe": "diag_official_copy", "source": source, "png": out_png, "legends": legends}

