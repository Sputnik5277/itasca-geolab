"""Single source of truth for GeoLab repository and runtime paths."""
from __future__ import annotations

import os
from pathlib import Path

OWN_LIBRARY_ROOT = Path(os.environ.get("ITASCA_OWN_LIBRARY_ROOT", r"D:\CodexSidecars\itasca-mcp\own-library"))
PARITY_BRICKS_ROOT = Path(os.environ.get("ITASCA_PARITY_BRICKS_ROOT", str(OWN_LIBRARY_ROOT / "parity-bricks")))
CASES_ROOT = Path(os.environ.get("ITASCA_CASES_ROOT", str(OWN_LIBRARY_ROOT / "cases")))
GEOLAB_V2_RUNTIME = Path(os.environ.get("GEOLAB_V2_RUNTIME", r"D:\CodexSidecars\itasca-geolab\runtime\v2-supervisor"))
GEOLAB_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_LIVE_PROTECTED_ROOTS: tuple[Path, ...] = (OWN_LIBRARY_ROOT, GEOLAB_V2_RUNTIME)
