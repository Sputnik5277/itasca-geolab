"""Substore 5 (evolution_runs: module-runs, evolution_ledger, autoloop.sqlite3, e1-ledger)."""
from __future__ import annotations

import importlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from ..config import RECORDS_DIR

DEFAULT_EVOLUTION_LEDGER = Path(__file__).resolve().parent.parent / "evolution_ledger.jsonl"

LAZY_MODULES = ("batch_plan", "batch_store", "incident", "ledger")


def evolution_inventory(
    *,
    records_dir: Path | None = None,
    ledger_jsonl: Path | None = None,
) -> dict[str, Any]:
    rdir = Path(records_dir) if records_dir else RECORDS_DIR
    led = Path(ledger_jsonl) if ledger_jsonl else DEFAULT_EVOLUTION_LEDGER
    mod_runs = rdir / "module-runs"
    auto_db = rdir / "autoloop.sqlite3"
    module_run_jsons = sum(1 for f in mod_runs.glob("*.json")) if mod_runs.is_dir() else 0
    ledger_lines = sum(1 for _ in led.open(encoding="utf-8", errors="ignore")) if led.is_file() else 0
    gate_events = 0
    if auto_db.is_file():
        try:
            with sqlite3.connect(f"file:{auto_db}?mode=ro", uri=True, timeout=15.0) as db:
                db.execute("PRAGMA busy_timeout=5000;")
                row = db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='gate_events'").fetchone()
                if row and row[0]:
                    gate_events = int(db.execute("SELECT COUNT(*) FROM gate_events").fetchone()[0])
        except sqlite3.Error:
            pass
    return {
        "module_runs_json": module_run_jsons,
        "evolution_ledger_lines": ledger_lines,
        "autoloop_gate_events": gate_events,
    }


def __getattr__(name: str):
    if name in LAZY_MODULES:
        return importlib.import_module(f"..{name}", __package__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
