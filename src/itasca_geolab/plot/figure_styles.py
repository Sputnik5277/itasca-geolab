"""User-built figure entry: model source + plot content + built-in FigureStyle -> one PNG.

Why a separate entry: the generic ``itasca_execute_code`` gate rejects
``plot ... item modify`` and ``export bitmap`` on purpose, because formal figures
of the registered official cases must come from their pinned render entries.
A user's own model has no official project and no pin. This tool is the
registered path for it. It generates a fixed command template, so no caller text
is ever executed, and it refuses any model source that points into a registered
official case's work directory.

Three inputs stay separate:
  model_source  where the model state comes from (live state, or a .sav to restore)
  content       what to draw (item families, colouring, optional view)
  style_id      how it looks (a FigureStyle, nothing about the model)

A style only changes ``plot`` presentation commands. The tool reads the model
back (counts, cycle, position hash) before and after drawing and reports whether
it changed. Each call draws on a fresh plot and deletes it afterwards, so styles
cannot accumulate on a shared plot.

Verified on PFC3D 9.00.184 (ball/wall/contact/clump) and FLAC3D 9.00 (zone). Other products are refused, not assumed.
"""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import math
import os
import re
import struct
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from fastmcp import FastMCP
    from mcp.types import ToolAnnotations
    from pydantic import Field
else:
    try:
        from fastmcp import FastMCP
        from mcp.types import ToolAnnotations
        from pydantic import Field
    except ModuleNotFoundError:
        FastMCP = Any  # type: ignore[assignment,misc]
        ToolAnnotations = Any  # type: ignore[assignment,misc]

        def Field(*args, **kwargs):  # type: ignore[no-redef]
            return None

try:
    from itasca_geolab.contracts import build_error, build_ok
except ModuleNotFoundError:
    def build_error(code: str, message: str, details: dict[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
        return {"ok": False, "error": {"code": code, "message": message, "details": details or {}, **kw}}

    def build_ok(data: Any = None, **kw: Any) -> dict[str, Any]:
        return {"ok": True, "data": data, **kw}


import sys as _sys


def _uf_var(name: str, default):
    mod = _sys.modules.get("itasca_geolab.user_figure")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default


def _uf_call(name: str, fallback, *args, **kwargs):
    mod = _sys.modules.get("itasca_geolab.user_figure")
    fn = getattr(mod, name, None) if mod is not None else None
    if fn is not None and fn is not fallback:
        return fn(*args, **kwargs)
    return fallback(*args, **kwargs)

VERIFIED_PRODUCTS = ("pfc3d", "flac3d")
# Server-side controlled directory for the pre-restore model backup. Never the engine's temp dir.
BACKUP_DIR_ENV = "ITASCA_USER_FIGURE_BACKUP_DIR"
DEFAULT_BACKUP_DIR = "D:/CodexSidecars/itasca-mcp/runtime/backups/user_figure"
ENGINE_TIMEOUT_MS = 180000  # model save/restore of a large .sav can exceed the old 20 s
MAX_SIZE = (4000, 3000)
MIN_SIZE = (200, 150)
FIGURE_KIND = "user-built-figure"  # never "official"


@dataclass(frozen=True)
class FigureStyle:
    style_id: str
    name: str
    description: str
    products: tuple[str, ...]
    dimensions: tuple[str, ...]
    background: str
    legend_placement: str
    legend_family: str
    legend_size: int
    title_size: int
    title_family: str
    wall_transparency: int
    default_size: tuple[int, int]
    show_title: bool = True
    verified: dict[str, Any] = field(default_factory=dict)

    def view(self) -> dict[str, Any]:
        data = asdict(self)
        data["products"] = list(self.products)
        data["dimensions"] = list(self.dimensions)
        data["default_size"] = list(self.default_size)
        return data


STYLES: dict[str, FigureStyle] = {
    s.style_id: s
    for s in (
        FigureStyle(
            style_id="default", name="Default display",
            description="Plain on-screen look: small Arial legend captions, walls 50% transparent so the balls stay visible.",
            products=("pfc3d", "flac3d"), dimensions=("3d",),
            background="white", legend_placement="left",
            legend_family="Arial", legend_size=22, title_size=0, title_family="Arial",
            wall_transparency=50, default_size=(1600, 1000), show_title=False,
        ),
        FigureStyle(
            style_id="paper", name="Paper figure",
            description="Publication look: large Microsoft YaHei legend captions with the figure title, walls 90% transparent.",
            products=("pfc3d", "flac3d"), dimensions=("3d",),
            background="white", legend_placement="left",
            legend_family="Microsoft YaHei", legend_size=40, title_size=44, title_family="Microsoft YaHei",
            wall_transparency=90, default_size=(1600, 1000), show_title=True,
        ),
    )
}

# Families and colourings below are the ones already used by shipped, verified
# PFC3D recipes (ball/wall/contact/clump) or run on a real FLAC3D 9.00 engine (zone),
# and backed by the PlotBackend plugin registry (plot_backend.py).
# Anything else is refused rather than guessed.
FAMILIES = ("ball", "wall", "contact", "clump")
FLAC3D_FAMILIES = ("zone",)


def backend_verified_families(product: str = "pfc3d") -> tuple[str, ...]:
    """Families the product's plugin declares AND this module has a command fragment for."""
    from ..plot_backend import _plugin_registry

    fallback = {"pfc3d": FAMILIES, "flac3d": FLAC3D_FAMILIES}.get(product, ())  # fail closed for every other product
    registry = _plugin_registry()
    if registry is None:
        return fallback
    try:
        backend = registry.resolve(product)
        kw = backend.item_keywords()
        ch = backend.color_channels()
        return tuple(f for f in dict.fromkeys((*FAMILIES, *COLOR_BY)) if f in kw and f in ch)
    except Exception:  # noqa: BLE001
        return fallback

COLOR_BY = {
    "ball": {"none": "", "displacement": "color-by vector-attribute 'displacement' quantity mag",
             "velocity": "color-by vector-attribute 'velocity' quantity mag",
             "group": 'color-by text-attribute "group" Any'},
    "contact": {"none": "", "force": "color-by vector-attribute 'force' quantity mag"},
    "wall": {"none": ""},
    "clump": {"none": ""},
    "zone": {"none": "", "displacement": "contour displacement", "stress-zz": "contour stress-zz"},
}
_BAD = re.compile(r"""['"\\\r\n;]""")  # text fields (title): no backslash either
_BAD_PATH = re.compile(r"""['"\r\n;]""")  # Windows paths legitimately contain backslashes
_SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_SAFE_COLOR = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_LINE_STYLES = ("solid", "dash", "dot", "dash-dot")
_LEGEND_PLACEMENTS = ("left", "right")
_MULTI_CURVE_LAYOUTS = ("left_right", "top_bottom")
_CHART_ARRANGEMENTS = ("stack", "row", "grid")
LEGO_3D_COLOR_BY: dict[str, dict[str, str]] = {
    "ball": {
        "none": "",
        "displacement": 'color-by vector-attribute "displacement" quantity mag color-options scaled ramp blue-cyan-white-yellow-red minimum automatic maximum automatic',
        "velocity": 'color-by vector-attribute "velocity" quantity mag color-options scaled ramp blue-cyan-white-yellow-red minimum automatic maximum automatic',
        "group": 'color-by text-attribute "group" Any color-options named maximum-names 1000000 name-controls true',
        "axial_stress": 'color-by numeric-attribute "extra" 1 color-options scaled ramp blue-white-red minimum automatic maximum automatic',
    },
    "contact": {
        "none": "",
        "force": 'color-by vector-attribute "force" quantity mag color-options scaled ramp blue-cyan-white-yellow-red minimum automatic maximum automatic',
        "model_name": 'color-by text-attribute "model name"',
        "pb_state": 'color-by numeric-property "pb_state" color-options scaled ramp blue-cyan-white-yellow-red minimum 0 maximum 3',
    },
    "wall": {"none": ""},
    "clump": {"none": ""},
    "zone": dict(COLOR_BY["zone"]),
}


NOT_SENT, SENT_KNOWN, SENT_UNKNOWN = "not_sent", "sent_result_known", "sent_result_unknown"

# Set to True right before the request leaves for the engine. Any failure after that point is never "not_sent".
_SENT: contextvars.ContextVar[bool] = contextvars.ContextVar("uf_sent", default=False)


class FigureError(Exception):
    """``dispatched`` is kept for callers: False = never sent, True = sent and the outcome is known.
    ``state`` overrides it; SENT_UNKNOWN means the request was (or may have been) sent and the result is not known."""

    def __init__(self, code: str, message: str, details: dict | None = None, dispatched: bool = False,
                 state: str | None = None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details or {}
        self.state = state or (SENT_KNOWN if dispatched else NOT_SENT)
        self.dispatched = self.state != NOT_SENT


def _fail(exc: FigureError) -> dict[str, Any]:
    hint = {"retry_safe": exc.state == NOT_SENT}
    if exc.state == SENT_UNKNOWN:
        hint["next"] = ("Do NOT retry. The engine may still be running or may have changed the model; "
                        "read the model back (counts/fingerprint) and the output file before doing anything else.")
    return build_error(exc.code, exc.message, {"dispatched": exc.dispatched, "dispatch_state": exc.state,
                                               "figure_kind": FIGURE_KIND, **hint, **exc.details})


_KNOWN_UNVERIFIED = ("flac3d", "3dec", "pfc2d")


def _unverified_products() -> list[str]:
    """Plugin-registered products plus the known-but-unregistered ones, minus the verified set.

    Order is stable: known products first (fixed order), then any extra plugin products sorted.
    """
    names: list[str] = list(_KNOWN_UNVERIFIED)
    try:
        from ..plot_backend import _plugin_registry

        registry = _plugin_registry()
        if registry is not None:
            names.extend(sorted(registry.list_backends()))
    except Exception:  # noqa: BLE001 - listing must never break on a broken plugin tree
        pass
    return [n for n in dict.fromkeys(names) if n not in VERIFIED_PRODUCTS]




XRAY_CRACK_BALL_DEFAULTS: dict[str, Any] = {
    "kind": "ball",
    "color_by": "group",
    "group_colors": {"Default=rock": "wheat", "Default=water": "lightgray"},
    "transparency": 86,
    "legend_active": False,
}

_PANEL_VIEW_PRESETS: dict[str, dict[str, Any]] = {
    "front": {"projection": "perspective", "magnification": 1.0, "center": [0.0, 0.0, 0.0], "eye": [0.0, -0.155, 0.0], "roll": 0.0},
    "top": {"projection": "perspective", "magnification": 1.0, "center": [0.0, 0.0, 0.0], "eye": [0.0, -0.001, 0.145], "roll": 0.0},
    "oblique": {"projection": "perspective", "magnification": 1.0, "center": [0.0, 0.0, 0.0], "eye": [0.0, -0.175, 0.06], "roll": 0.0},
}



def list_styles() -> dict[str, Any]:
    return {
        "figure_kind": FIGURE_KIND,
        "verified_products": list(VERIFIED_PRODUCTS),
        "unverified_products": _unverified_products(),
        "styles": [s.view() for s in STYLES.values()],
        "note": "Read-only. Styles change presentation only; they never touch model state.",
    }


def _own_product() -> str | None:
    from ..case_workflow import _own_product as own
    return own()


def _style(style_id: str, product: str) -> FigureStyle:
    style = STYLES.get(style_id)
    if style is None:
        raise FigureError("unknown_style", f"Unknown style_id {style_id!r}.", {"available": sorted(STYLES)})
    if product not in style.products:
        raise FigureError("unsupported_product", f"Style {style_id!r} is not verified for {product}.",
                          {"style_products": list(style.products)})
    return style


def _check_product() -> str:
    product = _uf_call('_own_product', _own_product)
    if product is None:
        raise FigureError("unsupported_product", "This server's product could not be identified; refusing to guess.")
    if product not in VERIFIED_PRODUCTS:
        raise FigureError("unsupported_product",
                          f"{product} has no verified user-figure path. Only {list(VERIFIED_PRODUCTS)} are verified.",
                          {"product": product})
    return product


def _protected_dirs() -> list[Path]:
    from ..case_workflow import catalog
    out: list[Path] = []
    for spec in catalog().values():
        for key in ("work", "solve", "render"):
            if spec.get(key):
                p = Path(spec[key]).resolve()
                out.append(p if key == "work" else p.parent)
    return out


def _inside(path: Path, root: Path) -> bool:
    try:
        import os
        p_norm = Path(os.path.normcase(str(path.resolve())))
        r_norm = Path(os.path.normcase(str(root.resolve())))
        return p_norm.is_relative_to(r_norm)
    except Exception:
        return False
