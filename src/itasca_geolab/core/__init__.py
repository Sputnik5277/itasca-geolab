"""Shared core path resolvers and guarded atomic I/O primitives."""
from __future__ import annotations

from .io_guards import (
    DEFAULT_CANONICAL_IGNORE_KEYS,
    assert_isolated_write_target,
    atomic_write_json,
    canonical_sha256,
    is_pytest_live_target_blocked,
    sha256_bytes,
    sha256_file,
)
from .paths import (
    CASES_ROOT,
    DEFAULT_LIVE_PROTECTED_ROOTS,
    GEOLAB_REPO_ROOT,
    GEOLAB_V2_RUNTIME,
    OWN_LIBRARY_ROOT,
    PARITY_BRICKS_ROOT,
)

__all__ = [
    "CASES_ROOT",
    "DEFAULT_CANONICAL_IGNORE_KEYS",
    "DEFAULT_LIVE_PROTECTED_ROOTS",
    "GEOLAB_REPO_ROOT",
    "GEOLAB_V2_RUNTIME",
    "OWN_LIBRARY_ROOT",
    "PARITY_BRICKS_ROOT",
    "assert_isolated_write_target",
    "atomic_write_json",
    "canonical_sha256",
    "is_pytest_live_target_blocked",
    "sha256_bytes",
    "sha256_file",
]
