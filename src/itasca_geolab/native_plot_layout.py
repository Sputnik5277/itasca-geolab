"""Native PFC3D chart allocations, independent of quantities and rendering code."""

import math

from .plot_composition import PlotCompositionError

LEGACY_LAYOUT = {
    "kind": "native_3d_system_inset",
    "chart_rect_percent": [4, 76, 66, 20],
    "model_projection": "preserve_source",
}
MODEL_BAND = [0, 25, 100, 50]


def _fail(message):
    raise PlotCompositionError("unsupported_softbonded_layout", message)


def _overlap(a, b):
    return min(a[0] + a[2], b[0] + b[2]) > max(a[0], b[0]) and min(a[1] + a[3], b[1] + b[3]) > max(a[1], b[1])


def _legacy_regions(layout, panel_ids):
    if layout == LEGACY_LAYOUT:
        if len(panel_ids) != 1:
            _fail("Legacy inset requires one panel")
        return [{"panel_id": panel_ids[0], "allocated_percent": [4, 76, 66, 20], "native_percent": [4, 76, 66, 16]}]
    if (
        not isinstance(layout, dict)
        or set(layout) - {"kind", "columns", "regions", "model_projection"}
        or layout.get("kind") != "native_3d_bands"
        or layout.get("model_projection") != "preserve_source"
        or type(layout.get("columns")) is not int
        or layout["columns"] not in (1, 2)
    ):
        _fail("Use native_3d_bands with one or two columns and preserve_source")
    columns = layout["columns"]
    if len(panel_ids) != 2 * columns or len(set(panel_ids)) != len(panel_ids):
        _fail("Each band slot must map exactly once to a unique panel")
    slots = (
        [[4, 80, 92, 17], [4, 3, 92, 19]]
        if columns == 1
        else [[4, 80, 44, 17], [52, 80, 44, 17], [4, 3, 44, 19], [52, 3, 44, 19]]
    )
    slots = layout.get("regions", slots)
    if not isinstance(slots, list) or len(slots) != len(panel_ids):
        _fail("Region count must equal panel count")
    result = []
    for i, (pid, rect) in enumerate(zip(panel_ids, slots)):
        if (
            not isinstance(rect, list)
            or len(rect) != 4
            or any(type(v) is not int or not math.isfinite(v) for v in rect)
        ):
            _fail("Native regions require four integer screen percentages")
        x, y, w, h = rect
        if x < 0 or y < 0 or w < 20 or h < 12 or x + w > 100 or y + h > 100:
            _fail("Region is out of bounds or too small")
        if (not layout.get("allow_inset", False) and _overlap(rect, MODEL_BAND)) or (i < columns and y < 75) or (i >= columns and y + h > 25):
            _fail("Charts must stay in their bands and preserve the central 3D model region")
        if any(_overlap(rect, old["allocated_percent"]) for old in result):
            _fail("Chart regions overlap")
        result.append({"panel_id": pid, "allocated_percent": list(rect), "native_percent": [x, y, w, h - 4]})
    return result


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _normalized_rect(rect):
    if not isinstance(rect, list) or len(rect) != 4 or not all(_finite(v) for v in rect):
        _fail("Slot rect requires four finite normalized numbers")
    x, y, w, h = rect
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > 1 + 1e-12 or y + h > 1 + 1e-12:
        _fail("Slot rectangle is outside the normalized canvas")
    edges = [int(math.floor(v * 100 + 0.5)) for v in (x, y, x + w, y + h)]
    left, top, right, bottom = edges
    if not (0 <= left < right <= 100 and 0 <= top < bottom <= 100):
        _fail("Slot collapses on the native integer-percent grid")
    return [left, 100 - bottom, right - left, bottom - top]


def fixed_x_range(value):
    """A display-coordinate range; values never change the underlying history."""
    if not isinstance(value, list) or len(value) != 2 or not all(_finite(v) for v in value) or value[0] >= value[1]:
        _fail("x_range needs two finite increasing display-coordinate values")
    return list(value)


def _row_slots(ids, y, height):
    if not ids:
        return []
    gap, margin = .02, .04
    width = (1 - 2 * margin - gap * (len(ids) - 1)) / len(ids)
    return [{"panel_id": pid, "rect": [margin + n * (width + gap), y, width, height]}
            for n, pid in enumerate(ids)]


def panel_regions(layout, panel_ids):
    """Map declared chart slots to native rectangles, without transforming 3D.

    Rectangles use normalized top-left coordinates and integer-percent edge
    quantization. model_protection_rect is a collision guard only: preserving
    the native source does not create an isolated model viewport.
    """
    if not isinstance(layout, dict) or layout.get("kind") != "native_3d_slots":
        return _legacy_regions(layout, panel_ids)
    if (set(layout) - {"kind", "model_projection", "coordinate_system", "slots", "preset", "top_count",
                       "model_protection_rect", "allow_inset", "shared_x_range", "axis_clearance"}
            or layout.get("model_projection") != "preserve_source"
            or layout.get("coordinate_system", "normalized_top_left") != "normalized_top_left"):
        _fail("Use normalized native chart slots with preserve_source model projection")
    if not 1 <= len(panel_ids) <= 10 or len(set(panel_ids)) != len(panel_ids):
        _fail("Need 1..10 unique panel IDs")
    if type(layout.get("allow_inset", False)) is not bool:
        _fail("allow_inset must be an explicit boolean")
    if "shared_x_range" in layout:
        fixed_x_range(layout["shared_x_range"])
    clearance = layout.get("axis_clearance", .04)
    if not _finite(clearance) or not 0 <= clearance <= .1:
        _fail("axis_clearance must be a normalized height in 0..0.1")
    clearance_percent = int(math.floor(clearance * 100 + .5))
    protection = _normalized_rect(layout.get("model_protection_rect", [0, .25, 1, .5]))
    slots = layout.get("slots")
    if slots is not None:
        if "preset" in layout or "top_count" in layout:
            _fail("Use explicit slots or a preset, never both")
    else:
        preset = layout.get("preset", "band_grid")
        if preset in {"model-with-bottom-row", "1-top-2-bottom"}:
            if "top_count" in layout or (preset == "1-top-2-bottom" and len(panel_ids) != 2):
                _fail("1-top-2-bottom preserves one source model and requires two bottom charts")
            slots = _row_slots(panel_ids, .78, .19)
        elif preset in {"2-top-1-bottom", "model-with-top-row"}:
            if "top_count" in layout or (preset == "2-top-1-bottom" and len(panel_ids) != 2):
                _fail("2-top-1-bottom preserves one source model and requires two top charts")
            slots = _row_slots(panel_ids, .03, .19)
        elif preset in {"1-left-2-right", "model-with-right-col"}:
            layout["allow_inset"] = True
            gap, margin = .02, .04
            h = (1 - 2 * margin - gap * (len(panel_ids) - 1)) / len(panel_ids)
            slots = [{"panel_id": pid, "rect": [.55, margin + n * (h + gap), .41, h]}
                     for n, pid in enumerate(panel_ids)]
        elif preset in {"pip-overlay", "pip-inset"}:
            layout["allow_inset"] = True
            slots = [{"panel_id": pid, "rect": [.65, .03 + n * .30, .31, .28]}
                     for n, pid in enumerate(panel_ids)]
        elif preset == "band_grid":
            count = layout.get("top_count", (len(panel_ids) + 1) // 2)
            if type(count) is not int or not 0 <= count <= len(panel_ids):
                _fail("top_count must partition the selected panels")
            slots = _row_slots(panel_ids[:count], .03, .17) + _row_slots(panel_ids[count:], .78, .19)
        else:
            _fail("Unknown native chart slot preset")
    if not isinstance(slots, list) or len(slots) != len(panel_ids):
        _fail("Each panel needs exactly one slot")
    by_id = {}
    for slot in slots:
        if not isinstance(slot, dict) or set(slot) != {"panel_id", "rect"}:
            _fail("Each slot needs panel_id and rect only")
        pid = slot["panel_id"]
        if not isinstance(pid, str) or pid not in panel_ids or pid in by_id:
            _fail("Slots must map exactly once to the selected panel IDs")
        allocated = _normalized_rect(slot["rect"])
        x, y, w, h = allocated
        if w < 5 or h - clearance_percent < 5:
            _fail("Slot is too small after native quantization and exponent clearance")
        if not layout.get("allow_inset", False):
            if _overlap(allocated, protection):
                _fail("Chart intersects the model protection rectangle; inset requires explicit allow_inset")
            if any(_overlap(allocated, r["allocated_percent"]) for r in by_id.values()):
                _fail("Chart slots overlap; inset requires explicit allow_inset")
        by_id[pid] = {"panel_id": pid, "requested_rect": list(slot["rect"]),
                     "allocated_percent": allocated, "native_percent": [x, y, w, h - clearance_percent]}
    return [by_id[pid] for pid in panel_ids]
