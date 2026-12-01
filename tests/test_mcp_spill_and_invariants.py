"""Red->Green property tests for full-MCP token spill bounds & line-budget invariants (Track D)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.mark.parametrize("n_items", [5, 50, 400, 1500])
def test_bound_mcp_payload_preserves_small_and_bounds_large(tmp_path: Path, n_items: int):
    from itasca_geolab.core.io_guards import bound_mcp_payload

    payload = {
        "ok": True,
        "case_id": "TEST_CASE",
        "items": [{"idx": i, "text": "x" * 120} for i in range(n_items)],
    }
    raw_size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    out = bound_mcp_payload(payload, spill_dir=tmp_path, tag=f"t_{n_items}", max_bytes=8192)
    out_size = len(json.dumps(out, ensure_ascii=False).encode("utf-8"))

    if raw_size <= 8192:
        assert out == payload
    else:
        assert out.get("payload_spilled") is True
        assert out_size < raw_size
        assert out_size <= 10240
        sp = Path(out["spill_path"])
        assert sp.is_file()
        assert json.loads(sp.read_text(encoding="utf-8")) == payload


def test_file_line_count_invariants_enforced():
    repo_root = Path(__file__).resolve().parents[1]
    caps = {
        "src/geolab_v2/mcp_server.py": 682,
        "src/geolab_v2/contract_guard.py": 250,
        "src/geolab_v2/admission.py": 658,
        "src/geolab_v2/rsi_live_hook.py": 500,
        "src/geolab_v2/rsi_promoter.py": 663,
        "src/geolab_v2/knowledge_port.py": 500,
        "src/geolab_v2/plot_render_bridge.py": 500,
        "src/itasca_geolab/code/constitutive_router.py": 500,
        "src/itasca_geolab/code/slot_backbone_specs.py": 500,
        "src/itasca_geolab/code/slot_compiler.py": 500,
        "src/itasca_geolab/plot/plot_plan_executor.py": 500,
        "src/itasca_geolab/plot/pub01_adapter.py": 500,
        "src/itasca_geolab/plot/plot_archetype_adapters.py": 500,
        "src/itasca_geolab/plot/ae_3d_bubble_plot.py": 500,
        "src/itasca_geolab/plot/ae_diagnostics_plot.py": 500,
        "src/itasca_geolab/plot/matrix_adapters.py": 500,
        "src/itasca_geolab/plot/std01_adapter.py": 500,
        "src/itasca_geolab/plot/par01_adapter.py": 500,
        "src/itasca_geolab/plot/par01_generic_rows.py": 500,
    }
    for rel, max_l in caps.items():
        p = repo_root / rel
        if p.is_file():
            n = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
            assert n <= max_l, f"{rel} exceeded cap: {n}L > {max_l}L"
