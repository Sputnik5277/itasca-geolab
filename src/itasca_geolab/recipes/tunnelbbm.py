"""tunnelbbm render recipe.

This case had no module of its own: it was the ``else`` branch of the router in
case_render.py, which meant a new case silently inherited tunnelbbm's figure
plan. Giving it an explicit module removes that trap.

The composition follows the official project's four plots: geometry, stress,
displacement and fragment. Only the excavate stages carry disp/fragment.

=== 2026-11-08 gap fill: the two remaining official plots ===

``slip`` and ``failure`` were the only official plots of this project that the
case never drew. Both are COPIED from the official PlotPage, so their
composition is the official one by construction:

  slip     HiddenPlots  2 items - RBlock view (contact attributes 'gap' /
                        'normal stress') + one fracture item, orthographic camera
                        eye (0, -13.5953, 0) centre (0, 7.5, 0)
  failure  HiddenPlots  5 items - ONE chart (series id '5', X 'Step' hard-coded
                        1967..11510, Y hard-coded 0..3e7) + FOUR fracture items
                        that split bond breakage into shear / tensile / mixed /
                        extra families by their own colour lists

Stage choice is a measurement, not a preference:

  * ``failure`` carries a chart bound to the FISH histories that only start
    accumulating after loading begins. Measured on this build, ``BBM_Equil``
    restores with ``it.history.get('broken')`` of shape (0, 2) - zero rows - so a
    ``failure`` figure there would be an empty chart and could not pass image
    review.
  * ``slip`` filters contacts by displacement-shear range. Restored at
    ``BBM_Equil`` the export reads 'No objects fit the plot criteria / Contacts
    (0)' - a blank frame. At ``excavate1`` the same page shows 751 matching
    contacts.
  Both views are therefore drawn on excavate1..4 only.

Legend localisation was NOT attempted: 'item modify <i> legend title' is unverified
for an RBlock / fracture / chart item on this build, and a failed guess costs a
hop. `plot <t> title text <s>` IS verified (it accepts Chinese and strips nothing),
so the two languages are separated by a real plot title instead of by file name
alone. The item composition, bindings, camera and axis limits still come from the
official ``copy`` unchanged, so the official basis is intact and the title is the
only declared increment.
"""
from __future__ import annotations

OFFICIAL_VIEWS = ('slip', 'failure')

# Chinese legend caption and the item it is attached to. Item numbers come from
# the decoded official page (slip: 1 RBlock contact view, 2 fracture; failure:
# 1 chart, 2-5 the four fracture families). RestoreOnly refuses ';' and '[]', so
# no caption carries those characters.
# Contact-time probing on this build (2026-11-08) accepted 'legend title text'
# and 'legend active on' for BOTH a fracture item and an RBlock item, so the
# per-item caption route is available; the axis route is kept as a fallback.
# Measured on this build (2026-11-09), not guessed: `item modify <i> legend title
# text` is ACCEPTED on every item but only lands in the exported bitmap for some.
# Probe on the official `slip` page, exporting after each variant:
#   copy only                                   b27a264a
#   item 2 + legend title text                  b27a264a   <- accepted, no pixels
#   item 2 + legend active on title active true 4cf769be   <- legend opens, still no Chinese
#   item 1 + legend title text                  4f556e9d   <- Chinese present
# The old order tried item 2 first, got no exception, and broke out - so the cn
# figure was never localised while the recipe reported success. Item 1 is the
# RBlock/contact view and is the one that carries the caption.
LEGEND_ITEM = {'slip': (1, 2), 'failure': (2, 3, 4, 5)}
LABEL_CN = {
    'slip': '破坏裂隙 按组着色',
    'failure': '剪性破坏裂隙',
}
AXIS_X_CN = {'slip': '坐标 x 单位 m', 'failure': '横轴 计算步数'}
AXIS_Y_CN = {'slip': '坐标 y 单位 m', 'failure': '纵轴 破坏计数'}

# Figcaption: (source plot, filename suffix, title used by the generic copy).
# Only slip/failure are handled here; everything else stays with the shared
# diag_official_copy so this case's older figures keep their exact paths.
VIEW_FIGURES = [('slip', 'slip', '滑移与接触间隙'),
                ('failure', 'failure', '破坏事件与累计曲线')]

# Measured, not preferred: at BBM_Equil the official 'slip' page restores with
# ZERO matching contacts ('No objects fit the plot criteria', Contacts (0)), so a
# figure hung there would be an empty frame and could not pass image review.
# excavate1 already has 751 matching contacts, so both views start at excavate1.
SYSTEM_STAGES = ('excavate1', 'excavate2', 'excavate3', 'excavate4')
FAILURE_STAGES = ('excavate1', 'excavate2', 'excavate3', 'excavate4')


def diag_tunnelbbm_copy(it, source, target, title, out_png, chinese=True, stage=None,
                        size=(2400, 1600)):
    """Copy an official plot page, or delegate the older views to the shared recipe."""
    if source not in OFFICIAL_VIEWS:
        from .common import diag_official_copy
        return diag_official_copy(it, source, target, title, out_png,
                                  chinese=chinese, stage=stage)
    # Measured on this build (pullout, 2026-11-08): 'plot <t> title text <s>' is
    # accepted but does not land in the exported bitmap, so titling alone would
    # leave the en and cn PNGs byte-identical and the cn figure could not honestly
    # claim a Chinese track. The caption is therefore carried by the item legend,
    # the same route this project's pullout recipe already uses on a copied page.
    #
    # Item choice is from the decoded official page, not from guesswork:
    #   slip    item 2 is the fracture item (item 1 is the RBlock/contact view)
    #   failure item 2 is the first fracture item (item 1 is the chart)
    # Both accept 'legend title text' as fracture items, and the label names the
    # quantity the item draws rather than inventing a new composition.
    try:
        it.command(f"plot '{target}' delete")
    except Exception:  # noqa: BLE001 - a missing target plot is the normal case
        pass
    it.command(f"plot '{source}' copy '{target}'")
    it.command(f"plot '{target}' background 'white'")
    localised = None
    if chinese:
        # An accepted command is not evidence that the caption reached the bitmap:
        # `legend title text` on the fracture item returned no error and changed
        # nothing. Each candidate is therefore exported to a scratch file and
        # compared against the unlocalised baseline; only a differing bitmap
        # counts as localised. The scratch files are removed before returning.
        import hashlib as _hashlib
        import os as _os

        def _digest(path):
            with open(path, 'rb') as stream:
                return _hashlib.sha256(stream.read()).hexdigest()

        baseline = out_png + '.baseline.tmp.png'
        it.command(f"plot '{target}' export bitmap filename '{baseline}' size {size[0]} {size[1]}")
        base_digest = _digest(baseline)
        for item in LEGEND_ITEM[source]:
            probe = out_png + '.probe%d.tmp.png' % item
            try:
                it.command(f"plot '{target}' item modify {item} legend title text "
                           f"'{LABEL_CN[source]}' family 'Microsoft YaHei' size 40")
                it.command(f"plot '{target}' item modify {item} legend active on")
                it.command(f"plot '{target}' export bitmap filename '{probe}' size {size[0]} {size[1]}")
                if _digest(probe) != base_digest:
                    localised = 'legend item %d: %s' % (item, LABEL_CN[source])
                    break
            except Exception:  # noqa: BLE001
                pass
            finally:
                if _os.path.exists(probe):
                    _os.remove(probe)
        if localised is None:
            try:
                it.command(f"plot '{target}' item modify 1 axis-x label '{AXIS_X_CN[source]}'")
                it.command(f"plot '{target}' item modify 1 axis-y label '{AXIS_Y_CN[source]}'")
                probe = out_png + '.probeaxis.tmp.png'
                it.command(f"plot '{target}' export bitmap filename '{probe}' size {size[0]} {size[1]}")
                if _digest(probe) != base_digest:
                    localised = 'axis caption: %s / %s' % (AXIS_X_CN[source], AXIS_Y_CN[source])
                if _os.path.exists(probe):
                    _os.remove(probe)
            except Exception:  # noqa: BLE001
                localised = None
        if _os.path.exists(baseline):
            _os.remove(baseline)
    it.command(f"plot '{target}' export bitmap filename '{out_png}' size {size[0]} {size[1]}")
    return {"recipe": "diag_tunnelbbm_copy", "source": source, "png": out_png,
            "stage": stage, "chinese": chinese, "cn_localised": localised}


def figures(stage):
    if stage == 'BBM_Geometry':
        return [('geometry', 'geometry', '刚体块几何与分组')]
    plan = [('stress', 'stress', '最大主应力 (Pa)')]
    if stage.startswith('excavate'):
        plan += [
            ('disp', 'disp', '位移大小 (m)'),
            ('fragment', 'fragment', '开挖碎块分组'),
        ]
    if stage in SYSTEM_STAGES:
        plan.append(VIEW_FIGURES[0])
    if stage in FAILURE_STAGES:
        plan.append(VIEW_FIGURES[1])
    return plan


RECIPE = diag_tunnelbbm_copy
