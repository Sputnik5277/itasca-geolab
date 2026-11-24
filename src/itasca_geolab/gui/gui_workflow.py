"""Default visible GUI preparation for the local Itasca MCP routes."""

from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

import httpx
from fastmcp.server.middleware import Middleware
from fastmcp.tools.tool import ToolResult

from itasca_mcp.bridge import get_bridge_client
from itasca_mcp.config import get_bridge_config

from .gui_plot import FRONT_CODE
from ..terminology import canonical_error_code

TOOLS = {"itasca_execute_code", "itasca_execute_task"}
REQUIRES_SESSION_TAG = "requires_active_gui_session"
SESSION_GATED_TOOLS = {
    "itasca_execute_code",
    "itasca_execute_task",
    "itasca_interrupt_task",
    "itasca_history_read",
    "itasca_user_figure",
    "itasca_case_closeout",
}


def visible_tool_names(
    all_names: Iterable[str],
    *,
    session_active: bool,
    enforce_gate: bool = True,
) -> list[str]:
    names = list(all_names)
    if enforce_gate and not session_active:
        return [name for name in names if name not in SESSION_GATED_TOOLS]
    return names


CHECKOUT = Path(__file__).resolve().parents[3]
RUNTIME = CHECKOUT.parent / "runtime"
HELPERS = CHECKOUT / "scripts" / "local-gui-runtime" / "scripts"


class PlotPreflightError(RuntimeError):
    """The engine operation was not sent because its startup Plot check failed."""


async def _run(*args: str, timeout: int) -> str:
    process = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={
            **os.environ,
            # A service launched by the desktop app can reach here with no PATHEXT (or a
            # stub such as ".CPL"). PowerShell then refuses to run "& python.exe" and the
            # boot script stops with CantActivateDocumentInPipeline (reproduced 2026-11-12).
            "PATHEXT": os.environ.get("PATHEXT") if ".EXE" in (os.environ.get("PATHEXT") or "").upper() else ".COM;.EXE;.BAT;.CMD",
            "ITASCA_MCP_PYTHON": sys.executable,
            "PYTHONIOENCODING": "utf-8",
            # The existing launcher calls its own probe over stdio.
            "ITASCA_MCP_INTERNAL_GUI_PROBE": "1",
        },
        creationflags=0x08000000,  # CREATE_NO_WINDOW; the product launcher opens the visible GUI.
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
    except (TimeoutError, asyncio.CancelledError) as exc:
        if process.returncode is None:
            process.kill()
        await process.communicate()
        if isinstance(exc, TimeoutError):
            raise RuntimeError(f"{Path(args[0]).name} timed out after {timeout}s") from exc
        raise
    output = stdout.decode("utf-8", errors="replace")
    if process.returncode:
        detail = stderr.decode("utf-8", errors="replace").strip() or output.strip()
        raise RuntimeError(f"{Path(args[0]).name} exited {process.returncode}: {detail[-1200:]}")
    return output


async def _health(url: str) -> dict | None:
    async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
        try:
            response = await client.get(f"{url.rstrip('/')}/health")
        except (httpx.ConnectError, httpx.ConnectTimeout):
            # The dispatcher independently checks GUI/port ownership before launch.
            return None
        response.raise_for_status()
        return response.json()


LAYOUT_JSON_PREFIX = "LAYOUT_JSON "

#: Pixel allowance when comparing a requested rect against the one read back.
#: A window manager may round a border or the DWM frame by a pixel; anything
#: larger is a real disagreement. This is the whole legal range, not a default:
#: a value outside it is rejected rather than clamped, so no caller can widen a
#: tolerance until a bad layout passes.
LAYOUT_TOLERANCE_MIN_PX = 0
LAYOUT_TOLERANCE_MAX_PX = 4
LAYOUT_TOLERANCE_PX = 1

#: Top-edge allowance for a side-by-side pair. Two windows sharing one work area
#: must agree on their tops; a couple of pixels covers frame rounding only.
LAYOUT_TOP_TOLERANCE_PX = 2


class LayoutContractError(RuntimeError):
    """The layout report violates the contract it is supposed to satisfy."""


def _parse_layout(output: str) -> dict | None:
    """The structured line the layout script writes, decoded; None when absent.

    **Absence is the only case that returns None.** A line that is present but
    is not a JSON object, or that fails to parse, raises: the previous version
    returned None on a decode failure, which let a corrupt structured line fall
    through to the legacy text path and be accepted there. A structured line is
    the script's claim about what it verified; a claim that cannot be read is a
    failure, not an absence.
    """
    for line in output.splitlines():
        if line.startswith(LAYOUT_JSON_PREFIX):
            body = line[len(LAYOUT_JSON_PREFIX):]
            try:
                payload = json.loads(body)
            except ValueError as exc:
                raise LayoutContractError(
                    f"structured layout line is present but unparseable: {exc}"
                ) from exc
            if not isinstance(payload, dict):
                raise LayoutContractError(
                    f"structured layout line is {type(payload).__name__}, not an object"
                )
            return payload
    return None


_REQUIRED_TOP_FIELDS = ("script", "action", "coord_space", "dpi", "tolerance_px", "gap_px")
_REQUIRED_SIDE_FIELDS = ("layout", "mode", "monitor", "after", "requested")


def _require_fields(payload: dict, fields: tuple[str, ...], what: str) -> None:
    missing = [name for name in fields if name not in payload]
    if missing:
        raise LayoutContractError(f"{what} is missing required field(s): {', '.join(missing)}")


def _layout_tolerance(payload: dict) -> int:
    """The reported tolerance, validated against the contract range.

    Rejects bool (a subclass of int that would otherwise pass), non-integers,
    negatives and anything above the maximum. Accepting a caller-supplied
    tolerance at face value is how a 5000 px allowance would make every layout
    "fit".
    """
    raw = payload.get("tolerance_px", LAYOUT_TOLERANCE_PX)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise LayoutContractError(
            f"tolerance_px must be an integer, got {type(raw).__name__}: {raw!r}"
        )
    if raw < LAYOUT_TOLERANCE_MIN_PX or raw > LAYOUT_TOLERANCE_MAX_PX:
        raise LayoutContractError(
            f"tolerance_px {raw} is outside the allowed range "
            f"{LAYOUT_TOLERANCE_MIN_PX}..{LAYOUT_TOLERANCE_MAX_PX}"
        )
    return raw


def _rect_text(text: object, what: str) -> dict:
    """``"x,y wxh"`` -> rect. A malformed or badly typed value is a contract error."""
    if not isinstance(text, str):
        raise LayoutContractError(f"{what} must be a string rect, got {type(text).__name__}")
    match = re.fullmatch(r"(-?\d+),(-?\d+) (\d+)x(\d+)", text.strip())
    if match is None:
        raise LayoutContractError(f"{what} is not a rect: {text!r}")
    x, y, width, height = map(int, match.groups())
    return {"L": x, "T": y, "R": x + width, "B": y + height, "W": width, "H": height}


def _rect_contains_work(rect: dict, monitor: dict, tolerance: int) -> bool:
    """Whether a frame lies inside its monitor's work area, within tolerance."""
    left, top = int(rect["L"]), int(rect["T"])
    right, bottom = int(rect["R"]), int(rect["B"])
    work_left = int(monitor["WorkX"])
    work_top = int(monitor["WorkY"])
    work_right = work_left + int(monitor["WorkWidth"])
    work_bottom = work_top + int(monitor["WorkHeight"])
    return (
        left >= work_left - tolerance
        and top >= work_top - tolerance
        and right <= work_right + tolerance
        and bottom <= work_bottom + tolerance
    )


def _overlap_area(a: dict, b: dict) -> tuple[int, int]:
    """Intersection width/height of two frames; non-positive means they do not overlap."""
    width = min(int(a["R"]), int(b["R"])) - max(int(a["L"]), int(b["L"]))
    height = min(int(a["B"]), int(b["B"])) - max(int(a["T"]), int(b["T"]))
    return width, height


def _monitor_of(payload: dict) -> dict:
    """The target monitor, validated: a placement without one is unverifiable."""
    monitor = payload.get("monitor")
    if not isinstance(monitor, dict) or not monitor:
        raise LayoutContractError("layout reported no target monitor; the placement is unverifiable")
    missing = [
        name for name in ("WorkX", "WorkY", "WorkWidth", "WorkHeight")
        if not isinstance(monitor.get(name), int) or isinstance(monitor.get(name), bool)
    ]
    if missing:
        raise LayoutContractError(f"monitor is missing valid work-area field(s): {', '.join(missing)}")
    if monitor["WorkWidth"] <= 0 or monitor["WorkHeight"] <= 0:
        raise LayoutContractError(
            f"monitor work area has no extent: {monitor['WorkWidth']}x{monitor['WorkHeight']}"
        )
    return monitor


def _require_states(payload: dict, product: str, *, need_alma: bool) -> dict:
    """Existence / visibility / not-minimized must be reported, not inferred from a rect.

    The script reads these with IsWindowVisible / IsIconic and now reports them.
    A rect alone cannot prove a window is showing: GetWindowRect answers for a
    hidden or minimized window too, which is the exact confusion this replaced.
    """
    states = payload.get("states")
    if not isinstance(states, dict):
        raise LayoutContractError("layout reported no window states; visibility is unprovable")
    wanted = ["product"] + (["alma"] if need_alma else [])
    for role in wanted:
        entry = states.get(role)
        name = "alma" if role == "alma" else product
        if not isinstance(entry, dict):
            raise LayoutContractError(f"layout reported no state for {name}")
        for key in ("exists", "visible", "minimized"):
            if not isinstance(entry.get(key), bool):
                raise LayoutContractError(f"{name} state '{key}' is not a boolean")
        if not entry["exists"]:
            raise LayoutContractError(f"{name} window does not exist")
        if not entry["visible"]:
            raise LayoutContractError(f"{name} window is not visible")
        if entry["minimized"]:
            raise LayoutContractError(f"{name} window is minimized")
    return states


def _check_layout(payload: dict, product: str) -> dict:
    """Verify a placement from its rects and reported states, never from its booleans.

    Design rules this function exists to enforce:

    * a present-but-unreadable structured line is an error, not a fall-through;
    * ``split_ok`` is neither sufficient nor necessary: ``False`` is not repacked
      into a success, and ``True`` does not skip the geometry recomputation;
    * failed ``checks`` / non-empty ``reasons`` are reported as failures even when
      the rects happen to look reasonable - the script said it failed;
    * existence / visibility / not-minimized come from reported state evidence;
    * the tolerance is contract-bounded, so a caller cannot widen it.

    Scope, stated honestly: the *geometry* conditions below are recomputed here
    from the rects the script read back. It is not an independent measurement of
    the desktop - the rects themselves come from the script. What is independent
    is the arithmetic (work-area containment, overlap area, gap, alignment), not
    the pixel read.
    """
    _require_fields(payload, _REQUIRED_TOP_FIELDS, "layout payload")

    dpi = payload.get("dpi")
    if not isinstance(dpi, dict) or not isinstance(dpi.get("level"), str):
        raise LayoutContractError("layout payload dpi must be an object with a string level")
    level = dpi["level"]
    space = payload["coord_space"]
    if space not in ("physical", "logical"):
        raise LayoutContractError(f"coord_space must be 'physical' or 'logical', got {space!r}")
    # Coherence is a contract, not a label: a physical claim requires an
    # awareness level that actually delivers physical pixels, and the reverse.
    code = dpi.get("awareness_code")
    if space == "physical" and not (isinstance(code, int) and code >= 2):
        raise LayoutContractError(
            f"coord_space 'physical' requires per-monitor awareness, got level={level!r} code={code!r}"
        )
    if space == "logical" and isinstance(code, int) and code >= 2:
        raise LayoutContractError(
            f"coord_space 'logical' contradicts per-monitor awareness code={code}"
        )
    if space == "logical" or not (isinstance(code, int) and code >= 2):
        raise LayoutContractError(
            f"coord_space {space!r} with awareness code {code!r} cannot guarantee "
            f"unified coordinates across DWM frames and work area; layout not supported"
        )
    tolerance = _layout_tolerance(payload)

    layout = payload.get("layout")

    # `split_ok=false` is meaningful for a full split: it must not be repacked as a
    # success. A `product-only` degradation is legitimately split_ok=false, so that
    # field is not used to reject it - its own evidence is checked below instead.
    if payload.get("split_ok") is False and layout != "product-only":
        reasons = payload.get("reasons")
        detail = "; ".join(reasons) if isinstance(reasons, list) and reasons else ""
        raise LayoutContractError(
            "layout reported split_ok=false" + (f": {detail}" if detail else "")
        )

    if layout == "product-only":
        # A degradation is allowed to be reported, but only with evidence:
        # product exists / visible / not minimized / sized / inside the work area.
        _require_states(payload, product, need_alma=False)
        product_rect = payload.get("product_rect") or (payload.get("after") or {}).get("product")
        frame = _rect_text(product_rect, "product rect")
        if frame["W"] <= 0 or frame["H"] <= 0:
            raise LayoutContractError(f"product frame is degenerate: {product_rect!r}")
        monitor = _monitor_of(payload)
        if not _rect_contains_work(frame, monitor, tolerance):
            raise LayoutContractError(
                f"product frame {product_rect!r} is outside the work area "
                f"{monitor['WorkX']},{monitor['WorkY']} "
                f"{monitor['WorkWidth']}x{monitor['WorkHeight']}"
            )
        return {
            "split_ok": False,
            "layout": "product-only",
            "product_rect": product_rect,
            "states": {"product": payload["states"]["product"]},
            "reason": payload.get("reason") or "",
            "dpi_level": level,
            "coord_space": space,
            "verified": "product placement only; no Alma window exists to split against",
        }

    _require_fields(payload, _REQUIRED_SIDE_FIELDS, "layout payload")
    mode = payload.get("mode")
    if mode not in ("side", "stack"):
        raise LayoutContractError(f"mode must be 'side' or 'stack', got {mode!r}")

    after = payload.get("after")
    if not isinstance(after, dict):
        raise LayoutContractError("after must be an object of rect strings")
    alma = _rect_text(after.get("alma"), "alma rect")
    prod = _rect_text(after.get("product"), "product rect")
    if alma["W"] <= 0 or alma["H"] <= 0 or prod["W"] <= 0 or prod["H"] <= 0:
        raise LayoutContractError(f"degenerate rect: alma={after.get('alma')!r} {product}={after.get('product')!r}")

    monitor = _monitor_of(payload)
    states = _require_states(payload, product, need_alma=True)

    checks = payload.get("checks")
    if not isinstance(checks, dict) or not checks:
        raise LayoutContractError("layout reported no checks; the run makes no verifiable claim")
    failed_checks = sorted(name for name, ok in checks.items() if ok is not True)
    reasons = payload.get("reasons")
    extra_reasons = [str(r) for r in reasons] if isinstance(reasons, list) else []

    for name, frame in (("alma", alma), (product, prod)):
        if not _rect_contains_work(frame, monitor, tolerance):
            raise LayoutContractError(
                f"{name} frame {frame['L']},{frame['T']} {frame['W']}x{frame['H']} is outside "
                f"the work area {monitor['WorkX']},{monitor['WorkY']} "
                f"{monitor['WorkWidth']}x{monitor['WorkHeight']}"
            )

    overlap_w, overlap_h = _overlap_area(alma, prod)
    if overlap_w > tolerance and overlap_h > tolerance:
        raise LayoutContractError(f"windows overlap {overlap_w}x{overlap_h} px")

    if mode == "side":
        if prod["L"] < alma["R"] - tolerance:
            raise LayoutContractError(f"{product} is not to the right of Alma: {alma} vs {prod}")
        if abs(alma["T"] - prod["T"]) > LAYOUT_TOP_TOLERANCE_PX:
            raise LayoutContractError(f"top edges differ: {alma['T']} vs {prod['T']}")
        gap = prod["L"] - alma["R"]
    else:
        if prod["T"] < alma["B"] - tolerance:
            raise LayoutContractError(f"{product} is not below Alma: {alma} vs {prod}")
        if abs(alma["L"] - prod["L"]) > LAYOUT_TOP_TOLERANCE_PX:
            raise LayoutContractError(f"left edges differ: {alma['L']} vs {prod['L']}")
        gap = prod["T"] - alma["B"]

    # The requested geometry is part of the contract: a window manager can accept
    # SetWindowPos and still refuse the size an application enforces (a minimum
    # width, a fixed aspect). Meeting the requested size is therefore checked
    # separately from "the frames do not overlap".
    requested = payload.get("requested")
    if not isinstance(requested, dict):
        raise LayoutContractError("requested must be an object specifying alma and product targets")
    for role, frame, label in (("alma", alma, "alma"), ("product", prod, product)):
        want = requested.get(role)
        if not isinstance(want, dict):
            raise LayoutContractError(f"requested.{role} must be an object specifying L, T, W, H")
        for key in ("L", "T", "W", "H"):
            wanted = want.get(key)
            if isinstance(wanted, bool) or not isinstance(wanted, int):
                raise LayoutContractError(f"requested {label}.{key} is not an integer: {wanted!r}")
            if abs(frame[key] - wanted) > tolerance:
                raise LayoutContractError(
                    f"{label} frame {key}={frame[key]} does not match the requested "
                    f"{key}={wanted} (tolerance {tolerance} px)"
                )

    requested_gap = payload.get("gap_px")
    if isinstance(requested_gap, bool) or not isinstance(requested_gap, int):
        raise LayoutContractError(f"gap_px must be an integer, got {requested_gap!r}")
    if abs(gap - requested_gap) > tolerance:
        raise LayoutContractError(f"actual gap {gap} px does not match the requested {requested_gap}")

    # The script's own verdict is honoured only in the failing direction. A run
    # that recorded a failed check must not be presented as a success here.
    if failed_checks:
        raise LayoutContractError(
            "layout recorded failed check(s): " + ", ".join(failed_checks)
            + (f" ({'; '.join(extra_reasons)})" if extra_reasons else "")
        )
    if extra_reasons:
        raise LayoutContractError(
            "layout recorded failure reason(s): " + "; ".join(extra_reasons)
        )

    # Windows of the same process that are not the main frame (a Start-up or
    # welcome dialog is one). The frames below can be perfectly separated while
    # such a dialog still sits across the seam and covers both - which is exactly
    # what the first revision's screenshot showed and its report did not say.
    # Reported as its own fact, never folded into "the split is good".
    overlays = payload.get("overlays")
    overlay_rows = []
    if isinstance(overlays, list):
        for item in overlays:
            if not isinstance(item, dict) or not isinstance(item.get("rect"), dict):
                continue
            raw = item["rect"]
            try:
                frame = {"L": int(raw["L"]), "T": int(raw["T"]),
                         "W": int(raw["W"]), "H": int(raw["H"])}
            except (KeyError, TypeError, ValueError):
                raise LayoutContractError(f"overlay rect is malformed: {raw!r}")
            frame["R"] = frame["L"] + frame["W"]
            frame["B"] = frame["T"] + frame["H"]
            covers_alma = _overlap_area(frame, alma)[0] > 0 and _overlap_area(frame, alma)[1] > 0
            covers_product = _overlap_area(frame, prod)[0] > 0 and _overlap_area(frame, prod)[1] > 0
            overlay_rows.append({
                "rect": f"{frame['L']},{frame['T']} {frame['W']}x{frame['H']}",
                "covers_alma": covers_alma,
                "covers_product": covers_product,
                "straddles_seam": covers_alma and covers_product,
            })
    straddling = [row for row in overlay_rows if row["straddles_seam"]]

    return {
        "split_ok": True,
        "layout": mode,
        "dpi_level": level,
        "coord_space": space,
        "monitor": monitor.get("Device"),
        "alma_rect": after.get("alma"),
        "product_rect": after.get("product"),
        "gap_px": gap,
        "states": states,
        "overlays": overlay_rows,
        "overlays_note": (
            f"{len(overlay_rows)} other visible top-level window(s) of this process; "
            f"{len(straddling)} straddle the seam"
            if overlay_rows else "none"
        ),
        # Two different questions. The frames are separated (split_ok); whether the
        # desktop is immediately usable is a separate fact that a popup decides.
        "usable": bool(not straddling),
        "recomputed": ["work_area_containment", "overlap_area", "gap", "edge_alignment",
                       "overlay_coverage"],
        "reported_by_script": ["reads: window rect/frame, monitor, visibility, iconic, "
                               "same-process top-level windows"],
    }


def _check_split(output: str, product: str) -> dict | None:
    """Verify the structured layout line; ``None`` only when no such line exists.

    Legacy printouts (human lines only) are still accepted so a caller pinned to
    an older script keeps working, and that path now measures overlap instead of
    comparing origins. But a *corrupt* structured line never falls back to it: see
    ``_parse_layout``. ``None`` therefore means "no structured claim was made",
    which ``prepare_gui`` reports as ``legacy`` rather than as a verified split.
    """
    payload = _parse_layout(output)
    if payload is not None:
        return _check_layout(payload, product)

    def rect(name: str) -> tuple[int, int, int, int]:
        pattern = (
            r"^(?:codex|alma)\s+pid=\d+ -> (-?\d+),(-?\d+) (\d+)x(\d+)"
            if name.lower() in ("codex", "alma")
            else rf"^{re.escape(name)}\s+pid=\d+ -> (-?\d+),(-?\d+) (\d+)x(\d+)"
        )
        match = re.search(pattern, output, re.MULTILINE | re.IGNORECASE)
        if match is None:
            raise RuntimeError(f"No tiled window found for {name}")
        x, y, width, height = map(int, match.groups())
        return x, y, width, height

    left = rect("codex")
    right = rect(product)
    # The original check stopped at "the right window's origin is to the right",
    # which an overlapping pair satisfies: a 1400-wide left window and a right
    # window starting at 1200 passed while covering 200 px of each other. Overlap
    # is intersection area, so it is measured, not inferred from origins.
    if min(left[2], left[3], right[2], right[3]) <= 0 or right[0] <= left[0] or abs(left[1] - right[1]) > 16:
        raise RuntimeError(f"Windows are not arranged side by side: {left}, {right}")
    left_box = {"L": left[0], "T": left[1], "R": left[0] + left[2], "B": left[1] + left[3]}
    right_box = {"L": right[0], "T": right[1], "R": right[0] + right[2], "B": right[1] + right[3]}
    overlap_w, overlap_h = _overlap_area(left_box, right_box)
    if overlap_w > LAYOUT_TOLERANCE_PX and overlap_h > LAYOUT_TOLERANCE_PX:
        raise RuntimeError(f"windows overlap {overlap_w}x{overlap_h} px: {left}, {right}")
    return None


def code_restores_model(code: str) -> bool:
    """Detect actual literal/native restore calls, not mentions in comments or print."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr != "command" or not node.args:
            continue
        value = node.args[0]
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            text = value.value
        elif isinstance(value, ast.JoinedStr):
            text = "".join(part.value for part in value.values if isinstance(part, ast.Constant) and isinstance(part.value, str))
        else:
            continue
        if re.search(r"(?im)^\s*(?:model|project)\s+restore\b", text):
            return True
    return False


async def _front_plot(item: str, *, target: str | None = None, require_model: bool = False,
                      live_plot_preset: str | None = None) -> dict | None:
    effective_target = target or ("MCP Live Model" if live_plot_preset == "3cloud" else None)
    explicit = effective_target is not None
    if explicit:
        if not effective_target or any(c in effective_target for c in "'\"\\\r\n;"):
            raise PlotPreflightError("Invalid explicit target Plot")
        code = (
            "import sys, json, importlib\n"
            f"sys.path.insert(0, {str(CHECKOUT / 'src')!r})\n"
            "from itasca_geolab import gui_plot\n"
            "importlib.reload(gui_plot)\n"
            "import itasca\n"
            f"_explicit_plot_result = gui_plot.present_engine_plot(itasca, {effective_target!r}, {item!r}, "
            f"refresh_model={effective_target == 'MCP Live Model'!r}, require_model={require_model!r}, "
            f"preset={live_plot_preset!r})\n"
            "print('PLOT_PRESENT ' + json.dumps(_explicit_plot_result))\n"
        )
    else:
        code = FRONT_CODE.replace("__NAME__", "MCP Live Model").replace("__ITEM__", item)
    try:
        client = await get_bridge_client()
        response = await client.execute_code(code=code, timeout_ms=10000)
    except Exception as exc:
        cause = exc.__cause__ or exc
        detail = str(cause).strip()
        raise PlotPreflightError(
            f"MCP Live Model probe failed ({type(cause).__name__})"
            + (f": {detail}" if detail else "")
        ) from exc
    if response.get("status") != "success":
        raise RuntimeError(f"Plot probe failed: {response.get('message') or response.get('status')}")
    for line in ((response.get("data") or {}).get("output") or "").splitlines():
        if explicit and line.startswith("PLOT_PRESENT "):
            plot = json.loads(line.removeprefix("PLOT_PRESENT "))
            if (plot.get("name") == effective_target and plot.get("current_requested") == effective_target
                    and plot.get("current_command_completed") is True and plot.get("visible") is True
                    and plot.get("main_content_visible") is True
                    and plot.get("window_visible") is True and plot.get("window_minimized") is False
                    and (not require_model or plot.get("model_count", 0) > 0)):
                return plot
            raise PlotPreflightError("Explicit target/current-stage Plot did not pass visibility/content checks")
        if line.startswith("PLOT_FRONT "):
            if explicit:
                raise PlotPreflightError("Explicit restore presentation cannot use suppressed/legacy Plot evidence")
            plot = json.loads(line.removeprefix("PLOT_FRONT "))
            if plot.get("visible") or plot.get("suppressed"):
                return
            raise RuntimeError(f"MCP Live Model is not visible: {plot.get('error') or plot.get('state')}")
    raise RuntimeError("Plot probe returned no visibility evidence")


async def inspect_target_plot(item: str, target: str, *, require_model: bool = False) -> dict:
    """Independent, read-only terminal observation after Qt returns to its loop."""
    if not target or any(c in target for c in "'\"\\\r\n;"):
        raise PlotPreflightError("Invalid target Plot for terminal observation")
    code = ("import sys, json, importlib\n"
            f"sys.path.insert(0, {str(CHECKOUT / 'src')!r})\n"
            "from itasca_geolab import gui_plot\n"
            "importlib.reload(gui_plot)\n"
            "import itasca\n"
            f"_terminal_plot_observed=gui_plot.inspect_engine_plot(itasca,{target!r},{item!r},require_model={require_model!r})\n"
            "print('PLOT_OBSERVED '+json.dumps(_terminal_plot_observed))\n")
    client = await get_bridge_client()
    response = await client.execute_code(code=code, timeout_ms=10000)
    if response.get("status") != "success":
        raise PlotPreflightError("Terminal Plot observation failed: " + str(response.get("message")))
    for line in ((response.get("data") or {}).get("output") or "").splitlines():
        if line.startswith("PLOT_OBSERVED "):
            observed = json.loads(line.removeprefix("PLOT_OBSERVED "))
            if (observed.get("name") == target and observed.get("visible") is True
                    and observed.get("main_content_visible") is True
                    and (not require_model or observed.get("model_count", 0) > 0)):
                return observed
            raise PlotPreflightError("Terminal target PlotPage is absent, hidden, parked, or has an empty visible region")
    raise PlotPreflightError("Terminal Plot observation returned no main-view evidence")


# The split layout needs a 2560-wide desktop. A remote-session switch makes Windows
# re-enumerate the displays and fall back to 1024x768, where neither side-by-side nor
# stacked windows fit (2026-11-12). The working resolution is therefore pinned.
DISPLAY_TARGET = (2560, 1440)


async def _ensure_display(shell: tuple[str, ...]) -> dict:
    """Make the primary display DISPLAY_TARGET before any window is launched or tiled.

    The helper changes the mode dynamically (nothing is written to the registry), reads
    it back, and reports one DISPLAY_JSON line. Anything but a verified match refuses
    with the helper's reason; the GUI is never started on a desktop it cannot tile.
    """
    width, height = DISPLAY_TARGET
    script = HELPERS / "itasca_display_ensure.ps1"
    try:
        output = await _run(*shell, str(script), "-Width", str(width), "-Height", str(height), timeout=30)
    except RuntimeError as exc:
        match = re.search(r"DISPLAY_JSON (\{.*\})", str(exc))
        reason = json.loads(match.group(1)).get("reason") if match else str(exc)[-300:]
        raise RuntimeError(f"Display is not {width}x{height} and could not be set: {reason}") from exc
    match = re.search(r"DISPLAY_JSON (\{.*\})", output)
    if match is None:
        raise RuntimeError(f"Display check printed no result; cannot confirm {width}x{height}")
    data = json.loads(match.group(1))
    if not data.get("ok"):
        raise RuntimeError(f"Display is not {width}x{height} and could not be set: {data.get('reason')}")
    return data


async def prepare_gui(url: str, *, expected_instance: dict | None = None,
                      front_plot: str | None = None, require_model: bool = False,
                      live_plot_preset: str | None = None) -> dict | None:
    t_prep0 = time.perf_counter()
    endpoint = urlsplit(url)
    if endpoint.scheme != "http" or endpoint.hostname not in {"localhost", "127.0.0.1"}:
        return None
    route_file = RUNTIME / "MCP_PRIMARY_ROUTE.json"
    if sys.platform != "win32" or not route_file.is_file():
        return None
    route = json.loads(route_file.read_text(encoding="utf-8-sig"))
    product = next(
        (name for name, spec in route["products"].items() if spec["port"] == endpoint.port), None
    )
    if product is None:
        return None

    port = str(endpoint.port)
    powershell = str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe")
    shell = (powershell, "-NoProfile", "-NonInteractive", "-File")
    t_disp0 = time.perf_counter()
    await _ensure_display(shell)
    display_ms = round((time.perf_counter() - t_disp0) * 1000.0, 2)

    t_launch0 = time.perf_counter()
    health = await _health(url)
    if expected_instance is not None and (not health or health.get("instance") != expected_instance):
        raise RuntimeError("Bridge instance changed or is unavailable; no operation dispatched")
    started = health is None
    if health is None:
        dispatcher = RUNTIME.parent / route["dispatcher"]
        await _run(*shell, str(dispatcher), "-Product", product, timeout=115)
        health = await _health(url)
    launch_ms = round((time.perf_counter() - t_launch0) * 1000.0, 2)
    if not health or health.get("runtime_mode") != "gui" or health.get("version") != route["bridge_version"]:
        raise RuntimeError(f"Expected {product} GUI Bridge {route['bridge_version']} on port {port}")

    t_lay0 = time.perf_counter()
    layout = await _run(
        *shell, str(HELPERS / "itasca_gui_layout.ps1"),
        "-Action", "tile", "-AutoCodex", "-Product", product.lower(), timeout=15,
    )
    layout_ms = round((time.perf_counter() - t_lay0) * 1000.0, 2)
    placement = _check_split(layout, product)
    # Placement is reported, never asserted silently. Three outcomes reach the
    # caller: a verified split, a verified product-only degradation, or `legacy`
    # (no structured line at all). `legacy` is NOT a verified split - the older
    # printout carries no work area and no state evidence, so the caller is told
    # exactly that instead of being handed split_ok=True.
    if placement is None:
        placement = {
            "split_ok": False,
            "layout": "legacy",
            "verified": "human lines only: no work area and no window-state evidence",
            "dpi_level": None,
            "coord_space": None,
        }
    t_front0 = time.perf_counter()
    item = route["products"][product]["plot_item"]
    if front_plot is None and live_plot_preset is None:
        plot_evidence = await _front_plot("zone active on" if item == "zone" else item)
    else:
        plot_evidence = await _front_plot("zone active on" if item == "zone" else item,
                                         target=front_plot, require_model=require_model,
                                         live_plot_preset=live_plot_preset)
    front_plot_ms = round((time.perf_counter() - t_front0) * 1000.0, 2)
    return {"product": product.lower(), "port": endpoint.port, "started": started,
            "instance": health.get("instance") or {},
            "placement": placement, "plot_presentation": plot_evidence,
            "timings": {
                "display_ms": display_ms,
                "launch_ms": launch_ms,
                "layout_ms": layout_ms,
                "front_plot_ms": front_plot_ms,
                "total_prepare_ms": round((time.perf_counter() - t_prep0) * 1000.0, 2),
            }}


async def _check_no_active_tasks() -> None:
    client = await get_bridge_client()
    offset = 0
    while True:
        response = await client.list_tasks(offset=offset, limit=100)
        if not isinstance(response, dict) or response.get("status") != "success":
            raise RuntimeError(f"Could not verify active Bridge tasks: {response.get('message') or response.get('status')}")
        tasks = response.get("data")
        if not isinstance(tasks, list):
            raise RuntimeError(f"Unexpected task list structure: expected list in data, got {type(tasks).__name__}")
        for task in tasks:
            if isinstance(task, dict) and task.get("status") in {"pending", "running"}:
                t_id = task.get("task_id", "unknown")
                t_status = task.get("status")
                raise RuntimeError(f"Cannot execute_code while tracked task '{t_id}' is {t_status}; wait or interrupt it first")
        offset += len(tasks)
        pagination = response.get("pagination") or {}
        total_count = pagination.get("total_count", offset)
        if offset >= total_count:
            return
        if not tasks:
            raise RuntimeError("Could not complete the Bridge task inventory")


class VisibleGuiWorkflow(Middleware):
    def __init__(
        self,
        job_active: Callable[[], bool] = lambda: False,
        lock: asyncio.Lock | None = None,
        *,
        enforce_dynamic_visibility: bool | None = None,
        enforce_session_gate: bool | None = None,
    ) -> None:
        self._lock = lock if lock is not None else asyncio.Lock()
        self.job_active = job_active
        self.enforce_dynamic_visibility = enforce_dynamic_visibility
        self.enforce_session_gate = enforce_session_gate

    def _dynamic_visibility_enabled(self) -> bool:
        if self.enforce_dynamic_visibility is not None:
            return bool(self.enforce_dynamic_visibility)
        return os.getenv("ITASCA_DYNAMIC_TOOL_VISIBILITY") == "1"

    def _session_gate_enabled(self) -> bool:
        if self.enforce_session_gate is not None:
            return bool(self.enforce_session_gate)
        return os.getenv("ITASCA_ENFORCE_SESSION_GATE") == "1" or self._dynamic_visibility_enabled()

    async def on_list_tools(self, context, call_next):
        tools = list(await call_next(context))
        enforce = self._dynamic_visibility_enabled()
        active = bool(self.job_active())
        allowed = set(
            visible_tool_names(
                [getattr(t, "name", "") for t in tools],
                session_active=active,
                enforce_gate=enforce,
            )
        )
        filtered = []
        for tool in tools:
            name = getattr(tool, "name", "")
            if name not in allowed:
                continue
            tags = set(getattr(tool, "tags", None) or set())
            if name in SESSION_GATED_TOOLS:
                tags.add(REQUIRES_SESSION_TAG)
            meta = dict(getattr(tool, "meta", None) or {})
            meta["session_active"] = active
            meta["requires_active_gui_session"] = name in SESSION_GATED_TOOLS
            if hasattr(tool, "model_copy"):
                tool = tool.model_copy(update={"tags": tags, "meta": meta})
            else:
                try:
                    tool.tags = tags
                    tool.meta = meta
                except Exception:
                    pass
            filtered.append(tool)
        return filtered

    async def on_call_tool(self, context, call_next) -> ToolResult:
        if (
            self._session_gate_enabled()
            and context.message.name in SESSION_GATED_TOOLS
            and not self.job_active()
            and os.getenv("ITASCA_MCP_INTERNAL_GUI_PROBE") != "1"
        ):
            canonical = canonical_error_code("session_required")
            envelope = {
                "ok": False,
                "error": {
                    "code": "session_required",
                    "message": (
                        f"{context.message.name} requires an active GUI session; "
                        "call itasca_gui_job(action='open') first."
                    ),
                    "canonical_code": canonical,
                    "details": {
                        "tool": context.message.name,
                        "session_active": False,
                        "required_tool": "itasca_gui_job(action='open')",
                        "dispatched": False,
                        "canonical_code": canonical,
                    },
                },
            }
            return ToolResult(content=json.dumps(envelope, ensure_ascii=False), structured_content=envelope)
        if context.message.name not in TOOLS or os.getenv("ITASCA_MCP_INTERNAL_GUI_PROBE") == "1":
            before_active = bool(self.job_active())
            result = await call_next(context)
            after_active = bool(self.job_active())
            if before_active != after_active:
                fastmcp_ctx = getattr(context, "fastmcp_context", None)
                session = getattr(fastmcp_ctx, "session", None) if fastmcp_ctx is not None else None
                if session is not None and hasattr(session, "send_tool_list_changed"):
                    try:
                        await session.send_tool_list_changed()
                    except Exception:
                        pass
            return result
        async with self._lock:
            t_tool0 = time.perf_counter()
            try:
                from itasca_geolab.case_workflow import preflight
                preflight(**{key: value for key, value in (context.message.arguments or {}).items()
                             if key in {"entry_script", "code", "code_type"}}, reserve_hops=False)
                if self.job_active():
                    raise RuntimeError("Use the active GUI job; close it before using standalone execution tools")
                if context.message.name == "itasca_execute_code":
                    await _check_no_active_tasks()
                prepared = await prepare_gui(get_bridge_config().url)
            except Exception as exc:
                preflight_ms = round((time.perf_counter() - t_tool0) * 1000.0, 2)
                details = {
                    "bridge_url": get_bridge_config().url,
                    "dispatched": False,
                    **({"stage": "plot_front"} if isinstance(exc, PlotPreflightError) else {}),
                }
                canonical = canonical_error_code("gui_preflight_failed")
                envelope = {
                    "ok": False,
                    "timings": {"preflight_ms": preflight_ms, "total_tool_ms": preflight_ms},
                    "error": {
                        "code": "gui_preflight_failed",
                        "message": str(exc) or type(exc).__name__,
                        "canonical_code": canonical,
                        "details": {**details, "canonical_code": canonical},
                    },
                }
                return ToolResult(content=json.dumps(envelope), structured_content=envelope)
            preflight_ms = round((time.perf_counter() - t_tool0) * 1000.0, 2)
            t_exec0 = time.perf_counter()
            result = await call_next(context)
            call_next_ms = round((time.perf_counter() - t_exec0) * 1000.0, 2)
            payload = getattr(result, "structured_content", None)
            arguments = getattr(context.message, "arguments", None) or {}
            if (context.message.name == "itasca_execute_code" and isinstance(payload, dict) and payload.get("ok")
                    and code_restores_model(arguments.get("code", "")) and prepared is not None):
                t_pres0 = time.perf_counter()
                try:
                    presentation = await prepare_gui(get_bridge_config().url,
                        expected_instance=prepared.get("instance"), front_plot="MCP Live Model", require_model=True)
                    if not presentation or not (presentation.get("plot_presentation") or {}).get("visible"):
                        raise PlotPreflightError("Restored model has no verified visible Plot")
                    pres_ms = round((time.perf_counter() - t_pres0) * 1000.0, 2)
                    payload.setdefault("data", {})["plot_presentation"] = presentation["plot_presentation"]
                    payload["timings"] = {
                        "preflight_ms": preflight_ms,
                        "prepare_breakdown": (prepared or {}).get("timings"),
                        "call_next_ms": call_next_ms,
                        "restore_presentation_ms": pres_ms,
                        "total_tool_ms": round((time.perf_counter() - t_tool0) * 1000.0, 2),
                    }
                    return ToolResult(content=json.dumps(payload), structured_content=payload)
                except Exception as exc:
                    pres_ms = round((time.perf_counter() - t_pres0) * 1000.0, 2)
                    envelope = {
                        "ok": False,
                        "timings": {
                            "preflight_ms": preflight_ms,
                            "call_next_ms": call_next_ms,
                            "restore_presentation_ms": pres_ms,
                            "total_tool_ms": round((time.perf_counter() - t_tool0) * 1000.0, 2),
                        },
                        "error": {
                            "code": "restore_presentation_failed", "message": str(exc),
                            "details": {"dispatched": True, "execution_completed": True,
                                        "next_action": "Show the restored model; do not rerun the restore to fix display",
                                        "execution_result": payload},
                        },
                    }
                    return ToolResult(content=json.dumps(envelope), structured_content=envelope)
            if isinstance(payload, dict):
                payload["timings"] = {
                    "preflight_ms": preflight_ms,
                    "prepare_breakdown": (prepared or {}).get("timings"),
                    "call_next_ms": call_next_ms,
                    "restore_presentation_ms": 0.0,
                    "total_tool_ms": round((time.perf_counter() - t_tool0) * 1000.0, 2),
                }
                return ToolResult(content=json.dumps(payload), structured_content=payload)
            return result
