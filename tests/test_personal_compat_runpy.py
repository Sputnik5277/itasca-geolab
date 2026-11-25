"""Regression tests for `python -m itasca_personal.*` runpy InspectLoader compatibility."""
from __future__ import annotations

import importlib
import subprocess
import sys


def test_fresh_process_runpy_personal_server_and_nested_subpackage() -> None:
    """Fresh `python -m` entrypoint execution (matching MCP stdio launch) succeeds via _AliasLoader."""
    probe = (
        "import runpy; "
        "m1, s1, c1 = runpy._get_module_details('itasca_personal.server'); "
        "assert m1 == 'itasca_personal.server' and s1.origin and 'itasca_geolab' in s1.origin and c1 is not None; "
        "m2, s2, c2 = runpy._get_module_details('itasca_personal.code.dual_host_lock'); "
        "assert m2 == 'itasca_personal.code.dual_host_lock' and s2.origin and s2.origin.endswith('dual_host_lock.py') and c2 is not None"
    )
    r = subprocess.run([sys.executable, "-B", "-c", probe], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_alias_finder_inspect_loader_interface() -> None:
    """_AliasFinder returns InspectLoader spec supporting get_code/get_source/get_filename/is_package."""
    import itasca_personal

    finder = itasca_personal._AliasFinder()
    spec = finder.find_spec("itasca_personal.server")
    assert spec is not None and spec.origin is not None
    assert spec.loader.get_code("itasca_personal.server") is not None
    assert "upstream_main" in (spec.loader.get_source("itasca_personal.server") or "")
    assert spec.loader.get_filename("itasca_personal.server").endswith("server.py")
    assert spec.loader.is_package("itasca_personal.server") is False

    pkg_spec = finder.find_spec("itasca_personal.code")
    assert pkg_spec is not None and pkg_spec.loader.is_package("itasca_personal.code") is True


def test_import_personal_server_exposes_main_and_mcp() -> None:
    s_personal = importlib.import_module("itasca_personal.server")
    s_geolab = importlib.import_module("itasca_geolab.server")
    assert s_personal.main is s_geolab.main
    assert s_personal.mcp is s_geolab.mcp
