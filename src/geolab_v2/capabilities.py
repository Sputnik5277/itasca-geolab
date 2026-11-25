from __future__ import annotations
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_CAPABILITIES_PATH = Path(__file__).resolve().parents[2] / "config" / "engine_capabilities.json"


@dataclass(frozen=True)
class ProductCapability:
    product: str
    version: str
    console_exe: str
    gui_exe: str
    embedded_python: str | None
    supports_headless_console: bool
    supports_gui_sidecar: bool
    supports_embedded_python: bool
    default_solve_driver: str
    default_render_driver: str | None
    recommended_threads: int
    console_sav_handoff_safe: bool | str  # True | False | "unverified"
    console_sav_bug: str | None
    evidence_ids: tuple[str, ...]
    known_hazards: tuple[str, ...]


class CapabilityRegistry:
    """Runtime Capability Registry loaded from declarative engine_capabilities.json."""

    def __init__(self, path: Path | str = DEFAULT_CAPABILITIES_PATH) -> None:
        self.path = Path(path)
        self._raw: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        self._products: dict[str, ProductCapability] = {}
        for name, cfg in self._raw["products"].items():
            self._products[name.lower()] = ProductCapability(
                product=name.lower(),
                version=str(cfg["version"]),
                console_exe=str(cfg["console_exe"]),
                gui_exe=str(cfg["gui_exe"]),
                embedded_python=cfg.get("embedded_python"),
                supports_headless_console=bool(cfg["supports_headless_console"]),
                supports_gui_sidecar=bool(cfg["supports_gui_sidecar"]),
                supports_embedded_python=bool(cfg["supports_embedded_python"]),
                default_solve_driver=str(cfg["default_solve_driver"]),
                default_render_driver=cfg.get("default_render_driver"),
                recommended_threads=int(cfg["recommended_threads"]),
                console_sav_handoff_safe=cfg.get("console_sav_handoff_safe", "unverified"),
                console_sav_bug=cfg.get("console_sav_bug"),
                evidence_ids=tuple(cfg.get("evidence_ids", ())),
                known_hazards=tuple(cfg.get("known_hazards", ())),
            )

    @property
    def raw(self) -> dict[str, Any]:
        return self._raw

    @property
    def rules(self) -> list[dict[str, Any]]:
        return list(self._raw.get("kernel_hazard_rules", []))

    @property
    def forbidden_plot_libs(self) -> set[str]:
        return set(self._raw.get("forbidden_external_plot_libs", []))

    def get_product(self, product: str) -> ProductCapability:
        key = product.strip().lower()
        if key not in self._products:
            raise KeyError(f"Unsupported product '{product}'. Known: {sorted(self._products)}")
        return self._products[key]

    def route_driver(self, product: str, operation: str = "solve") -> str:
        cap = self.get_product(product)
        op = operation.strip().lower()
        if op == "render":
            if not cap.supports_gui_sidecar or not cap.default_render_driver:
                raise ValueError(f"Product '{cap.product}' does not support GuiRenderSidecarDriver")
            return cap.default_render_driver
        return cap.default_solve_driver

    def recommend_threads(self, product: str, concurrent_workers: int = 1) -> int:
        cap = self.get_product(product)
        hp = self._raw.get("host_profile", {})
        cores = int(hp.get("physical_cores", 24))
        workers = max(1, int(concurrent_workers))
        if workers == 1:
            solo = int(hp.get("solo_threads", 16 if cores >= 16 else cap.recommended_threads))
            return max(cap.recommended_threads, min(solo, cores))
        return min(cap.recommended_threads, max(2, cores // workers))
