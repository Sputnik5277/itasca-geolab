"""Native 3D panels: region layout is independent of selected quantities."""

from .native_plot_layout import LEGACY_LAYOUT, panel_regions
from .plot_composition import (
    PlotCompositionError,
    _curve,
    _panel_specs,
    _text,
    composition_requirements,
)
from .plot_style_contract import MULTI_HISTORY_COLORS

DEFAULT_LAYOUT = LEGACY_LAYOUT
DEFAULT_STYLE = {
    "background": "source",
    "font_family": "Microsoft YaHei",
    "font_size": 12,
    "line_width": 2,
    "legend": "source_system_only",
}


def _reject(message):
    raise PlotCompositionError("unsupported_softbonded_plot", message)


def quantity_label(key, binding):
    direction = binding["component"][0].upper()
    quantity = "正应力" if ".stress." in key else "应变"
    unit = "Pa，" if binding["unit"] == "Pa" else ""
    return direction + "向" + quantity + "（" + unit + "压正拉负）"


def compile_composition(request, context):
    """Compatibility entry retaining the strict SoftBonded source profile."""
    from .native_3d_plot import compile_composition as compile_native

    return compile_native(request, context, profile="softbonded")
