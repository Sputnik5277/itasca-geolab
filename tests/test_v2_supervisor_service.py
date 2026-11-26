"""Tests for Itasca-GeoLab v2 Streamable HTTP Supervisor service & Bearer token rotation (Decision 1A/2A/3A)."""
from __future__ import annotations

import ast
import importlib.util
import json
import sys
import time
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_script_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_v2_token_init_and_zero_downtime_rotation(tmp_path: Path) -> None:
    rot = _load_script_module("rotate_v2_token_test", "scripts/rotate_v2_token.py")
    svc = _load_script_module("v2_supervisor_service_test", "scripts/v2_supervisor_service.py")

    tok_file = tmp_path / "v2-auth-tokens.json"
    d1 = rot.init_or_rotate_token(tok_file, rotate=False)
    assert len(d1["active"]) == 64
    assert d1["previous"] is None

    # Idempotent init does not overwrite active key
    d1_again = rot.init_or_rotate_token(tok_file, rotate=False)
    assert d1_again["active"] == d1["active"]

    store = svc.HotReloadTokenStore(tok_file)
    assert store.verify_header(f"Bearer {d1['active']}") is True
    assert store.verify_header("Bearer wrong-key") is False

    # Rotate with 60s grace: BOTH active and previous valid during grace, previous rejected after expiry
    d2 = rot.init_or_rotate_token(tok_file, rotate=True, grace_seconds=60.0)
    assert d2["active"] != d1["active"]
    assert d2["previous"] == d1["active"]
    assert store.verify_header(f"Bearer {d2['active']}") is True
    assert store.verify_header(f"Bearer {d1['active']}", now=time.time() + 10.0) is True
    assert store.verify_header(f"Bearer {d1['active']}", now=time.time() + 120.0) is False


@pytest.mark.asyncio
async def test_v2_asgi_host_403_bearer_401_health_and_mcp_initialize(tmp_path: Path) -> None:
    rot = _load_script_module("rotate_v2_token_asgi", "scripts/rotate_v2_token.py")
    svc = _load_script_module("v2_supervisor_service_asgi", "scripts/v2_supervisor_service.py")

    tok_file = tmp_path / "tokens.json"
    d = rot.init_or_rotate_token(tok_file, rotate=False)
    token = d["active"]

    app, sup = svc.create_app(
        runtime_dir=tmp_path / "rt",
        token_file=tok_file,
        capabilities_path=REPO_ROOT / "config" / "engine_capabilities.json",
        allowed_hosts=frozenset({"127.0.0.1", "localhost", "100.68.108.108"}),
    )
    try:
        # Exercise FastMCP ASGI lifespan properly
        async with app.app.lifespan(app.app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:19080") as client:
                # 1. /health unauthenticated OK
                r_h = await client.get("/health")
                assert r_h.status_code == 200
                body_h = r_h.json()
                assert body_h["status"] == "ok"
                assert body_h["tools_count"] == 7

                # 2. DNS-rebinding Host header rejected with 403
                r_403 = await client.get("/health", headers={"Host": "evil.attacker.com:19080"})
                assert r_403.status_code == 403

                # 3. Missing/wrong Bearer token rejected with 401
                r_401 = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
                assert r_401.status_code == 401

                # 4. Authenticated MCP Streamable HTTP initialize + tools/list returns exact 6 primitives
                headers = {
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                }
                r_init = await client.post(
                    "/mcp",
                    headers=headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {},
                            "clientInfo": {"name": "pytest-v2", "version": "1.0"},
                        },
                    },
                )
                assert r_init.status_code == 200, r_init.text
                sid = r_init.headers.get("mcp-session-id")
                assert sid, f"Missing mcp-session-id header: {r_init.headers}"

                headers["Mcp-Session-Id"] = sid
                await client.post(
                    "/mcp",
                    headers=headers,
                    json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                )
                r_list = await client.post(
                    "/mcp",
                    headers=headers,
                    json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                )
                assert r_list.status_code == 200, r_list.text
                raw = r_list.text
                # Handle either JSON or SSE framed MCP response
                if "data:" in raw:
                    data_lines = [ln[5:].strip() for ln in raw.splitlines() if ln.startswith("data:")]
                    payload = json.loads(data_lines[-1])
                else:
                    payload = r_list.json()
                tool_names = sorted(t["name"] for t in payload["result"]["tools"])
                assert tool_names == [
                    "itasca_artifact",
                    "itasca_job",
                    "itasca_knowledge",
                    "itasca_pipeline",
                    "itasca_render",
                    "itasca_submit",
                    "itasca_verify",
                ]
    finally:
        sup.shutdown()


def test_v2_promoted_code_zero_setattr_and_zero_dep3_patches() -> None:
    targets = list((REPO_ROOT / "src" / "geolab_v2").rglob("*.py")) + [
        REPO_ROOT / "scripts" / "v2_supervisor_service.py",
        REPO_ROOT / "scripts" / "rotate_v2_token.py",
    ]
    for p in targets:
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr":
                raise AssertionError(f"Forbidden setattr() in {p}:{node.lineno}")
    assert list((REPO_ROOT / "vendor" / "bridge-upstream-v0.6.16").rglob("*.patch")) == []
