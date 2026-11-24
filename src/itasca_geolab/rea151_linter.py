"""Backward-compatible shim for Block 2 code.rea151_linter."""
from __future__ import annotations

from .code.rea151_linter import check_rea151_gate, find_rea151_violations

__all__ = ["check_rea151_gate", "find_rea151_violations"]
