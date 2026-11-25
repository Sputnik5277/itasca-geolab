from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol


@dataclass
class DriverJobSpec:
    job_id: str
    product: str
    operation: str
    script_text: str
    language: str = "dat"
    timeout_seconds: float = 180.0
    expected_sav_name: str | None = None
    input_sav_path: Path | None = None
    output_png_name: str = "render_2400x1600.png"
    plot_title: str = "Itasca-GeoLab v2 Benchmark"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class DriverOutcome:
    status: str  # SUCCEEDED | FAILED | CRASHED | CANCELLED
    worker_pid: int | None = None
    exit_code: int | None = None
    peak_memory_bytes: int = 0
    elapsed_seconds: float = 0.0
    log_path: Path | None = None
    crash_dump_path: Path | None = None
    produced_files: dict[str, Path] = field(default_factory=dict)
    result: dict[str, Any] = field(default_factory=dict)
    error: dict[str, Any] | None = None


class ItascaRuntimeDriver(Protocol):
    driver_name: str
    supported_products: tuple[str, ...]

    def run(
        self,
        spec: DriverJobSpec,
        work_dir: Path,
        dump_dir: Path,
        on_event: Callable[[str, dict[str, Any]], None],
        on_pid: Callable[[int, Any], None],
    ) -> DriverOutcome:
        ...
