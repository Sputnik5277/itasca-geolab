"""Bridge /health capability negotiation for itasca-geolab (0.6.3 / 0.6.13 / 0.6.16+).

Avoids hardcoding version assumptions across mixed 9.0 (0.6.13/0.6.16) and 7.0 (0.6.3)
bridges by inspecting live /health payloads and classifying supported protocol features.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from typing import Any

_VER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def parse_semver(raw: Any) -> tuple[int, int, int]:
    """Parse major.minor.patch tuple from a version string; returns (0, 0, 0) if unknown."""
    m = _VER_RE.search(str(raw or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


@dataclass(frozen=True)
class BridgeCapabilities:
    bridge_url: str
    reachable: bool
    bridge_version: str
    has_instance_epoch: bool
    has_structural_envelope: bool
    has_plot_ast_guard: bool
    has_stale_task_convergence: bool
    instance_id: str | None
    pid: int | None
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["warnings"] = list(self.warnings)
        return out


def negotiate_capabilities_from_health(
    health_payload: dict[str, Any] | None,
    *,
    bridge_url: str = "",
) -> BridgeCapabilities:
    """Derive explicit BridgeCapabilities from a /health JSON payload."""
    if not isinstance(health_payload, dict):
        return BridgeCapabilities(
            bridge_url=bridge_url,
            reachable=False,
            bridge_version="unknown",
            has_instance_epoch=False,
            has_structural_envelope=False,
            has_plot_ast_guard=False,
            has_stale_task_convergence=False,
            instance_id=None,
            pid=None,
            warnings=("bridge_unreachable_or_invalid_health",),
        )

    raw_ver = str(
        health_payload.get("version")
        or health_payload.get("bridge_version")
        or (health_payload.get("data") or {}).get("version")
        or "unknown"
    ).strip()
    ver = parse_semver(raw_ver)

    inst = health_payload.get("instance") or health_payload.get("bridge_instance")
    if not isinstance(inst, dict):
        inst = None
    inst_id = str(inst.get("instance_id")) if inst and inst.get("instance_id") else None
    pid = int(inst["pid"]) if inst and isinstance(inst.get("pid"), int) else None

    explicit_caps = health_payload.get("capabilities")
    cap_set = set(explicit_caps) if isinstance(explicit_caps, (list, tuple, set)) else set()

    has_instance_epoch = bool(inst_id) or ("instance_epoch" in cap_set)
    has_structural_envelope = ("structural_envelope" in cap_set) or (ver >= (0, 6, 13) and has_instance_epoch)
    has_plot_ast_guard = ("plot_ast_guard" in cap_set) or (ver >= (0, 6, 13))
    has_stale_task_convergence = ("stale_task_convergence" in cap_set) or (ver >= (0, 6, 13))

    warnings: list[str] = []
    if not has_instance_epoch:
        warnings.append("missing_instance_epoch: bridge cannot distinguish restart epochs (legacy <=0.6.3)")
    if not has_plot_ast_guard:
        warnings.append("missing_plot_ast_guard: rely on GeolabExecutionMiddleware preflight only")
    if (0, 6, 13) <= ver < (0, 6, 16):
        warnings.append("bridge_0_6_13_pinned: 0.6.16 DEP-3 candidate available when live GUI verification is scheduled")

    return BridgeCapabilities(
        bridge_url=bridge_url,
        reachable=True,
        bridge_version=raw_ver,
        has_instance_epoch=has_instance_epoch,
        has_structural_envelope=has_structural_envelope,
        has_plot_ast_guard=has_plot_ast_guard,
        has_stale_task_convergence=has_stale_task_convergence,
        instance_id=inst_id,
        pid=pid,
        warnings=tuple(warnings),
    )


def probe_bridge_capabilities(bridge_url: str, *, timeout_s: float = 1.5) -> BridgeCapabilities:
    """Query ``<bridge_url>/health`` (read-only) and return negotiated capabilities."""
    url = bridge_url.rstrip("/") + "/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        return negotiate_capabilities_from_health(payload, bridge_url=bridge_url)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return negotiate_capabilities_from_health(None, bridge_url=bridge_url)
