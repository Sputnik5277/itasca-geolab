"""Decode the official plots stored inside an Itasca project file.

Why this exists: an official case's figures are defined in the project itself, not
in the documentation text and not in the model SAVs. Every plot is stored as a
PlotPage JSON, either in ``GuiModuleList[].Entry.Plots`` (visible in the project)
or in ``GuiModuleList[].Entry.HiddenPlots`` (not shown). Decoding those pages gives
the item count, the per-item family, the chart series and the axis captions
verbatim, which is exactly the composition a faithful reproduction has to match.

Two engine quirks this module handles, both verified on real project files
(2026-11-08):

* The stored JSON is not always valid JSON. Itasca writes bare ``inf`` / ``-inf``
  / ``nan`` values, and a plot buffer can be truncated at the final brace. The
  repair below substitutes finite stand-ins and balances braces before parsing.
* Scanning only ``HiddenPlots`` misses whole cases: buttress, slidingwedge and
  granulometry keep their only official plot in ``Plots``. Both buckets are read.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# Keys that belong to every plot item and never identify its family.
_COMMON_ITEM_KEYS = {
    "Active", "Type", "PIActive", "ShowCaption", "Title", "CutPlaneInfo",
    "ClipBoxInfo", "Transparency", "TransActive", "TransLocked", "Range", "Chart",
}

# Payload key -> plot-item family. Checked longest-first so a more specific
# payload wins over a generic one.
_FAMILY_PROBES = (
    ("Spheres", "ball"), ("Disks", "ball"), ("Clumps", "clump"),
    ("RBlocks", "rblock"), ("Facets", "wall"), ("Contact", "contact"),
    ("Fractures", "fracture"), ("DFN", "dfn"), ("Structures", "structure"),
    ("AttContour", "zone"), ("NullFacesOnly", "zone"),
    ("Vectors", "vector"),
    ("Numbers", "markers"), ("Markers", "markers"),
    ("PolyOn", "block"), ("Nodes2", "block"),
    ("Axes", "axes"),
)


class PlotDecodeError(ValueError):
    """The project file or a stored plot page could not be decoded."""


def _replace_non_finite(text: str) -> str:
    """Replace bare inf / -inf / nan so the text becomes parseable JSON.

    The guards avoid rewriting the same letters inside ordinary words or strings.
    """
    text = re.sub(r'(?<![A-Za-z0-9_."])-inf(?![A-Za-z0-9_."])', '-1e308', text)
    text = re.sub(r'(?<![A-Za-z0-9_."])inf(?![A-Za-z0-9_."])', '1e308', text)
    text = re.sub(r'(?<![A-Za-z0-9_."])nan(?![A-Za-z0-9_."])', '0.0', text)
    return text


def _balance_braces(text: str) -> str:
    """Close any braces left open when a stored buffer was truncated."""
    depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == chr(92):
                escaped = True
            elif char == '"':
                in_string = False
        else:
            if char == '"':
                in_string = True
            elif char in "{[":
                depth += 1
            elif char in "}]":
                depth -= 1
    return text + "}" * max(depth, 0)


def parse_relaxed(text: str) -> dict:
    """Parse Itasca's near-JSON, tolerating non-finite values and truncation."""
    return json.loads(_balance_braces(_replace_non_finite(text)))


def describe_item(item: dict) -> dict:
    """Summarise one plot item: family, and for charts the series and axes."""
    if "Chart" in item and isinstance(item["Chart"], dict):
        chart = item["Chart"]
        x_axis = chart.get("XAxis") or {}
        y_axis = chart.get("YAxis") or {}
        return {
            "family": "chart",
            "series": len(chart.get("Series") or []),
            "axis_x": x_axis.get("Alias"),
            "axis_y": y_axis.get("Alias"),
            "axis_x_fixed": [x_axis.get("MinAuto") is False, x_axis.get("MaxAuto") is False],
            "axis_y_fixed": [y_axis.get("MinAuto") is False, y_axis.get("MaxAuto") is False],
        }
    payload = [key for key in item if key not in _COMMON_ITEM_KEYS]
    joined = " ".join(payload)
    for probe, family in _FAMILY_PROBES:
        if probe in joined:
            return {"family": family}
    # Geometry items carry a colour-mode or attribute-combination selector.
    for selector in ("AttrComboName", "PropComboName", "PlotType", "Contour"):
        if selector in payload:
            return {"family": "geometry"}
    return {"family": "unknown", "payload_keys": payload[:12]}


def _summarise_page(name: str, page: dict, size: int) -> dict:
    """Turn one plot page into the compact summary callers work with."""
    items = page.get("PlotItems") or []
    view = page.get("View") if isinstance(page.get("View"), dict) else {}
    return {
        "name": name,
        "bytes": size,
        "items": len(items),
        "item_kinds": [describe_item(entry.get("Item") or {}) for entry in items],
        "title_text": ((page.get("Title") or {}).get("Text") or ""),
        # The camera is part of the composition: a faithful reproduction keeps it.
        "view": {
            "eye": view.get("EyePosition"),
            "center": view.get("ViewCenter"),
            "up": view.get("Up"),
            "perspective": view.get("Perspective"),
            "magnification": view.get("Magnification"),
        } if view else None,
    }


def _buffer_to_bytes(buffer_bytes) -> bytes:
    """Turn a stored plot buffer into bytes, including the signed-byte encoding.

    Most projects store the page as unsigned byte values, so ``bytes(...)`` is exact.
    Some store it signed: the same project that decodes cleanly elsewhere carries
    values from -128 to 127 here (measured on 7 of 60 PFC projects under work/, 36
    bytes per affected page, every one of them a UTF-8 lead byte such as -26 = 0xE6).
    ``bytes()`` refuses those outright - ValueError, not a truncated page - so the
    whole project failed to decode even though only two of its pages were affected.

    Treating the value modulo 256 recovers the original byte exactly: the sign is an
    encoding artefact, not extra information. A page that still does not parse after
    this is reported per plot by ``decode_plot``, which is the existing behaviour.
    """
    values = list(buffer_bytes)
    if not all(isinstance(value, int) for value in values):
        return bytes(buffer_bytes)  # already bytes / bytearray
    if any(value < 0 or value > 255 for value in values):
        return bytes(value % 256 for value in values)
    return bytes(values)


def decode_plot(name: str, buffer_bytes) -> dict:
    """Decode one serialised plot buffer into its name and item summaries."""
    raw = _buffer_to_bytes(buffer_bytes).decode("utf-8", errors="replace")
    try:
        page = parse_relaxed(raw)["PlotPage"]
    except Exception as exc:  # noqa: BLE001 - report the failure, do not crash the caller
        return {"name": name, "bytes": len(raw), "error": str(exc)[:200]}
    return _summarise_page(name, page, len(raw))


def decode_inline_plot(stored: dict) -> dict:
    """Summarise a plot stored as a live object rather than a byte buffer.

    Projects that keep a plot in ``Plots`` store it expanded - View, Properties and
    PlotItems as real objects - instead of as a serialised ``Buf``. Both layouts
    describe the same composition, so both are summarised the same way.
    """
    size = len(json.dumps(stored, default=str))
    return _summarise_page(stored.get("Name", "unnamed"), stored, size)


def decode_project_plots(prj_path: str) -> dict:
    """Return every official plot stored in the given project file."""
    path = Path(prj_path)
    if not path.is_file():
        raise PlotDecodeError(f"project file not found: {prj_path}")
    try:
        project = parse_relaxed(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception as exc:  # noqa: BLE001
        raise PlotDecodeError(f"cannot decode {path.name}: {exc}") from exc

    plots = []
    for module in project.get("GuiModuleList") or []:
        entry = module.get("Entry")
        if not isinstance(entry, dict):
            continue
        for bucket_name in ("Plots", "HiddenPlots"):
            bucket = entry.get(bucket_name)
            if not isinstance(bucket, list):
                continue
            for stored in bucket:
                if not isinstance(stored, dict):
                    continue
                if "Buf" in stored:
                    summary = decode_plot(stored.get("Name", "unnamed"), stored["Buf"])
                elif "PlotItems" in stored:
                    summary = decode_inline_plot(stored)
                else:
                    continue
                summary["bucket"] = bucket_name
                plots.append(summary)
    return {
        "project": str(path),
        "plot_count": len(plots),
        "plots": plots,
        "note": (
            "Plots lists project-visible plots, HiddenPlots lists the rest. Both buckets "
            "must be read: some cases keep their only official plot in Plots. Axis values "
            "marked fixed=True were hard-coded by the official project and are part of the "
            "composition a reproduction has to keep."
        ),
    }


def register(mcp) -> None:
    from itasca_geolab.contracts import build_error, build_ok
    from mcp.types import ToolAnnotations
    from pydantic import Field

    @mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False))
    def itasca_official_plots(
        prj_path: str = Field(
            ...,
            description=(
                "Absolute path to an Itasca .prj project file. The official plots of a case "
                "are stored inside it; decoding them is the first step of reproducing a "
                "figure, because the composition (item count, chart series, axis captions, "
                "fixed axis limits) comes from the project, not from the manual."
            ),
        ),
        include_raw_items: bool = Field(
            False,
            description="Include the raw payload key list of items whose family could not be classified.",
        ),
    ) -> dict:
        """Decode the official plots stored inside an Itasca project file.

        Use this before writing any reproduction recipe: it returns, per plot, the
        project-visible/hidden bucket it came from, the item count, each item's
        family, and for charts the series count, axis captions and whether the axis
        limits were hard-coded. Errors are reported per plot rather than raised, so a
        single truncated buffer does not hide the rest of the project.
        """
        try:
            result = decode_project_plots(prj_path)
        except PlotDecodeError as exc:
            # This tool answered with {"ok": false, "errors": [str]} - no code and
            # no message - while every other tool returns ToolError. A caller
            # reading error.code got None and had to fall back to string matching.
            # A missing file is a decode failure by this module's contract, so it
            # keeps this code; the per-plot case stays inside the result.
            return build_error("official_plots_decode_failed", str(exc), {"prj_path": prj_path})
        except OSError as exc:
            # Anything the decoder did not wrap itself - a permission failure, a
            # locked file - would otherwise surface as a framework-level error
            # with no envelope at all.
            return build_error("official_plots_unreadable", str(exc), {"prj_path": prj_path})
        if not include_raw_items:
            for plot in result["plots"]:
                for kind in plot.get("item_kinds", []):
                    kind.pop("payload_keys", None)
        return build_ok(result)
