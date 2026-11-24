"""Read-only MCP tool: read EXISTING engine histories as real x/y series, optionally export CSV.

Scope (plot-modularize 06 section 2, read-only phase): this module wires ``read_existing`` and the
CSV export of what was actually read. It does NOT wire ``declare`` (changes the in-memory history
directory) or ``stop_criterion`` (solve control). The engine-side script only calls
``itasca.history.get`` and ``itasca.cycle``; it never issues a command, cycles, solves or saves.

Fail-closed: a product without a documented read path, an unknown history name, an empty series,
x/y of different length, NaN/Inf, or a cycle that moved during the read all return an error and
write nothing.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from fastmcp import FastMCP
from itasca_geolab.contracts import build_error, build_ok
from mcp.types import ToolAnnotations
from pydantic import Field

from .monitor_backend import (
    HISTORY_READ_MAX_POINTS,
    HISTORY_RESULT_MARKER,
    HistoryReadUnsupported,
    HistorySeries,
    MonitorDataError,
    check_history_names,
    export_series_csv,
    validate_series,
)

TOOL_KIND = "history-read-existing"
ENGINE_TIMEOUT_MS = 60000
NOT_SENT, SENT_KNOWN, SENT_UNKNOWN = "not_sent", "sent_result_known", "sent_result_unknown"
_BAD_PATH = re.compile(r"""['"\r\n;]""")
_PREVIEW_ROWS = 5


def _own_product() -> str | None:
    from .case_workflow import _own_product as own
    return own()


def _fail(exc: MonitorDataError, state: str = NOT_SENT) -> dict[str, Any]:
    hint: dict[str, Any] = {"retry_safe": state == NOT_SENT}
    if state == SENT_UNKNOWN:
        hint["next"] = ("Do NOT retry blindly. The request reached the engine and its result is unknown; "
                        "this tool never changes the model, so check the engine and call again once it is idle.")
    return build_error(exc.code, exc.message, {"dispatch_state": state, "dispatched": state != NOT_SENT,
                                               "kind": TOOL_KIND, **hint, **exc.details})


def _backend_for(product: str) -> Any:
    """Plugin for the product, or fail closed. A product with no plugin or no read path is unsupported."""
    from .plot_backend import _plugin_registry
    registry = _plugin_registry()
    if registry is None:
        raise MonitorDataError("backend_unavailable", "The product plugin registry could not be loaded; refusing to guess.")
    try:
        backend = registry.resolve(product)
    except KeyError:
        raise HistoryReadUnsupported(f"{product} has no registered monitor backend.", {"product": product}) from None
    if not hasattr(backend, "read_existing_script"):
        raise HistoryReadUnsupported(f"The {product} backend has no history read path.", {"product": product})
    return backend


def _check_export_path(export_path: str) -> Path:
    path = Path(export_path)
    if not path.is_absolute() or path.suffix.lower() != ".csv" or _BAD_PATH.search(export_path):
        raise MonitorDataError("invalid_output_path", "export_path must be an absolute .csv path without quotes.")
    if not path.parent.is_dir():
        raise MonitorDataError("invalid_output_path", f"Output directory does not exist: {path.parent}")
    for p in (path, path.with_suffix(".json")):
        if p.exists() or p.is_symlink():
            raise MonitorDataError("output_exists", "Refusing to overwrite an existing file.", {"path": str(p)})
    from .user_figure import _inside, _protected_dirs
    for root in _protected_dirs():
        if _inside(path.parent, root):
            raise MonitorDataError("protected_case_dir",
                                   "Refusing to write into a registered official case directory.",
                                   {"path": export_path, "protected_dir": str(root)})
    return path


async def _require_idle() -> None:
    from .gui_job import _require_idle as idle
    await idle()


async def _engine_run(code: str) -> str:
    """Send the script through the bridge and return its text output. Raises (MonitorDataError, state)."""
    from itasca_mcp.bridge import get_bridge_client
    from itasca_mcp.formatting import is_bridge_connectivity_error
    try:
        client = await get_bridge_client()
    except Exception as exc:
        code_ = "bridge_unreachable" if is_bridge_connectivity_error(exc) else "engine_call_failed"
        raise _Dispatch(MonitorDataError(code_, "Could not reach the Itasca bridge; nothing was sent.",
                                         {"reason": str(exc) or type(exc).__name__}), NOT_SENT) from None
    try:
        response = await client.execute_code(code=code, timeout_ms=ENGINE_TIMEOUT_MS)
    except Exception as exc:
        text = str(exc) or type(exc).__name__
        timed_out = isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or "timeout" in text.lower() or "timed out" in text.lower()
        raise _Dispatch(MonitorDataError("engine_timeout" if timed_out else "engine_call_failed",
                                         "The engine call failed after the request was sent.",
                                         {"reason": text, "timeout_ms": ENGINE_TIMEOUT_MS}), SENT_UNKNOWN) from None
    if response.get("status") != "success":
        raise _Dispatch(MonitorDataError("engine_rejected", "The bridge reported a non-success status.",
                                         {"status": response.get("status"), "message": response.get("message"),
                                          "output": (response.get("data") or {}).get("output")}), SENT_UNKNOWN)
    return (response.get("data") or {}).get("output") or ""


class _Dispatch(Exception):
    def __init__(self, error: MonitorDataError, state: str):
        super().__init__(error.message)
        self.error, self.state = error, state


def parse_engine_output(output: str) -> dict[str, Any]:
    """Extract the single ``HREAD_RESULT {json}`` line. Anything else is an error, never an empty result."""
    match = re.search(re.escape(HISTORY_RESULT_MARKER) + r" (\{.*\})", output or "")
    if not match:
        raise MonitorDataError("engine_no_result", "The engine answered but returned no history result.",
                               {"output": (output or "")[-800:]})
    try:
        result = json.loads(match.group(1))
    except ValueError:
        raise MonitorDataError("engine_no_result", "The engine result line was not valid JSON.",
                               {"output": (output or "")[-800:]}) from None
    if not isinstance(result, dict):
        raise MonitorDataError("engine_no_result", "The engine result was not a JSON object.")
    return result


def _raise_for_engine_errors(result: dict[str, Any]) -> None:
    errors = result.get("errors") or []
    if not errors and result.get("ok") is True:
        return
    first = errors[0] if errors else {"code": "engine_script_error", "message": "engine reported ok=false without errors"}
    code = {"unexpected_shape": "unexpected_shape", "too_large": "too_large",
            "x_axis_unverified": "x_axis_unverified"}.get(first.get("code"), "history_unreadable")
    raise MonitorDataError(code, f"History {first.get('name')!r} could not be read: {first.get('message')}",
                           {"errors": errors[:10], "note": "history_unreadable includes an unknown or misspelled history name; "
                                                           "the engine's wording for that case is not characterized."})


def build_series(product: str, evidence: str, result: dict[str, Any], x_unit: str | None,
                 y_units: dict[str, str] | None) -> list[HistorySeries]:
    """Turn the validated engine payload into HistorySeries. Does not validate values; call validate_series."""
    x_name = result.get("x_name") or "step"
    x_kind = "step" if x_name == "step" else f"history:{x_name}"
    declared_x = "step" if x_name == "step" else x_unit
    y_units = y_units or {}
    out: list[HistorySeries] = []
    for item in result.get("series") or []:
        name = item.get("name")
        unit = y_units.get(name)
        out.append(HistorySeries(
            series_key=f"{product}:{name}@{x_name}", name=name, product=product,
            x_name=x_name, x_kind=x_kind, x_unit=declared_x,
            x_values=tuple(item.get("x") or ()), y_values=tuple(item.get("y") or ()),
            y_unit=unit, unit_status="declared_by_caller" if unit else "unspecified",
            evidence=evidence, cycle_before=result.get("cycle_before"), cycle_after=result.get("cycle_after")))
    return out


def _summary(s: HistorySeries) -> dict[str, Any]:
    n = len(s.y_values)
    head, tail = min(_PREVIEW_ROWS, n), min(_PREVIEW_ROWS, n)
    return {"series_key": s.series_key, "name": s.name, "rows": n, "x_kind": s.x_kind, "x_unit": s.x_unit,
            "y_unit": s.y_unit, "unit_status": s.unit_status,
            "x_first": s.x_values[0], "x_last": s.x_values[-1], "y_min": min(s.y_values), "y_max": max(s.y_values),
            "y_first": s.y_values[0], "y_last": s.y_values[-1], "data_sha256": s.data_digest(),
            "preview_head": [[x, y] for x, y in zip(s.x_values[:head], s.y_values[:head])],
            "preview_tail": [[x, y] for x, y in zip(s.x_values[n - tail:], s.y_values[n - tail:])]}


async def read_histories(names: list[str], x_name: str = "step", x_unit: str | None = None,
                         y_units: dict[str, str] | None = None, export_path: str | None = None) -> dict[str, Any]:
    """Read existing histories. Raises MonitorDataError (state NOT_SENT) or _Dispatch (after the send)."""
    clean = check_history_names(names, x_name)
    if y_units is not None:
        if not isinstance(y_units, dict) or any(k not in clean or not isinstance(v, str) or not v.strip()
                                                for k, v in y_units.items()):
            raise MonitorDataError("invalid_argument", "y_units must map requested history names to non-empty unit strings.")
    if x_unit is not None and (not isinstance(x_unit, str) or not x_unit.strip()):
        raise MonitorDataError("invalid_argument", "x_unit must be a non-empty string.")
    if x_name == "step" and x_unit is not None:
        raise MonitorDataError("invalid_argument", "x_unit applies only when x_name is another history; the step axis is unitless.")
    out_path = _check_export_path(export_path) if export_path else None
    product = _own_product()
    if product is None:
        raise HistoryReadUnsupported("This server's product could not be identified; refusing to guess.")
    backend = _backend_for(product)
    script = backend.read_existing_script(clean, x_name)  # raises HistoryReadUnsupported for an undocumented product
    evidence = str(getattr(backend, "history_read_evidence", "") or "")
    try:
        await _require_idle()
    except RuntimeError as exc:
        raise MonitorDataError("engine_busy", str(exc)) from None
    output = await _engine_run(script)  # raises _Dispatch
    try:
        result = parse_engine_output(output)
        _raise_for_engine_errors(result)
        before, after = result.get("cycle_before"), result.get("cycle_after")
        if before is not None and after is not None and before != after:
            raise MonitorDataError("state_changed", "The engine cycle moved during a read-only call; discarding the data.",
                                   {"cycle_before": before, "cycle_after": after})
        series = build_series(product, evidence, result, x_unit, y_units)
        got = [s.name for s in series]
        if sorted(got) != sorted(clean):
            raise MonitorDataError("invalid_series", "The engine returned a different set of histories than requested.",
                                   {"requested": clean, "returned": got})
        for s in series:
            validate_series(s)
    except MonitorDataError as exc:
        raise _Dispatch(exc, SENT_KNOWN) from None
    data: dict[str, Any] = {
        "kind": TOOL_KIND, "product": product, "x_name": x_name, "evidence": evidence,
        "cycle_before": result.get("cycle_before"), "cycle_after": result.get("cycle_after"),
        "cycle_verified": result.get("cycle_before") is not None and result.get("cycle_after") is not None,
        "series": [_summary(s) for s in series],
        "note": ("Read-only: only itasca.history.get/itasca.cycle ran. Units are what the caller declared "
                 "(unit_status); the engine does not report them. The sandbox limit is "
                 f"{HISTORY_READ_MAX_POINTS} points per call."),
    }
    if out_path is not None:
        try:
            data["export"] = export_series_csv(series, str(out_path), {"product": product, "x_name": x_name})
        except MonitorDataError as exc:
            raise _Dispatch(exc, SENT_KNOWN) from None
    return data


def register(mcp: FastMCP, lock: asyncio.Lock | None = None) -> None:
    gate = lock if lock is not None else asyncio.Lock()

    @mcp.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False))
    async def itasca_history_read(
        names: list[str] = Field(..., description="Existing history names to read (as listed by 'history list'). "
                                                  "Each is read against x_name; names must be unique."),
        x_name: str = Field("step", description="Horizontal axis: 'step' (engine step counter) or the name of another existing history."),
        x_unit: str | None = Field(None, description="Unit of the x history when x_name is not 'step'. Declared by you; never inferred."),
        y_units: dict[str, str] | None = Field(None, description="Optional {history_name: unit}. Declared by you; "
                                                                "series without one report unit_status='unspecified'."),
        export_path: str | None = Field(None, description="Optional new absolute .csv path. Writes CSV (series_key,index,x,y) plus a .json "
                                                          "metadata file beside it; existing files are never overwritten and "
                                                          "an empty or non-finite series is never exported."),
    ) -> dict:
        """Read existing histories as real x/y series (read-only; no declare, no cycle, no solve).

        Supported where the product has a documented itasca.history.get path (PFC3D and PFC2D measured,
        FLAC3D documented only). Any other product returns unsupported_product. Errors are fail-closed:
        empty_series, invalid_series, history_unreadable, unexpected_shape, state_changed.
        """
        try:
            async with gate:
                return build_ok(await read_histories(names, x_name, x_unit, y_units, export_path))
        except _Dispatch as exc:
            return _fail(exc.error, exc.state)
        except MonitorDataError as exc:
            return _fail(exc)
        except Exception as exc:  # never hand the caller a bare traceback
            return _fail(MonitorDataError("history_read_internal_error", "Unexpected failure inside the history read tool.",
                                          {"reason": type(exc).__name__ + ": " + str(exc)[:300]}), NOT_SENT)


__all__ = ["register", "read_histories", "parse_engine_output", "build_series"]
