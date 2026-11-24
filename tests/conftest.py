"""Shared pytest isolation: block accidental live 9011-9014 context fetches during unit tests."""
from __future__ import annotations

import os
import pytest


@pytest.fixture(autouse=True)
def _isolate_upstream_bridge_context(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """Prevent upstream @with_context from hitting live 127.0.0.1:901x ports in unit tests."""
    if os.environ.get("ITASCA_TEST_ALLOW_LIVE_CONTEXT") == "1":
        return
    # Skip only for tests specifically testing bridge context extraction itself
    if "context" in request.node.nodeid.lower():
        return
    try:
        from itasca_mcp.bridge import context as bridge_ctx
        async def _no_live_context(*args, **kwargs):
            return None
        monkeypatch.setattr(bridge_ctx, "fetch_bridge_context", _no_live_context)
    except Exception:
        pass
