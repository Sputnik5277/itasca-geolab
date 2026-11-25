"""M4 Declarative Graph IR, pure-Python cycle-aware Sugiyama layout, and journal roadmap rendering tests."""
from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PLOT_DIR = REPO_ROOT / "src" / "itasca_geolab" / "plot"


def test_layout_cycle_detection_layering_crossings_and_determinism() -> None:
    from itasca_geolab.plot.roadmap_layout import (
        assign_layers,
        barycenter_order,
        count_crossings,
        find_back_edges,
        is_acyclic,
        layout_roadmap,
    )

    nodes = [
        {"id": "a", "label": "Init"},
        {"id": "b", "label": "Flow"},
        {"id": "c", "label": "Check"},
    ]
    edges = [
        {"src": "a", "dst": "b", "kind": "flow"},
        {"src": "b", "dst": "c", "kind": "flow"},
        {"src": "c", "dst": "a", "kind": "coupling"},
    ]
    back = find_back_edges(nodes, edges)
    assert back == [("c", "a")]
    back_set = set(back)
    dag_edges = [
        {"src": e["dst"], "dst": e["src"]} if (e["src"], e["dst"]) in back_set else {"src": e["src"], "dst": e["dst"]}
        for e in edges
    ]
    assert is_acyclic(nodes, dag_edges) is True
    layers = assign_layers(nodes, dag_edges)
    for e in dag_edges:
        assert layers[e["dst"]] > layers[e["src"]]

    # Crossing check on a 2-layer X-cross graph
    c_nodes = [{"id": n} for n in ("n1", "n2", "n3", "n4")]
    c_layers = {"n1": 0, "n2": 0, "n3": 1, "n4": 1}
    c_edges = [{"src": "n1", "dst": "n4"}, {"src": "n2", "dst": "n3"}]
    init_order = {0: ["n1", "n2"], 1: ["n3", "n4"]}
    init_cross = count_crossings(init_order, c_edges)
    opt_order = barycenter_order(init_order, c_edges, sweeps=24)
    opt_cross = count_crossings(opt_order, c_edges)
    assert opt_cross <= init_cross
    assert opt_cross == 0

    ir = {
        "case_id": "DET_TEST",
        "nodes": [
            {"id": "n1", "label": "理论抽提", "sublabel": "$\\sigma_c = 12$ MPa", "module": "theory", "kind": "data"},
            {"id": "n2", "label": "建立脚本", "sublabel": "FLAC3D", "module": "code", "kind": "process"},
            {"id": "n3", "label": "求解监控", "sublabel": "Ratio $10^{-5}$", "module": "monitor", "kind": "decision"},
        ],
        "edges": [
            {"src": "n1", "dst": "n2", "kind": "flow", "label": ""},
            {"src": "n2", "dst": "n3", "kind": "flow", "label": ""},
            {"src": "n3", "dst": "n2", "kind": "feedback", "label": "返工"},
        ],
    }
    sizes = {n["id"]: (2.4, 0.9) for n in ir["nodes"]}
    l1 = layout_roadmap(ir, sizes)
    l2 = layout_roadmap(ir, sizes)
    assert l1["positions"] == l2["positions"]


def test_ir_hash_and_paper_extraction_adapters() -> None:
    from itasca_geolab.plot.roadmap_ir import build_ir_from_paper_extraction, ir_hash, validate_ir

    pe_v04 = {
        "schema_version": "1.0",
        "case_id": "V04_test",
        "constitutive_and_weakening_equations": {"equations": [{"name": "Water softening"}]},
        "numerical_model_setup": {"software": "FLAC3D", "constitutive_and_flow_models": "Mohr-Coulomb + Darcy"},
        "simulation_matrix_and_benchmarks": {"immersion_iteration_evolution_36m": [{"iter": 40}]},
    }
    ir_v04 = build_ir_from_paper_extraction(pe_v04, "V04_test")
    assert validate_ir(ir_v04) == []
    assert any(e["kind"] in ("coupling", "feedback", "calibration") for e in ir_v04["edges"])

    h1 = ir_hash(ir_v04)
    h2 = ir_hash(ir_v04)
    assert h1 == h2 and len(h1) == 64
    ir_mod = {**ir_v04, "nodes": [{**ir_v04["nodes"][0], "label": "Changed Label"}, *ir_v04["nodes"][1:]]}
    assert ir_hash(ir_mod) != h1

    pe_v03b = {
        "schema_version": "1.0",
        "case_id": "V03b_test",
        "specimen_geometry_and_properties": {"groups": [{"name": "Dry"}, {"name": "Natural"}, {"name": "Saturated"}]},
        "constitutive_and_strength_equations": {"equations": [{"name": "BTS"}]},
    }
    ir_v03b = build_ir_from_paper_extraction(pe_v03b, "V03b_test")
    assert validate_ir(ir_v03b) == []
    assert any(e["kind"] in ("calibration", "feedback") for e in ir_v03b["edges"])

    pe_v03a = {
        "experimental_and_numerical_water_state_matrix": [
            {"group_id": "Dry", "state_zh": "干燥"},
            {"group_id": "Natural", "state_zh": "自然"},
            {"group_id": "Saturated", "state_zh": "饱水"},
        ],
        "constitutive_and_water_weakening_equations": [{"eq_id": "Eq_1", "name": "BTS"}],
    }
    ir_v03a = build_ir_from_paper_extraction(pe_v03a, "V03a_test")
    assert validate_ir(ir_v03a) == []


def test_render_two_divergent_topologies_zero_overlap_and_zero_dot_deps(tmp_path: Path) -> None:
    import matplotlib
    from itasca_geolab.plot.roadmap_render import render_roadmap

    ir_coupling = {
        "case_id": "V04_coupling",
        "template": "sequential_coupling_loop",
        "nodes": [
            {"id": "n1", "label": "原岩平衡初始化", "sublabel": "15 MPa 顶覆压力", "module": "theory", "kind": "data"},
            {"id": "n2", "label": "渗流场 Darcy 求解", "sublabel": "$S_w = (\\rho_s - \\rho_d)/(\\phi\\rho_f)$", "module": "code", "kind": "process"},
            {"id": "n3", "label": "水浸损伤软化更新", "sublabel": "$D_c(S_w), D_\\varphi(S_w)$", "module": "monitor", "kind": "process"},
            {"id": "n4", "label": "力学平衡重算", "sublabel": "Mohr-Coulomb 平衡", "module": "history", "kind": "process"},
            {"id": "n5", "label": "梯度收敛判据", "sublabel": "$k < 40$ 且梯度未收敛?", "module": "post_processing", "kind": "decision"},
            {"id": "n6", "label": "输出损伤与核宽图", "sublabel": "弹性核 20/14.5/12 m", "module": "plot", "kind": "io"},
        ],
        "edges": [
            {"src": "n1", "dst": "n2", "kind": "flow", "label": "初始化"},
            {"src": "n2", "dst": "n3", "kind": "flow", "label": ""},
            {"src": "n3", "dst": "n4", "kind": "flow", "label": ""},
            {"src": "n4", "dst": "n5", "kind": "flow", "label": ""},
            {"src": "n5", "dst": "n2", "kind": "coupling", "label": "未收敛 $k \\leftarrow k+1$"},
            {"src": "n5", "dst": "n6", "kind": "flow", "label": "已收敛"},
        ],
    }

    ir_calib = {
        "case_id": "V03b_calib",
        "template": "three_stage_calibration",
        "nodes": [
            {"id": "c1", "label": "干燥基线标定", "sublabel": "Dry BTS & UCS", "module": "code", "kind": "process"},
            {"id": "c2", "label": "自然含水弱化", "sublabel": "粘结折减系数", "module": "monitor", "kind": "process"},
            {"id": "c3", "label": "饱和水浸状态", "sublabel": "声发射 AE 对撞", "module": "history", "kind": "process"},
            {"id": "c4", "label": "三组误差 ≤2%?", "sublabel": "$|\\Delta \\sigma_t| \\le 2\\%$", "module": "post_processing", "kind": "decision"},
            {"id": "c5", "label": "独立盲验证输出", "sublabel": "Parity Board", "module": "plot", "kind": "io"},
        ],
        "edges": [
            {"src": "c1", "dst": "c2", "kind": "flow", "label": ""},
            {"src": "c2", "dst": "c3", "kind": "flow", "label": ""},
            {"src": "c3", "dst": "c4", "kind": "flow", "label": ""},
            {"src": "c4", "dst": "c1", "kind": "calibration", "label": "超差调参"},
            {"src": "c4", "dst": "c5", "kind": "flow", "label": "达标放行"},
        ],
    }

    m1 = render_roadmap(ir_coupling, tmp_path / "c1")
    m2 = render_roadmap(ir_calib, tmp_path / "c2")
    assert matplotlib.rcParams["text.usetex"] is False

    for out_d, man in ((tmp_path / "c1", m1), (tmp_path / "c2", m2)):
        assert man["overlaps"] == 0, f"Overlap detected: {man}"
        assert man["back_edges"] >= 1
        png_p = out_d / man["png"]
        svg_p = out_d / man["svg"]
        assert png_p.is_file() and png_p.stat().st_size > 20_000
        raw = png_p.read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert raw[12:16] == b"IHDR"
        assert svg_p.is_file() and svg_p.stat().st_size > 1_000

    # Pure Python guard: zero dot / graphviz / pydot / subprocess imports or calls
    for fname in ("roadmap_ir.py", "roadmap_layout.py", "roadmap_render.py"):
        src = (PLOT_DIR / fname).read_text(encoding="utf-8")
        assert not re.search(r"\b(graphviz|pydot|subprocess)\b", src), f"Forbidden external layout dep in {fname}"
        assert "import dot" not in src and '"dot"' not in src and "'dot'" not in src
