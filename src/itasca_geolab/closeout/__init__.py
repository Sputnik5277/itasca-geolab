"""Block 6: Case Closeout Assertions, Self-Repair & Bidirectional Experience Writeback."""
from __future__ import annotations

from . import assertions, asset_packager, audit_gallery_builder, audit_gallery_gate, closeout_service, contracts, writeback
from .audit_gallery_builder import build_audit_gallery_html
from .audit_gallery_gate import evaluate_audit_gallery_closeout
from .yu2026_physics_gates import evaluate_yu2026_physics_closeout
from .closeout_service import register, run_closeout_bundle
from .contracts import CloseoutBundle, CloseoutInput, WritebackReceipt

__all__ = [
    "CloseoutBundle",
    "CloseoutInput",
    "WritebackReceipt",
    "assertions",
    "asset_packager",
    "audit_gallery_builder",
    "audit_gallery_gate",
    "build_audit_gallery_html",
    "closeout_service",
    "contracts",
    "evaluate_audit_gallery_closeout",
    "evaluate_yu2026_physics_closeout",
    "register",
    "run_closeout_bundle",
    "writeback",
    "run_conditional_physics_and_gradient_gates",
]

from .conditional_gates import run_conditional_physics_and_gradient_gates
