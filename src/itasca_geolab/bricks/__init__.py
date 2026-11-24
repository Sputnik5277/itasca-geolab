"""Theory-Simulation Parity Bricks engine, preflight gate, and FTS5 sync adapter."""
from .engine import BrickRepository, compose_check, emit_skeleton, validate_repository
from .fts_adapter import collect_parity_brick_entries, sync_parity_bricks_to_fts
from .gate import ParityBrickGateError, enforce_parity_bricks_text
__all__ = [
    "BrickRepository",
    "ParityBrickGateError",
    "collect_parity_brick_entries",
    "compose_check",
    "emit_skeleton",
    "enforce_parity_bricks_text",
    "sync_parity_bricks_to_fts",
    "validate_repository",
]
