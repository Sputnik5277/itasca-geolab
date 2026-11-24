"""Put the "MCP Live Model" plot back in front of the GUI viewer.

Why this exists
---------------
Opening a data file in the GUI editor steals the viewer tile. The plot is then
moved into the hidden 'DOOM' container and the tile keeps the placeholder
"[select content]" widget. Closing the editor does NOT put the plot back, so a
finished or failed task leaves the user staring at an empty pane even though
the launcher reported PlotReady.

The product-side entry point is ``MainWindowPFC::onShowPlot(QString, int)``.
Calling it re-docks the plot into the visible tile.

Usage
-----
    python itasca_plot_front.py --port 9014 --product pfc2d
    python itasca_plot_front.py --port 9011 --product flac3d --json-out D:/tmp/x.json
    python itasca_plot_front.py --port 9014 --product pfc2d --name "PFC2D Combined"

Exit code 0 means the plot dock is visible; 1 means it is still hidden.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from itasca_personal.gui_plot import FRONT_CODE

PLOT_NAME = "MCP Live Model"


def _python() -> str:
    """Interpreter that can talk MCP: env override, then the shared venv."""
    override = os.environ.get("ITASCA_MCP_PYTHON", "")
    if override and os.path.isfile(override):
        return override
    runtime = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pinned = os.path.join(runtime, "mcp-venv", "Scripts", "python.exe")
    if os.path.isfile(pinned):
        return pinned
    return sys.executable

PLOT_ITEM = {
    "pfc2d": "ball",
    "pfc3d": "ball",
    "flac3d": "zone active on",
    "3dec": "block",
}

def _text(result) -> str:
    parts = []
    for item in getattr(result, "content", []) or []:
        chunk = getattr(item, "text", None)
        if chunk is not None:
            parts.append(chunk)
    return "\n".join(parts)


async def run(args) -> int:
    bridge = "http://127.0.0.1:%d" % args.port
    params = StdioServerParameters(
        command=_python(),
        args=["-m", "itasca_mcp.server", "--bridge-url", bridge],
        env={**os.environ, "ITASCA_MCP_BRIDGE_URL": bridge, "PYTHONIOENCODING": "utf-8"},
    )
    code = FRONT_CODE.replace("__NAME__", args.name).replace(
        "__ITEM__", PLOT_ITEM[args.product]
    )
    summary = {"product": args.product, "port": args.port, "plot_name": args.name}

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(
                "itasca_execute_code",
                {"code": code, "timeout": args.timeout},
            )

    raw = _text(result)
    is_error = bool(getattr(result, "isError", False))
    output = ""
    try:
        parsed = json.loads(raw)
        output = str(((parsed.get("data") or {}).get("output")) or "")
    except Exception:
        parsed = {"raw": raw}

    payload = None
    for line in output.splitlines():
        if line.startswith("PLOT_FRONT "):
            try:
                payload = json.loads(line[len("PLOT_FRONT "):])
            except Exception:
                payload = None

    summary["is_error"] = is_error
    summary["plot"] = payload
    summary["output"] = output.strip()
    if payload is None:
        summary["envelope"] = parsed

    if args.json_out:
        directory = os.path.dirname(os.path.abspath(args.json_out))
        if directory and not os.path.isdir(directory):
            os.makedirs(directory, exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, ensure_ascii=False, indent=2)

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if is_error or not payload or not payload.get("visible"):
        return 1
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--product", required=True, choices=sorted(PLOT_ITEM))
    parser.add_argument("--name", default=PLOT_NAME)
    parser.add_argument("--json-out", default="")
    parser.add_argument("--timeout", type=int, default=20)
    args = parser.parse_args()
    args.timeout = max(1, min(20, args.timeout))
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
