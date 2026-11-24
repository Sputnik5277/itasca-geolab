"""Check the configured Codex Itasca routes without starting any engine."""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import subprocess
import tempfile
import tomllib
import zipfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SOURCE = Path(__file__).resolve().parent
CHECKOUT = SOURCE.parents[1]
GUI_ACTIONS = {"open", "execute_code", "run", "status", "close"}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


async def list_tools(session: ClientSession) -> dict:
    listed = {}
    cursor = None
    while True:
        page = await session.list_tools(cursor=cursor)
        listed.update((item.name, item) for item in page.tools)
        cursor = page.nextCursor
        if not cursor:
            return listed


async def upstream_schemas(command: str, commit: str) -> dict:
    archive = subprocess.check_output(
        ["git", "-C", str(CHECKOUT), "archive", "--format=zip", commit, "src/itasca_mcp"],
        timeout=30,
    )
    with tempfile.TemporaryDirectory(prefix="itasca-upstream-schema-") as tmp:
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            bundle.extractall(tmp)
        src = str(Path(tmp) / "src")
        env = {**os.environ, "PYTHONPATH": src}
        async with stdio_client(StdioServerParameters(
            command=command, args=["-m", "itasca_mcp.server"], cwd=src, env=env,
        )) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return {name: tool.inputSchema for name, tool in (await list_tools(session)).items()}


def verify_upstream_schema(server: str, name: str, expected: dict, actual: dict) -> None:
    required = set(expected.get("required", []))
    require(set(actual.get("required", [])) == required, f"{server}: {name} changed required parameters")
    properties = actual.get("properties", {})
    for key, schema in expected.get("properties", {}).items():
        require(properties.get(key) == schema, f"{server}: {name}.{key} changed upstream schema")
    if name == "itasca_execute_task":
        # The fork adds optional snapshot inputs; compare the original fields
        # and the rest of the contract without counting those extensions.
        actual = {**actual, "properties": {key: properties[key] for key in expected["properties"]}}
    require(actual == expected, f"{server}: {name} changed upstream schema")


async def audit_server(name: str, entry: dict, port: int, upstream: dict) -> dict:
    endpoint = f"http://127.0.0.1:{port}"
    require(entry.get("enabled", True), f"{name}: disabled")
    require(
        entry.get("args") == ["-m", "itasca_personal.server", "--bridge-url", endpoint],
        f"{name}: unexpected entrypoint or port",
    )
    require(entry.get("env", {}).get("ITASCA_MCP_BRIDGE_URL") == endpoint,
            f"{name}: environment endpoint disagrees")
    env = {**os.environ, **entry.get("env", {})}
    command = entry["command"]
    cwd = entry.get("cwd")
    origin = subprocess.check_output(
        [command, "-c", "import json, itasca_mcp, itasca_personal.server as s;"
         " print(json.dumps([itasca_mcp.__version__, itasca_mcp.__file__, s.__file__]))"],
        env=env, cwd=cwd, text=True, timeout=20,
    )
    version, core, personal = json.loads(origin)
    for module, path in (("itasca_mcp", core), ("itasca_personal", personal)):
        require(Path(path).resolve().parent == CHECKOUT / "src" / module,
                f"{name}: {module} loads from a different checkout")
    async with stdio_client(StdioServerParameters(
        command=command, args=entry["args"], env=env, cwd=cwd,
    )) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await list_tools(session)
            missing = (upstream.keys() | {"itasca_gui_job", "itasca_personal_search"}) - listed.keys()
            require(not missing, f"{name}: missing {sorted(missing)}")
            for tool_name, schema in upstream.items():
                verify_upstream_schema(name, tool_name, schema, listed[tool_name].inputSchema)
            actions = listed["itasca_gui_job"].inputSchema["properties"]["action"]["enum"]
            require(set(actions) == GUI_ACTIONS, f"{name}: unexpected GUI actions")
            for software, path in (("pfc", "ball.rotation"), ("flac", "zone.area")):
                result = await session.call_tool("itasca_browse_doc", {
                    "software": software, "source": "fish", "version": "9.0", "path": path,
                })
                payload = result.structuredContent or json.loads(result.content[0].text)
                require(payload["ok"] and payload["data"]["entries"][0]["dimension"] == "2D",
                        f"{name}: current FISH documentation missing for {path}")
    return {"server": name, "port": port, "mcp_version": version,
            "tools": sorted(listed), "upstream_schemas_checked": sorted(upstream),
            "gui_actions": sorted(actions)}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(
        os.environ.get("CODEX_HOME") or Path.home() / ".codex",
    ) / "config.toml")
    parser.add_argument("--runtime", type=Path, default=CHECKOUT.parent / "runtime")
    args = parser.parse_args()
    runtime = args.runtime.resolve()
    files = [SOURCE / "MCP_PRIMARY_ROUTE.json", *sorted((SOURCE / "scripts").glob("*"))]
    verified = []
    for src in files:
        if not src.is_file():
            continue
        relative = src.relative_to(SOURCE)
        installed = runtime / relative
        require(src.read_text(encoding="utf-8-sig") == installed.read_text(encoding="utf-8-sig"),
                f"runtime differs: {relative}")
        verified.append(relative.as_posix())
    routes = json.loads((runtime / "MCP_PRIMARY_ROUTE.json").read_text(encoding="utf-8-sig"))
    config = tomllib.loads(args.config.read_text(encoding="utf-8-sig"))["mcp_servers"]
    commit = subprocess.check_output(
        ["git", "-C", str(CHECKOUT), "rev-parse", "main"], text=True, timeout=10,
    ).strip()
    products = [(f"itasca-{name.lower()}", spec["port"]) for name, spec in routes["products"].items()]
    upstream = await asyncio.wait_for(upstream_schemas(config[products[0][0]]["command"], commit), 45)
    require(bool(upstream), "upstream baseline exposed no tools")
    reports = []
    for name, port in products:
        reports.append(await asyncio.wait_for(audit_server(name, config[name], port, upstream), 35))
    print(json.dumps({"checked_runtime_files": verified,
                      "upstream_commit": commit,
                      "configured_bridge_version": routes["bridge_version"],
                      "servers": reports}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
